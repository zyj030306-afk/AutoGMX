"""Portable VMD sessions for the advanced workbench's three-dimensional results."""

import hashlib
import shutil

import numpy as np

from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import read_bundle


# The same fixed program is exported with every result. The launcher verifies
# the program before passing it to VMD. Scene files are read only as data.
SCENE_TCL = r'''proc autogmx_open_scene {path} {
    for {set attempt 0} {$attempt < 4} {incr attempt} {
        if {![catch {open $path r} channel]} {return $channel}
        if {$attempt < 3} {after 40}
    }
    error "Unable to read $path: $channel"
}
proc autogmx_preview {} {
    set root [file dirname [info script]]
    set config [autogmx_open_scene [file join $root scene.dat]]
    set mode [gets $config]
    set style [gets $config]
    set ranges [split [string trim [read $config]] "\n"]
    close $config
    if {[regexp {^compare-(pdb|gro)-(pdb|gro)$} $mode -> reference_format target_format]} {
        set molecule [mol new [file join $root preview.$reference_format] type $reference_format waitfor all]
        set aligned [mol new [file join $root aligned.$target_format] type $target_format waitfor all]
        if {$molecule < 0 || $aligned < 0 || [molinfo $molecule get numatoms] < 1 ||
            [molinfo $molecule get numatoms] != [molinfo $aligned get numatoms]} {error "Structure comparison atom counts differ"}
        foreach {item color} [list $molecule 0 $aligned 3] {
            mol modselect 0 $item {not hydrogen}
            mol modcolor 0 $item ColorID $color
            mol modstyle 0 $item VDW 0.35 12.0
        }
    } elseif {$mode eq "pdb" || $mode eq "gro"} {
        set format [expr {$mode eq "gro" ? "gro" : "pdb"}]
        set molecule [mol new [file join $root preview.$mode] type $format waitfor all]
        if {$molecule < 0 || [molinfo $molecule get numatoms] < 1} {error "Empty molecular structure"}
        set selection [expr {$style eq "all" ? "all" : "not hydrogen"}]
        mol modselect 0 $molecule $selection
        mol modcolor 0 $molecule Element
        mol modstyle 0 $molecule CPK 0.8 0.25 12 12
    } elseif {$mode eq "density-pdb" || $mode eq "density-gro"} {
        set format [string range $mode 8 end]
        set molecule [mol new [file join $root preview.$format] type $format waitfor all]
        if {$molecule < 0 || [molinfo $molecule get numatoms] < 1} {error "Empty density reference"}
        if {![string is double -strict $style] || !($style >= 0 && $style < 1e8)} {error "Invalid density level"}
        mol modselect 0 $molecule {not water and not hydrogen}
        mol modstyle 0 $molecule Lines 2.0
        mol addfile [file join $root density.dx] type dx waitfor all molid $molecule
        if {$style > 0} {
            mol representation Isosurface $style 0 0 0 1 1
            mol color ColorID 10
            mol selection all
            mol material Transparent
            mol addrep $molecule
        }
    } elseif {$mode eq "geometry"} {
        set molecule [mol new [file join $root preview.xyz] type xyz autobonds off waitfor all]
        if {$molecule < 0 || [molinfo $molecule get numatoms] < 1} {error "Empty geometry"}
        mol delrep 0 $molecule
        foreach line $ranges {
            if {![regexp {^([a-z]+) ([0-9]+) ([0-9]+) ([0-9]+)$} $line -> role first last color]} {
                error "Invalid AutoGMX geometry range"
            }
            if {$last < $first || $last >= [molinfo $molecule get numatoms]} {error "Invalid atom range"}
            set selection "index $first to $last"
            if {$role eq "route"} {
                set points [atomselect $molecule $selection]
                set coordinates [$points get {x y z}]
                $points delete
                graphics $molecule color $color
                set previous [lindex $coordinates 0]
                foreach point [lrange $coordinates 1 end] {
                    graphics $molecule cylinder $previous $point radius 0.12 resolution 10 filled yes
                    set previous $point
                }
            }
            mol selection $selection
            mol color ColorID $color
            mol material Opaque
            switch -- $role {
                obstacle {mol representation Points 2}
                pocket   {mol representation Points 3}
                route    {mol representation VDW 0.12 10}
                seed     {mol representation VDW 0.25 10}
                default  {error "Invalid AutoGMX geometry role"}
            }
            mol addrep $molecule
        }
    } else {
        error "Unknown AutoGMX preview type"
    }
    display resetview
    puts "AUTOGMX_VMD_PREVIEW_READY [molinfo $molecule get numatoms]"
    flush stdout
}
if {[catch {autogmx_preview} detail]} {
    puts stderr "AUTOGMX_VMD_PREVIEW_ERROR $detail"
    flush stderr
    exit 1
}
'''


def _write_scene(folder, lines, payload):
    layout = folder / "scene.dat"
    layout.write_text("\n".join(lines) + "\n", encoding="ascii")
    script = folder / "open-vmd.tcl"
    script.write_text(SCENE_TCL, encoding="ascii")
    return {"vmd_script": script, "vmd_layout": layout, "vmd_coordinates": payload}


def structure_scene(folder, source, show_hydrogen):
    mode = source.suffix.lower().lstrip(".")
    payload = folder / f"preview.{mode}"
    shutil.copyfile(source, payload)
    return _write_scene(folder, [mode, "all" if show_hydrogen else "heavy"], payload)


def comparison_scene(folder, reference, aligned_atoms, target_suffix):
    first = reference.suffix.casefold().lstrip(".")
    second = target_suffix.lstrip(".")
    payload = folder / f"preview.{first}"
    aligned = folder / f"aligned.{second}"
    shutil.copyfile(reference, payload)
    # The aligned file is a display copy in the reference's Cartesian frame.
    # Its original box would have a different orientation after fitting.
    aligned_atoms.universe.dimensions = None
    aligned_atoms.write(str(aligned))
    return {**_write_scene(folder, [f"compare-{first}-{second}", "heavy"], payload), "vmd_aligned": aligned}


def density_scene(folder, source, grid, level):
    mode = source.suffix.lower().lstrip(".")
    payload = folder / f"preview.{mode}"
    shutil.copyfile(source, payload)
    return {**_write_scene(folder, [f"density-{mode}", f"{level:.9g}"], payload), "density_dx": grid}


def geometry_scene(folder, obstacles, overlay, seed, is_pocket):
    # Coordinates in the analysis CSV are nm. XYZ and VMD graphics use Å.
    blocks = [("obstacle", 2, obstacles)]
    coordinates, values = overlay[:3].T, overlay[3]
    if is_pocket:
        if np.any((values < 0) | (values > 1)):
            raise ValidationError("口袋占据比例超出 0–1 范围。")
        bins = np.minimum((values*5).astype(int), 4)
        for bin_id, color in enumerate((0, 10, 7, 4, 3)):
            blocks.append(("pocket", color, coordinates[bins == bin_id]))
    else:
        blocks.append(("route", 10, coordinates))
    blocks.append(("seed", 1, np.asarray([seed])))
    layout, payload = ["geometry", "spatial"], folder / "preview.xyz"
    offset = 0
    with payload.open("w", encoding="ascii") as handle:
        handle.write(f"{sum(len(points) for _, _, points in blocks)}\nAutoGMX geometry in angstroms\n")
        for role, color, points in blocks:
            if not len(points):
                continue
            layout.append(f"{role} {offset} {offset+len(points)-1} {color}")
            handle.writelines(f"C {10*x:.8g} {10*y:.8g} {10*z:.8g}\n" for x, y, z in points)
            offset += len(points)
    return _write_scene(folder, layout, payload)


def checked_scene_script(manifest):
    _, files = read_bundle(manifest, (DataType.SPATIAL_VIEW, DataType.SOLVENT_DENSITY))
    script, layout, coordinates = (files.get(key) for key in ("vmd_script", "vmd_layout", "vmd_coordinates"))
    if script is None or layout is None or coordinates is None:
        raise ValidationError("此预览没有 VMD 会话，请用当前版本重新运行三维预览任务。")
    folder = manifest.parent.resolve()
    if any(path.resolve().parent != folder for path in (script, layout, coordinates)) or script.name != "open-vmd.tcl" or layout.name != "scene.dat":
        raise ValidationError("VMD 会话文件必须位于预览任务目录。")
    with layout.open(encoding="ascii") as handle:
        mode = handle.readline().strip()
    expected = {"pdb": "preview.pdb", "gro": "preview.gro", "geometry": "preview.xyz",
                "density-pdb": "preview.pdb", "density-gro": "preview.gro"}
    for first in ("pdb", "gro"):
        for second in ("pdb", "gro"):
            expected[f"compare-{first}-{second}"] = f"preview.{first}"
    program = script.read_text(encoding="ascii")
    digest = hashlib.sha256(program.encode("ascii")).hexdigest()
    legacy = (mode in {"pdb", "gro", "geometry", "density-pdb", "density-gro"} and digest in {
              "28798cb7abd1e7916fb874407909656285c6c52aeb45d7b38cfe46ab2af6e20b",
              "c43a85faea03ffab0575cd4725c787c1e82d6b9fe3cc72b518c82f377567c7b9",
              } or
              (mode in {"pdb", "gro", "geometry"} and digest ==
               "0a8bb88c88e8215a7a1617508f76f03b445a140cdb58e33130dd47c8f1d498a0"))
    if coordinates.name != expected.get(mode) or (program != SCENE_TCL and not legacy):
        raise ValidationError("VMD 会话格式或脚本内容与当前 AutoGMX 不一致。请重新生成预览。")
    if mode.startswith("density-"):
        density = files.get("density_dx")
        if density is None or density.resolve().parent != folder or density.name != "density.dx":
            raise ValidationError("VMD 会话缺少同目录的 OpenDX 密度文件。")
    if mode.startswith("compare-"):
        aligned = files.get("vmd_aligned")
        if aligned is None or aligned.resolve().parent != folder or aligned.name != f"aligned.{mode.rsplit('-', 1)[1]}":
            raise ValidationError("VMD 叠合会话缺少同目录的已对齐目标结构。")
    return script
