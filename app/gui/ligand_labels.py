"""Read project-local display labels without renaming scientific identifiers."""

import json
from pathlib import Path
import re
import stat


def ligand_display_labels(inputs) -> dict[str, str]:
    """Only canonical same-project production files may borrow project labels.

    Detached/external datasets remain unknown: directory order and L01 numbers
    are not evidence for chemical identity. Metadata is display-only.
    """
    topology = getattr(inputs, 'topology', None)
    trajectory = getattr(inputs, 'trajectory', None)
    if topology is None or trajectory is None:
        return {}
    topology, trajectory = Path(topology).absolute(), Path(trajectory).absolute()
    if (topology.name.lower() != 'md.tpr' or trajectory.stem.lower() != 'md'
            or topology.parent != trajectory.parent):
        return {}
    stage = topology.parent
    if re.fullmatch(r'replica_\d{3,}', stage.name):
        stage = stage.parent
    if stage.name != '09_md':
        return {}
    metadata = stage.parent / '02_topology' / 'topology_components.json'
    try:
        # Do not follow links/junctions to another project's metadata or inputs.
        for path in {topology, trajectory, metadata, *topology.parents, *metadata.parents}:
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                return {}
        if not stat.S_ISREG(metadata.stat().st_mode):
            return {}
        limit = 2 * 1024 * 1024
        with metadata.open('rb') as handle:
            raw = handle.read(limit + 1)
        if len(raw) > limit:
            return {}
        data = json.loads(raw.decode('utf-8-sig'))
    except (OSError, ValueError, UnicodeError, RecursionError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get('ligands'), list):
        return {}
    candidates: dict[str, set[tuple[str, str]]] = {}
    invalid = set()
    for item in data['ligands']:
        if not isinstance(item, dict):
            continue
        name = item.get('residue_name')
        if not isinstance(name, str):
            continue
        name = name.strip().upper()
        identity, label = item.get('component_id'), item.get('component_label')
        if (not isinstance(identity, str) or not identity.strip()
                or not isinstance(label, str) or not label.strip()
                or len(label) > 512 or any(ord(c) < 32 for c in label)):
            invalid.add(name)
            continue
        candidates.setdefault(name, set()).add((identity, label.strip()))
    return {
        name: next(iter(values))[1] for name, values in candidates.items()
        if name not in invalid and len(values) == 1
        and name in getattr(inputs, 'ligand_resnames', ())
    }
