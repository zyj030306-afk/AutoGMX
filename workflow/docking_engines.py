"""Plan local docking runs using each vendor's native inputs and outputs."""

from __future__ import annotations

import gzip
import json
import math
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path, PureWindowsPath

from workflow.docking import DockingStep, find_executable


@dataclass(frozen=True)
class DockingField:
    key: str
    label: str
    suffixes: tuple[str, ...] = ()
    kind: str = "file"
    default: str = ""
    choices: tuple[tuple[str, str], ...] = ()
    optional: bool = False


@dataclass(frozen=True)
class DockingEngine:
    title: str
    executables: tuple[str, ...]
    description: str
    fields: tuple[DockingField, ...]


LIGANDS = (".sdf", ".mol", ".mol2")
CONFIG_OUTPUT = DockingField("result", "预期结果相对路径", kind="text")
POSES = DockingField("poses", "每个配体最多构象", kind="count", default="1")
ENGINES = {
    "autodock4": DockingEngine("AutoDock 4", ("autodock4",),
        "由 DPF 定义对接参数。使用已有网格，或同时提供 GPF 和 AutoGrid 4 先计算网格。", (
            DockingField("config", "对接参数 DPF", (".dpf",)),
            DockingField("grid", "网格参数 GPF（可选）", (".gpf",), optional=True),
            DockingField("autogrid", "AutoGrid 4 程序（使用 GPF 时）", kind="program", optional=True),
        )),
    "dock6": DockingEngine("UCSF DOCK 6", ("dock6",),
        "使用已准备的 DOCK 6 批处理配置及其受体网格、球体和配体文件。预期结果为带评分的 MOL2。", (
            DockingField("config", "DOCK 6 配置", (".in",)),
            DockingField("result", "预期结果相对路径", kind="text", default="output_scored.mol2"),
        )),
    "ftdock": DockingEngine("3D-DOCK · FTDock", ("ftdock",),
        "蛋白–蛋白刚性对接。两个坐标文件须先经 3D-DOCK preprocess 处理。结果为候选变换表。", (
            DockingField("static", "固定蛋白（已预处理）", (".pdb", ".parsed")),
            DockingField("mobile", "移动蛋白（已预处理）", (".pdb", ".parsed")),
        )),
    "rpscore": DockingEngine("3D-DOCK · RPScore", ("rpscore",),
        "对已有 FTDock 候选重评分。请保留候选文件引用的固定和移动蛋白。", (
            DockingField("candidates", "FTDock 候选文件", (".dat",)),
            DockingField("matrix", "残基评分矩阵（如 best.matrix）"),
        )),
    "multidock": DockingEngine("3D-DOCK · MultiDock", ("multidock_main",),
        "精修已建好的蛋白复合物。坐标由 rearrange 准备，能量表由 rotenergy 生成。", (
            DockingField("complex", "精修输入 PDB", (".pdb",)),
            DockingField("control", "精修参数文件"),
            DockingField("rotamers", "侧链旋转异构体能量文件"),
        )),
    "fred": DockingEngine("OpenEye FRED", ("fred",),
        "使用含结合位点的 OpenEye 受体和有三维构象的配体。需要本机可用的 OpenEye 授权。", (
            DockingField("receptor", "已准备受体", (".oedu", ".oeb", ".oeb.gz")),
            DockingField("ligand", "三维配体或构象库", (*LIGANDS, ".oeb", ".oeb.gz")),
            DockingField("resolution", "搜索分辨率", kind="choice", choices=(
                ("标准", "Standard"), ("高", "High"), ("低", "Low"),
            )),
            POSES,
        )),
    "surflex": DockingEngine("Surflex-Dock", ("sf-dock", "surflex-dock"),
        "使用 forcegen 配体库、protomol、corevox 和蛋白 MOL2。需要本机可用的授权。", (
            DockingField("ligand", "已准备配体库", (".sfdb",)),
            DockingField("site", "Protomol", (".mol2",)),
            DockingField("core", "Corevox", (".mol2",)),
            DockingField("receptor", "已准备蛋白", (".mol2",)),
            DockingField("preset", "搜索预设", kind="choice", choices=(
                ("构象精度", "-pgeom"), ("筛选", "-pscreen"),
                ("快速筛选", "-pfast"), ("高精度", "-pquant"),
            )),
        )),
    "flexx": DockingEngine("BioSolveIT FlexX", ("flexx",),
        "用受体 PDB 与同坐标系参考配体定义结合位点。需要本机可用的 FlexX 授权。", (
            DockingField("receptor", "蛋白受体", (".pdb",)),
            DockingField("ligand", "待对接三维配体", LIGANDS),
            DockingField("reference", "位点参考配体", LIGANDS),
            DockingField("poses", POSES.label, kind="count", default="10"),
        )),
    "glide": DockingEngine("Schrödinger Glide", ("glide",),
        "使用 Maestro 导出的对接 IN、网格和配体。通过本机 Job Control 运行，需要授权。", (
            DockingField("config", "Glide 对接配置", (".in",)),
            CONFIG_OUTPUT,
        )),
    "gold": DockingEngine("CCDC GOLD", ("gold_auto", "gold_win32"),
        "使用 Hermes 导出的 GOLD 配置与其依赖文件。预期结果填写其中一个原生构象文件。", (
            DockingField("config", "GOLD 作业配置", (".conf",)),
            CONFIG_OUTPUT,
        )),
    "mvd": DockingEngine("Molegro Virtual Docker (MVD)", ("mvd",),
        "使用 Docking Wizard 导出的本地脚本与工作区。预期结果填写脚本导出的构象文件。", (
            DockingField("config", "MVD 对接脚本", (".mvdscript",)),
            CONFIG_OUTPUT,
        )),
}


@dataclass(frozen=True)
class NativeDockingJob:
    directory: Path
    steps: tuple[DockingStep, ...]
    engine: str
    working_directory: Path
    result: Path


def _program(value: str, names: tuple[str, ...], title: str) -> str:
    if not value.strip():
        value = next((path for name in names if (path := shutil.which(name))), "")
    return find_executable(value, "", f" {title}")


def _input(value: str, field: DockingField) -> str:
    path = Path(value).expanduser().absolute()
    if field.suffixes and not path.name.lower().endswith(field.suffixes):
        raise ValueError(f"{field.label}格式应为 " + "、".join(field.suffixes) + "。")
    if not value or not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"请选择有效的{field.label}。")
    return str(path)


def _project_result(value: str, config: Path, key: str) -> Path:
    suffixes = {
        "dock6": (".mol2",), "glide": (".mae", ".maegz", ".mae.gz", ".sdf"),
        "gold": (".mol2", ".sdf"), "mvd": (".mol2", ".sdf"),
    }[key]
    relative = Path(value)
    if (not value or relative.is_absolute() or PureWindowsPath(value).anchor
            or ".." in relative.parts or not value.lower().endswith(suffixes)):
        raise ValueError("请输入配置目录内的结果相对路径，格式为 " + "、".join(suffixes) + "。")
    result = config.parent / relative
    if not result.resolve().is_relative_to(config.parent):
        raise ValueError("结果路径指向配置目录之外。")
    if result.exists() or result.is_symlink():
        raise ValueError(f"预期结果已存在：{result}。请为新运行使用独立配置目录或新结果文件名。")
    return result


def native_docking_preflight(key: str, executable: str, fields: dict[str, str]) -> tuple:
    """Check the same arguments as the planner without touching the output directory."""
    engine = ENGINES[key]
    parameters = {}
    for field in engine.fields:
        value = fields.get(field.key, field.default).strip()
        if field.kind == "file":
            value = value if not value and field.optional else _input(value, field)
        elif field.kind == "choice":
            value = value or field.choices[0][1]
            if value not in dict(field.choices).values():
                raise ValueError(f"请选择有效的{field.label}。")
        elif field.kind == "count" and (not value.isdecimal() or not 1 <= int(value) <= 1000):
            raise ValueError(f"{field.label}必须在 1–1000 之间。")
        parameters[field.key] = value
    program = _program(executable, engine.executables, engine.title)
    config = Path(parameters["config"]).resolve(strict=True) if "config" in parameters else None
    expected = _project_result(parameters["result"], config, key) if "result" in parameters else None
    grid_config = parameters.get("grid")
    if grid_config and Path(grid_config).resolve().parent != config.parent:
        raise ValueError("GPF 和 DPF 必须放在同一目录，以便使用相对网格路径。")
    autogrid = _program(parameters["autogrid"], ("autogrid4",), "AutoGrid 4") if grid_config else None

    return parameters, program, config, expected, grid_config, autogrid


def create_native_docking_job(key: str, executable: str, fields: dict[str, str], output: Path) -> NativeDockingJob:
    parameters, program, config, expected, grid_config, autogrid = native_docking_preflight(key, executable, fields)
    engine = ENGINES[key]
    output = output.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=f"{key}-", dir=output))
    cwd = config.parent if config is not None else directory
    if key == "rpscore":
        cwd = Path(parameters["candidates"]).parent

    steps = []
    def add_step(title: str, binary: str, arguments: tuple[str, ...], target: Path) -> None:
        steps.append(DockingStep(title, (binary, *arguments), str(target)))

    p = parameters
    if key == "autodock4":
        if autogrid:
            target = directory / "grid.glg"
            add_step("AutoGrid 4 网格计算", autogrid, ("-p", grid_config, "-l", str(target)), target)
        result = directory / "poses.dlg"
        args = ("-p", str(config), "-l", str(result))
    elif key == "dock6":
        result = expected
        args = ("-i", str(config), "-o", str(directory / "dock6.out"))
    elif key == "ftdock":
        result = directory / "ftdock_global.dat"
        args = ("-static", p["static"], "-mobile", p["mobile"], "-out", str(result))
    elif key == "rpscore":
        result = directory / "ftdock_rpscored.dat"
        args = ("-in", p["candidates"], "-matrix", p["matrix"], "-out", str(result))
    elif key == "multidock":
        result = directory / "refined.pdb"
        args = (p["complex"], str(result), str(directory / "refinement.out"), p["control"], p["rotamers"])
    elif key == "fred":
        result = directory / "poses.sdf"
        args = ("-receptor", p["receptor"], "-dbase", p["ligand"], "-num_poses", p["poses"],
                "-dock_resolution", p["resolution"], "-docked_molecule_file", result.name,
                "-score_file", "scores.txt")
    elif key == "surflex":
        result = directory / "surflex-results.mol2"
        args = (p["preset"], "dock_list", p["ligand"], p["site"], p["core"], p["receptor"], "surflex")
    elif key == "flexx":
        result = directory / "poses.sdf"
        args = ("-i", p["ligand"], "-p", p["receptor"], "-r", p["reference"],
                "--max-nof-conf", p["poses"], "-o", result.name)
    elif key == "glide":
        result = expected
        args = (str(config), "-HOST", "localhost", "-WAIT")
    elif key == "gold":
        result = expected
        args = (str(config),)
    elif key == "mvd":
        result = expected
        args = (str(config), "-nogui")

    add_step(engine.title, program, args, result)
    record = {"engine": key, "working_directory": str(cwd), "result": str(result),
              "inputs": parameters, "steps": [asdict(step) for step in steps]}
    (directory / "docking.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return NativeDockingJob(directory, tuple(steps), key, cwd, result)


def _has_coordinates(fields) -> bool:
    try:
        return len(fields) == 3 and all(math.isfinite(float(value)) for value in fields)
    except ValueError:
        return False


def _has_sdf_record(handle) -> bool:
    found_atoms = ended = False
    for line in handle:
        if b"V2000" in line:
            found_atoms = line[:3].strip().isdigit() and int(line[:3]) > 0
        elif line.startswith(b"M  V30 COUNTS "):
            count = line.split()[3:4]
            found_atoms = bool(count and count[0].isdigit() and int(count[0]) > 0)
        elif line.strip() == b"M  END":
            ended = True
        elif line.strip() == b"$$$$":
            if found_atoms and ended:
                return True
            found_atoms = ended = False
    return False


def _has_mol2_atom(handle) -> bool:
    atom_section = False
    for line in handle:
        if line.startswith(b"@<TRIPOS>"):
            atom_section = line.strip() == b"@<TRIPOS>ATOM"
            continue
        if atom_section:
            fields = line.split()
            if fields and fields[0].isdigit() and _has_coordinates(fields[2:5]):
                return True
    return False


def validate_native_output(path: Path, *, directory: Path) -> None:
    """Check for recognizable engine records without comparing different scores."""
    if (not path.resolve().is_relative_to(directory) or not path.is_file() or path.stat().st_size == 0):
        raise ValueError(f"程序没有生成有效的原生结果：{path}")
    suffix = path.suffix.lower()
    if suffix == ".glg":
        return
    opener = gzip.open if suffix in {".maegz", ".gz"} else open
    with opener(path, "rb") as handle:
        if suffix == ".sdf":
            valid = _has_sdf_record(handle)
        elif suffix == ".mol2":
            valid = _has_mol2_atom(handle)
        elif suffix in {".pdb", ".dlg"}:
            lines = (line.removeprefix(b"DOCKED: ") for line in handle
                     if suffix != ".dlg" or line.startswith(b"DOCKED: "))
            valid = any(
                line.startswith((b"ATOM  ", b"HETATM"))
                and _has_coordinates((line[30:38], line[38:46], line[46:54]))
                for line in lines
            )
        else:
            pattern = rb"^\s*G[._]DATA\s+\d" if suffix == ".dat" else rb"m_atom\[\s*[1-9]\d*\s*\]"
            marker = re.compile(pattern)
            valid = any(marker.search(line) for line in handle)
    if not valid:
        raise ValueError(f"{path.name} 没有可识别的原生构象或候选记录。")
