"""Lossless XTC frame reassignment using native GROMACS replica exchange logs."""

from __future__ import annotations

import csv
import math
import os
import shutil
import struct
from contextlib import ExitStack

from .provenance import hash_file_sha256
from workflow.errors import ValidationError
from workflow.research_methods import EXCHANGE_SOURCES
from workflow.research_remd import exchange_events
from workflow.research_tasks import read_bundle


_HEADER = struct.Struct(">iiif9fi")


def _read_exact(handle, size):
    data = handle.read(size)
    if len(data) != size:
        raise ValidationError("XTC 包含截断的帧。")
    return data


def _xtc_frame(handle):
    """Read an XTC frame header and the size of the remaining frame payload."""
    header = handle.read(_HEADER.size)
    if not header:
        return None
    if len(header) != _HEADER.size:
        raise ValidationError("XTC 包含截断的帧头。")
    magic, atoms, step, time, *box_and_atoms = _HEADER.unpack(header)
    if (magic not in (1995, 2023) or atoms <= 0 or atoms != box_and_atoms[-1]
            or not all(math.isfinite(value) for value in (time, *box_and_atoms[:-1]))):
        raise ValidationError("XTC 帧头、坐标数量或周期盒无效。")
    if atoms <= 9:
        return step, time, atoms, header, 12 * atoms
    # XDR layout: precision, six coordinate limits, small-index, byte count.
    size_format = ">q" if magic == 2023 else ">i"
    extension = _read_exact(handle, 32 + struct.calcsize(size_format))
    precision = struct.unpack_from(">f", extension)[0]
    size = struct.unpack_from(size_format, extension, 32)[0]
    if not math.isfinite(precision) or precision <= 0 or not 0 < size <= 16 * atoms:
        raise ValidationError("XTC 压缩帧的精度或长度无效。")
    return step, time, atoms, header + extension, (size + 3) & ~3


def read_xtc_timestamps(path, check_cancel=None):
    """Read verified XTC frame times without decompressing coordinates."""
    times = []
    atom_count = None
    with path.open("rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        while frame := _xtc_frame(handle):
            _, time, atoms, _, remaining = frame
            if times and (time <= times[-1] or atoms != atom_count):
                raise ValidationError("XTC 的帧时间须严格递增，原子数量须一致。")
            atom_count = atoms
            if handle.seek(remaining, os.SEEK_CUR) > size:
                raise ValidationError("XTC 包含截断的坐标帧。")
            times.append(time)
            if check_cancel is not None and len(times) % 128 == 0:
                check_cancel()
    if not times:
        raise ValidationError("XTC 不包含有效帧。")
    return times, atom_count


def run_exchange_demux(_method, inputs, _params, folder, _gmx, command):
    key, source = next(iter(inputs.items()))
    kind, method, _ = EXCHANGE_SOURCES[key]
    manifest, files = read_bundle(source, kind)
    metadata = manifest["metadata"]
    pairs = metadata.get("adjacent_exchange")
    if metadata.get("method") != method or not isinstance(pairs, list) or not 1 <= len(pairs) < 64:
        raise ValidationError("请选择支持的原生 GROMACS 副本交换结果。")
    settings = metadata.get("parameters", {})
    if not isinstance(settings, dict):
        raise ValidationError("副本交换结果缺少采样参数。")
    steps, stride, every = (settings.get(name) for name in ("steps", "stride", "exchange_steps"))
    dt = metadata.get("time_step_ps")
    if (any(type(value) is not int or value <= 0 for value in (steps, stride, every))
            or not (every < steps and stride <= steps)
            or type(dt) not in (int, float) or not math.isfinite(dt) or dt <= 0):
        raise ValidationError("副本交换结果的步长、交换或输出间隔无效。")

    count = len(pairs) + 1
    trajectories = [files.get(f"replica-{slot:03d}/trajectory") for slot in range(count)]
    log, tpr = files.get("replica-000/log"), files.get("replica-000/tpr")
    if (log is None or tpr is None or len(set(trajectories)) != count
            or any(path is None or path.suffix.casefold() != ".xtc" for path in trajectories)):
        raise ValidationError("副本交换结果缺少完整且逐槽对应的 XTC、原生日志或参考 TPR。")

    outputs = {f"walker-{walker:03d}": folder / f"walker-{walker:03d}.xtc" for walker in range(count)}
    mapping = folder / "frame-to-slot.csv"
    frames = 0
    expected_event_step = every

    def checked_events(lines):
        nonlocal expected_event_step
        for step, _time, _tried, swaps in exchange_events(lines, count, every):
            if step != expected_event_step or step >= steps:
                raise ValidationError("原生交换日志与已登记的步数或交换间隔不一致。")
            expected_event_step += every
            yield step, swaps
        if expected_event_step < steps:
            raise ValidationError("原生交换日志提前结束。")

    with ExitStack() as stack:
        readers = [stack.enter_context(path.open("rb")) for path in trajectories]
        writers = [stack.enter_context(path.open("wb")) for path in outputs.values()]
        lines = stack.enter_context(log.open(encoding="utf-8", errors="replace"))
        table = csv.writer(stack.enter_context(mapping.open("w", newline="", encoding="utf-8")))
        table.writerow(["step", "time_ps", *[f"walker_{walker:03d}_slot" for walker in range(count)]])
        walker_at_slot = list(range(count))
        events = checked_events(lines)
        event = next(events, None)
        atom_count = None
        for step in range(0, steps + 1, stride):
            if frames % 128 == 0:
                command.runner.raise_if_cancelled()
            # GROMACS writes coordinates before exchanging states on the same step.
            while event is not None and event[0] < step:
                for edge in event[1]:
                    walker_at_slot[edge], walker_at_slot[edge + 1] = walker_at_slot[edge + 1], walker_at_slot[edge]
                event = next(events, None)
            slot_by_walker = [0] * count
            reference_time = None
            for slot, (reader, walker) in enumerate(zip(readers, walker_at_slot)):
                frame = _xtc_frame(reader)
                if frame is None or frame[0] != step:
                    raise ValidationError(f"槽 {slot} 的 XTC 缺少预期积分步 {step} 的帧。")
                _, time, atoms, header, size = frame
                if reference_time is None:
                    reference_time = time
                if atom_count is None:
                    atom_count = atoms
                if atoms != atom_count or time != reference_time or not math.isclose(
                    time, step * dt, rel_tol=1e-6, abs_tol=1e-8
                ):
                    raise ValidationError("副本 XTC 的时间或原子数不同步。")
                writer = writers[walker]
                writer.write(header)
                while size:
                    block = _read_exact(reader, min(size, 1024 * 1024))
                    writer.write(block)
                    size -= len(block)
                slot_by_walker[walker] = slot
            table.writerow([step, reference_time, *slot_by_walker])
            frames += 1
        if any(reader.read(1) for reader in readers):
            raise ValidationError("副本 XTC 含超出已登记输出间隔的帧。")
        for _ in events:
            pass  # Check the log through the last attempted exchange, even after the last XTC frame.

    reference = folder / "reference-slot-000.tpr"
    shutil.copyfile(tpr, reference)
    outputs.update(frame_to_slot=mapping, reference_tpr=reference)
    return outputs, {"source_method": method, "source_sha256": hash_file_sha256(source),
                     "walkers": count, "frames_per_walker": frames, "atoms_per_frame": atom_count,
                     "frame_order": "before_exchange_at_same_integration_step",
                     "time_semantics": "continuous_walker_varying_thermodynamic_state",
                     "interpretation": "Walker paths change thermodynamic state and cannot give physical kinetics."}
