"""Build and read a portable weighted distribution of WE source coordinates."""

import csv
import math
from shutil import copyfile

from analysis.provenance import hash_file_sha256

from .errors import ValidationError
from .research_methods import DataType
from .research_neb import _gro_image
from .research_plumed import finite_number
from .research_tasks import read_bundle


_MIN_PROBABILITY = 2.0**-53


def normalize_source_weights(weights, count):
    if not weights:
        return [1 / count] * count
    if len(weights) != count:
        raise ValidationError("源构象权重数量须与已填写的构象数一致。")
    values = [finite_number(value, "源构象权重", positive=True) for value in weights]
    largest = max(values)
    scaled = [value / largest for value in values]
    total = math.fsum(scaled)
    probabilities = [value / total for value in scaled]
    if min(probabilities) < _MIN_PROBABILITY:
        raise ValidationError("源构象权重差异超出采样随机数可分辨的范围。")
    return probabilities


def matched_source_geometry(paths):
    reference = None
    images = []
    for path in paths:
        ids, coordinates, box = _gro_image(path)
        key = ids, box
        if reference is not None and key != reference:
            raise ValidationError(f"WE 源构象 {path.name} 的原子顺序、残基标识或正交周期盒与首个构象不一致。")
        reference = key
        images.append((coordinates, box))
    return len(reference[0]), images


def build_we_source_ensemble(_method, inputs, params, folder, _gmx, command):
    sources = sorted(inputs.items(), key=lambda item: int(item[0].removeprefix("source_")))
    if not 2 <= len(sources) <= 8:
        raise ValidationError("请选择 2–8 个源构象。")
    probabilities = normalize_source_weights(params["source_weights"], len(sources))
    files, models, signatures = {}, [], set()
    for i, ((input_role, path), probability) in enumerate(zip(sources, probabilities, strict=True), 1):
        command.runner.raise_if_cancelled()
        role = f"source_{i}"
        local = folder / f"source-{i:03d}.gro"
        copyfile(path, local)
        sha = hash_file_sha256(local)
        if sha in signatures:
            raise ValidationError("同一个源构象重复出现，请合并它的权重。")
        signatures.add(sha)
        files[role] = local
        models.append({"index": i, "role": role, "input_role": input_role, "probability": probability})

    atom_count, images = matched_source_geometry(files.values())
    table = folder / "source-probabilities.csv"
    with table.open("w", newline="", encoding="ascii") as handle:
        writer = csv.DictWriter(handle, fieldnames=["index", "role", "input_role", "probability"])
        writer.writeheader()
        writer.writerows(models)
    return {**files, "probabilities": table}, {
        "sources": models, "atoms": atom_count, "box_nm": list(images[0][1]),
        "source_protocol": "discrete_coordinate_distribution",
    }


def _recycling_source_coordinates(inputs):
    if "source_ensemble" not in inputs:
        path = inputs["structure"]
        return [(path, 1.0, hash_file_sha256(path))]
    manifest, files = read_bundle(inputs["source_ensemble"], DataType.WE_SOURCE_ENSEMBLE)
    metadata = manifest["metadata"]
    try:
        if metadata["method"] != "we_source_ensemble":
            raise ValueError("method")
        models = metadata["sources"]
        if not isinstance(models, list) or not 2 <= len(models) <= 8:
            raise ValueError("source count")
        selected = []
        seen = set()
        for index, model in enumerate(models, 1):
            role = model["role"]
            path = files[role]
            signature = manifest["files"][role]["sha256"]
            if model["index"] != index or path.suffix.casefold() != ".gro" or signature in seen:
                raise ValueError("source identity")
            probability = finite_number(model["probability"], "源构象概率", positive=True)
            if probability < _MIN_PROBABILITY:
                raise ValueError("source probability")
            selected.append((path, probability, signature))
            seen.add(signature)
        if not math.isclose(math.fsum(p for _, p, _ in selected), 1.0, rel_tol=0, abs_tol=1e-12):
            raise ValueError("probability sum")
        return selected
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValidationError("WE 源构象集合的结构、编号或概率无效。") from exc



def freeze_recycling_sources(inputs, folder, command):
    directory = folder / "source-inputs"
    directory.mkdir()
    sources = []
    for index, (path, probability, signature) in enumerate(_recycling_source_coordinates(inputs), 1):
        command.runner.raise_if_cancelled()
        frozen = directory / f"source-{index:03d}.gro"
        copyfile(path, frozen)
        if hash_file_sha256(frozen) != signature:
            raise ValidationError("复制 WE 源构象时文件校验值发生变化。")
        sources.append((f"source_coordinates/{index}", frozen, probability, signature))
    return sources
