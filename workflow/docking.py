"""Plan a single rigid-receptor AutoDock Vina job and read its output."""

from __future__ import annotations

import csv
import json
import math
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from workflow.components import identify_components


RECEPTOR_SUFFIXES = (".pdb", ".pdbqt")
LIGAND_SUFFIXES = (".pdb", ".sdf", ".mol2", ".pdbqt")
REFERENCE_SUFFIXES = (*LIGAND_SUFFIXES, ".gro")
AXES = "xyz"
BOX_KEYS = tuple(f"{kind}_{axis}" for kind in ("center", "size") for axis in AXES)


@dataclass(frozen=True)
class DockingBox:
    center: tuple[float, float, float]
    size: tuple[float, float, float]

    def __post_init__(self) -> None:
        if len(self.center) != 3 or len(self.size) != 3:
            raise ValueError("对接盒必须包含三个中心坐标和三个边长。")
        if not all(math.isfinite(v) for v in (*self.center, *self.size)) or min(self.size) <= 0:
            raise ValueError("对接盒坐标必须有限，边长必须大于零。")

    def vina_config(self) -> str:
        return "".join(f"{key} = {value:.9g}\n" for key, value in zip(BOX_KEYS, (*self.center, *self.size)))


def load_vina_box(path: Path) -> DockingBox:
    """Load only geometry from a Vina config, never its paths or options."""
    values: dict[str, float] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, separator, value = line.split("#", 1)[0].partition("=")
        key = key.strip()
        if separator and key in BOX_KEYS:
            if key in values:
                raise ValueError(f"对接盒配置重复设置了 {key}。")
            try:
                values[key] = float(value.strip())
            except ValueError as exc:
                raise ValueError(f"对接盒配置中的 {key} 不是数值。") from exc
    if missing := [key for key in BOX_KEYS if key not in values]:
        raise ValueError("对接盒配置缺少 " + "、".join(missing))
    return DockingBox(tuple(values[key] for key in BOX_KEYS[:3]), tuple(values[key] for key in BOX_KEYS[3:]))


def fit_docking_box(path: Path, padding: float) -> DockingBox:
    """Enclose a structure in its existing Å coordinate frame."""
    if not math.isfinite(padding) or padding < 0:
        raise ValueError("每侧留边必须是非负数。")
    source = _structure_file(path, REFERENCE_SUFFIXES, "用于估算对接盒的结构")
    if source.suffix.lower() == ".pdbqt":
        with source.open(encoding="utf-8", errors="replace") as handle:
            coordinates = [
                tuple(float(line[start:start + 8]) for start in (30, 38, 46))
                for line in handle if line.startswith(("ATOM  ", "HETATM"))
            ]
    else:
        atoms, _ = identify_components(source)
        coordinates = [(atom.x, atom.y, atom.z) for atom in atoms]
    if not coordinates or not all(math.isfinite(v) for point in coordinates for v in point):
        raise ValueError("结构中没有可用于计算对接盒的有效坐标。")
    bounds = [(min(axis), max(axis)) for axis in zip(*coordinates)]
    center = tuple(round((low + high) / 2, 3) for low, high in bounds)
    # Round outward after rounding the center so even the outermost atoms and
    # the requested padding remain inside the saved box.
    size = tuple(max(1.0, math.ceil(2000 * (max(c - low, high - c) + padding)) / 1000)
                 for c, (low, high) in zip(center, bounds))
    return DockingBox(center, size)


@dataclass(frozen=True)
class VinaOptions:
    exhaustiveness: int = 8
    num_modes: int = 9
    energy_range: float = 3.0
    min_rmsd: float = 1.0
    spacing: float = 0.375
    cpu: int = 0
    seed: int = 0
    scoring: str = "vina"

    def __post_init__(self) -> None:
        if self.scoring not in {"vina", "vinardo"}:
            raise ValueError("评分函数必须是 Vina 或 Vinardo。")
        for value, name, minimum in (
            (self.exhaustiveness, "搜索强度", 1),
            (self.num_modes, "构象数", 1),
            (self.cpu, "CPU 线程数", 0),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                raise ValueError(f"{name}必须是大于或等于 {minimum} 的整数。")
        if (not isinstance(self.seed, int) or isinstance(self.seed, bool)
                or not -(2 ** 31) <= self.seed < 2 ** 31):
            raise ValueError("随机种子必须是 32 位有符号整数。")
        for value, name in ((self.energy_range, "能量窗口"), (self.min_rmsd, "最小 RMSD")):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name}必须是非负数。")
        if not math.isfinite(self.spacing) or self.spacing < 0.1:
            raise ValueError("网格间距必须至少为 0.1 Å。")

    def arguments(self) -> tuple[str, ...]:
        return tuple(item for key, value in asdict(self).items() for item in (f"--{key}", str(value)))


@dataclass(frozen=True)
class DockingStep:
    title: str
    command: tuple[str, ...]
    output: str


@dataclass(frozen=True)
class DockingJob:
    directory: Path
    steps: tuple[DockingStep, ...]


def find_executable(value: str, default: str, label: str) -> str:
    requested = os.path.expanduser(value.strip()) or default
    found = shutil.which(requested) if requested else None
    if not found:
        raise ValueError(f"找不到{label}。请填写已安装程序的可执行文件路径。")
    executable = Path(found).absolute()
    if os.name == "nt" and executable.suffix.lower() != ".exe":
        raise ValueError(f"{label}需要直接选择 .exe 文件。")
    return str(executable)


def _structure_file(path: Path, suffixes: tuple[str, ...], label: str) -> Path:
    if path.suffix.lower() not in suffixes:
        raise ValueError(f"{label}格式应为 " + "、".join(suffixes) + "。")
    source = path.expanduser()
    if not source.is_file() or source.stat().st_size == 0:
        raise ValueError(f"{label}不存在或为空：{source}")
    # Preserve the user's filename suffix when the last component is a symlink.
    return source.absolute()


def _check_structure(path: Path, *, ligand: bool, prepared: bool) -> None:
    suffix = path.suffix.lower()
    delimiter = {".sdf": "$$$$", ".mol2": "@<TRIPOS>MOLECULE"}.get(suffix)
    has_atoms = torsion_tree = has_torsdof = False
    with path.open(encoding="utf-8", errors="replace") as handle:
        count = 0
        for line in handle:
            if prepared:
                has_atoms |= line.startswith(("ATOM  ", "HETATM"))
                torsion_tree |= line.startswith("ROOT")
                has_torsdof |= line.startswith("TORSDOF ")
            starts_structure = line.strip() == delimiter if delimiter else line.startswith("MODEL ")
            if starts_structure:
                count += 1
                if count > 1:
                    raise ValueError(f"一次只能对接一个结构。请先拆分文件：{path.name}")
    if not prepared:
        return
    if not has_atoms:
        raise ValueError(f"{path.name} 没有原子坐标。")
    if ligand and (not torsion_tree or not has_torsdof):
        raise ValueError("配体 PDBQT 缺少 Vina 所需的扭转树。")
    if not ligand and torsion_tree:
        raise ValueError("受体 PDBQT 含扭转树。请提供刚性受体。")


def validate_prepared_input(path: Path, *, ligand: bool) -> None:
    if not path.is_file():
        raise ValueError(f"程序没有生成 {path.name}。")
    _check_structure(path, ligand=ligand, prepared=True)


def validate_vina_inputs(receptor: Path, ligand: Path) -> tuple[Path, Path]:
    receptor = _structure_file(receptor, RECEPTOR_SUFFIXES, "受体")
    ligand = _structure_file(ligand, LIGAND_SUFFIXES, "配体")
    for structure, is_ligand in ((receptor, False), (ligand, True)):
        _check_structure(structure, ligand=is_ligand, prepared=structure.suffix.lower() == ".pdbqt")
    return receptor, ligand


def vina_preparation_methods(receptor: Path, ligand: Path, preference: str) -> dict[str, str]:
    """Select the converter for each input that needs PDBQT preparation."""
    if preference not in {"meeko", "openbabel"}:
        raise ValueError("请选择一种 PDBQT 转换方法。")
    return {
        role: "openbabel" if role == "ligand" and path.suffix.lower() == ".pdb" else preference
        for role, path in (("receptor", receptor), ("ligand", ligand))
        if path.suffix and path.suffix.lower() != ".pdbqt"
    }


def create_docking_job(
    receptor: Path, ligand: Path, output: Path, box: DockingBox, options: VinaOptions,
    *, vina: str, preparation: str, preparation_program: str, openbabel_program: str = "",
) -> DockingJob:
    receptor, ligand = validate_vina_inputs(receptor, ligand)
    vina_path = find_executable(vina, "vina", " AutoDock Vina 1.2+")
    methods = vina_preparation_methods(receptor, ligand, preparation)
    converters = {}
    if "meeko" in methods.values():
        converters["meeko"] = find_executable(preparation_program, "", " Meeko Python")
    if "openbabel" in methods.values():
        program = preparation_program if preparation == "openbabel" else openbabel_program
        converters["openbabel"] = find_executable(program, "obabel", " Open Babel")

    output = output.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="vina-", dir=output))
    steps = []
    for source, role, title in ((receptor, "receptor", "准备受体"), (ligand, "ligand", "准备配体")):
        target = f"{role}.pdbqt"
        if source.suffix.lower() == ".pdbqt":
            shutil.copyfile(source, directory / target)
            continue
        staged = f"input-{role}{source.suffix.lower()}"
        shutil.copyfile(source, directory / staged)
        method = methods[role]
        prep = converters[method]
        if method == "openbabel":
            rigid = ("-xr", "-xc") if role == "receptor" else ()
            command = (prep, staged, "-O", target, "-h", *rigid)
        elif role == "receptor":
            command = (prep, "-m", "meeko.cli.mk_prepare_receptor", "--read_pdb", staged, "--write_pdbqt", target)
        else:
            command = (prep, "-m", "meeko.cli.mk_prepare_ligand", "-i", staged, "-o", target)
        steps.append(DockingStep(title, command, target))

    (directory / "box.txt").write_text(box.vina_config(), encoding="ascii")
    command = (vina_path, "--receptor", "receptor.pdbqt", "--ligand", "ligand.pdbqt",
               "--config", "box.txt", "--out", "poses.pdbqt", *options.arguments())
    steps.append(DockingStep("Vina 对接", command, "poses.pdbqt"))
    record = {
        "receptor": str(receptor), "ligand": str(ligand),
        "preparation": "mixed" if len(converters) > 1 else next(iter(converters), "pdbqt"),
        "preparation_by_role": methods,
        "box": asdict(box), "options": asdict(options), "steps": [asdict(step) for step in steps],
    }
    (directory / "docking.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return DockingJob(directory, tuple(steps))


@dataclass(frozen=True)
class DockingPose:
    rank: int
    affinity: float
    rmsd_lower: float
    rmsd_upper: float


def read_vina_poses(target: Path) -> list[tuple[DockingPose, str]]:
    """Validate Vina MODEL blocks for publication and selected pose export."""
    if not target.is_file():
        raise ValueError("Vina 没有生成 poses.pdbqt。")
    poses: list[tuple[DockingPose, str]] = []
    block: list[str] = []
    with target.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("MODEL "):
                if block:
                    raise ValueError("Vina 输出含未结束的构象。")
                block = [line]
            elif block:
                block.append(line)
                if line.strip() != "ENDMDL":
                    continue
                scores = [row.split(":", 1)[1].split() for row in block if row.startswith("REMARK VINA RESULT:")]
                if len(scores) != 1 or len(scores[0]) != 3 or not any(
                    row.startswith(("ATOM  ", "HETATM")) for row in block
                ):
                    raise ValueError("Vina 构象缺少原子坐标或评分。")
                values = tuple(float(value) for value in scores[0])
                if not all(math.isfinite(value) for value in values):
                    raise ValueError("Vina 构象包含无效评分。")
                poses.append((DockingPose(len(poses) + 1, *values), "".join(block)))
                block = []
    if block or not poses:
        raise ValueError("Vina 没有输出完整的构象。")
    return poses


def selected_docking_pose(directory: Path, rank: int) -> str:
    poses = read_vina_poses(directory / "poses.pdbqt")
    if not 1 <= rank <= len(poses):
        raise ValueError("所选构象不存在。")
    return poses[rank - 1][1]


def save_docking_results(directory: Path) -> list[DockingPose]:
    """Validate Vina MODEL blocks and export the top pose and ranking."""
    blocks = read_vina_poses(directory / "poses.pdbqt")
    poses = [pose for pose, _ in blocks]
    with (directory / "scores.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("rank", "affinity_kcal_mol", "rmsd_lb_angstrom", "rmsd_ub_angstrom"))
        writer.writerows((p.rank, p.affinity, p.rmsd_lower, p.rmsd_upper) for p in poses)
    (directory / "best_pose.pdbqt").write_text(blocks[0][1], encoding="utf-8")
    return poses
