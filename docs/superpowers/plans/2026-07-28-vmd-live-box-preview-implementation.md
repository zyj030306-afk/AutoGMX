# VMD Live Simulation-Box Preview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a single persistent VMD preview window that redraws the selected GROMACS simulation box in real time and reports whether every selected solute atom is enclosed.

**Architecture:** A dependency-light geometry module is the single source of truth for planned and measured box matrices. A small Qt controller debounces parameter changes and atomically publishes numeric state to a generated VMD Tcl watcher; the existing project page only supplies current atoms, selections, box controls, and lifecycle events. VMD polls one fixed state file without sockets or Shell commands, redraws the unit-cell edges in the same process, and preserves the user's camera.

**Tech Stack:** Python 3.10+, PySide6, standard-library dataclasses/math/pathlib/subprocess, existing AutoGMX VMD discovery and GROMACS GRO parsers, VMD Tcl, pytest.

## Global Constraints

- Target AutoGMX version is `0.5.53`, incrementally based on `0.5.52`.
- Keep GROMACS compatibility at `2020+`; derive cubic, dodecahedron and octahedron vectors from the official GROMACS definitions.
- VMD is the only 3D viewer for this feature; do not add an embedded renderer, VTK, PyVista or browser 3D dependency.
- Maintain one VMD process per project-page preview; box changes must never launch a second process.
- Use a 300 ms Qt debounce and a 250 ms VMD polling interval; accepted updates must appear within 0.8 s.
- Before preflight, label values `规划盒`; after a measured `editconf` result is available, label them `GROMACS 实际盒`.
- External processes use argument arrays with `shell=False`; Windows must not open an extra console.
- Do not open sockets, execute state-file content, use Tcl `eval`, or construct Shell strings.
- Preview files stay under `<project>/.autogmx_preview/vmd_box`; reject directory traversal and symlink escape.
- Do not modify the user's input structure, MD products, VMD preferences, or complete-trajectory VMD sessions.
- VMD absence or exit must not block saving configuration, preflight, or MD.
- The current source directory has no Git metadata. Execute each listed commit only when `git rev-parse --is-inside-work-tree` succeeds; otherwise record the completed test command in the handoff report and continue without initializing a repository.

## File Structure

- Create `workflow/box_preview.py`: official box matrices, volume, selected-coordinate extraction, containment, minimum face distance, PDB rendering and actual GRO preview parsing.
- Modify `workflow/box_selection.py`: consume the shared matrix builder and expose measured boxed-coordinate paths without changing existing report keys.
- Modify `analysis/vmd_integration.py`: serialize live preview state, render safe polling Tcl, create sessions and launch one visible VMD process.
- Create `app/gui/vmd_box_preview.py`: Qt debounce/process controller independent of `ProjectPage` widgets.
- Modify `app/gui/main_window.py`: add the preview row, VMD selection/probe worker wiring, live snapshot updates and post-preflight measured refresh.
- Create `tests/test_box_preview_v0553.py`: geometry, GRO and serialization tests.
- Create `tests/test_vmd_live_box_preview_v0553.py`: Tcl, launch, path safety and session-protocol tests.
- Create `tests/test_qt_vmd_box_preview_v0553.py`: Qt controller, debounce, one-process and UI-state tests.
- Modify `tests/test_qt_md_controls_v0537.py`: preserve existing parameter-page defaults and ordering.
- Modify `tests/test_vmd_integration_v0540.py`: prove the complete-trajectory VMD path remains unchanged.
- Modify `README.md`, `USER_GUIDE.md`, `MODIFICATION_NOTES.md`, version sources and `packaging/build_release_archives.py`: document and release `0.5.53`.

---

### Task 1: Create the shared GROMACS box-geometry core

**Files:**
- Create: `workflow/box_preview.py`
- Modify: `workflow/box_selection.py:24-118`
- Test: `tests/test_box_preview_v0553.py`

**Interfaces:**
- Consumes: `workflow.components.AtomRecord`, `workflow.components.Component`, the selected component IDs, a box type, and distance in nm.
- Produces: `BoxPreviewState`, `gromacs_box_vectors()`, `planned_box_preview()`, `evaluate_containment()`, `render_preview_pdb()`, `read_gro_preview()`, and `gro_box_vectors()`.

- [ ] **Step 1: Write failing official-vector and containment tests**

```python
from __future__ import annotations

import math
from pathlib import Path

import pytest

from workflow.box_preview import (
    evaluate_containment,
    gromacs_box_vectors,
    matrix_volume_nm3,
    read_gro_preview,
)


def test_official_gromacs_box_volume_ratios() -> None:
    d = 10.0
    extents = (6.0, 5.0, 4.0)
    cube = gromacs_box_vectors("cubic", extents, 2.0)
    dodeca = gromacs_box_vectors("dodecahedron", extents, 2.0)
    octa = gromacs_box_vectors("octahedron", extents, 2.0)
    assert matrix_volume_nm3(cube) == pytest.approx(d**3)
    assert matrix_volume_nm3(dodeca) / d**3 == pytest.approx(math.sqrt(2) / 2)
    assert matrix_volume_nm3(octa) / d**3 == pytest.approx(4 * math.sqrt(3) / 9)


def test_fractional_containment_counts_outside_atoms() -> None:
    vectors = ((4.0, 0.0, 0.0), (0.0, 4.0, 0.0), (0.0, 0.0, 4.0))
    result = evaluate_containment(
        ((1.0, 1.0, 1.0), (3.0, 3.0, 3.0), (4.01, 2.0, 2.0)),
        origin_nm=(0.0, 0.0, 0.0),
        vectors_nm=vectors,
    )
    assert result.atom_count == 3
    assert result.outside_atom_count == 1
    assert not result.inside
    assert result.minimum_face_distance_nm < 0


def test_read_gro_preview_parses_nine_component_box(tmp_path: Path) -> None:
    gro = tmp_path / "boxed.gro"
    gro.write_text(
        "preview\n1\n"
        "    1ALA     CA    1   0.100   0.200   0.300\n"
        "4.0 3.0 2.0 0.0 0.0 0.5 0.0 0.25 0.125\n",
        encoding="utf-8",
    )
    coordinates, vectors = read_gro_preview(gro)
    assert coordinates == ((0.1, 0.2, 0.3),)
    assert vectors == ((4.0, 0.0, 0.0), (0.5, 3.0, 0.0), (0.25, 0.125, 2.0))
```

- [ ] **Step 2: Run the tests and confirm the module is missing**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_box_preview_v0553.py -q
```

Expected: collection fails with `ModuleNotFoundError: workflow.box_preview`.

- [ ] **Step 3: Implement the immutable state and official matrices**

Create these public types and functions in `workflow/box_preview.py`:

```python
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, Sequence

from .components import AtomRecord, Component
from .errors import ValidationError

Vector3 = tuple[float, float, float]
Matrix3 = tuple[Vector3, Vector3, Vector3]
PreviewSource = Literal["planned", "actual"]


@dataclass(frozen=True)
class ContainmentResult:
    atom_count: int
    outside_atom_count: int
    minimum_face_distance_nm: float

    @property
    def inside(self) -> bool:
        return self.atom_count > 0 and self.outside_atom_count == 0


@dataclass(frozen=True)
class BoxPreviewState:
    schema_version: int
    revision: int
    structure_revision: int
    source: PreviewSource
    box_type: str
    origin_nm: Vector3
    vectors_nm: Matrix3
    atom_count: int
    outside_atom_count: int
    minimum_face_distance_nm: float
    volume_nm3: float

    @property
    def inside(self) -> bool:
        return self.atom_count > 0 and self.outside_atom_count == 0


def matrix_volume_nm3(vectors: Matrix3) -> float:
    a, b, c = vectors
    return abs(
        a[0] * (b[1] * c[2] - b[2] * c[1])
        - b[0] * (a[1] * c[2] - a[2] * c[1])
        + c[0] * (a[1] * b[2] - a[2] * b[1])
    )


def gromacs_box_vectors(
    box_type: str,
    extents_nm: Sequence[float],
    distance_nm: float,
) -> Matrix3:
    extents = tuple(max(0.01, float(value)) for value in extents_nm)
    if len(extents) != 3 or distance_nm < 0:
        raise ValidationError("Box preview requires three extents and a non-negative distance")
    diameter = math.sqrt(sum(value * value for value in extents))
    d = diameter + 2.0 * float(distance_nm)
    if box_type == "cubic":
        return ((d, 0.0, 0.0), (0.0, d, 0.0), (0.0, 0.0, d))
    if box_type == "dodecahedron":
        return ((d, 0.0, 0.0), (0.0, d, 0.0), (d / 2, d / 2, d / math.sqrt(2)))
    if box_type == "octahedron":
        return (
            (d, 0.0, 0.0),
            (d / 3, 2 * math.sqrt(2) * d / 3, 0.0),
            (-d / 3, math.sqrt(2) * d / 3, math.sqrt(6) * d / 3),
        )
    if box_type == "triclinic":
        lengths = tuple(value + 2.0 * float(distance_nm) for value in extents)
        return ((lengths[0], 0.0, 0.0), (0.0, lengths[1], 0.0), (0.0, 0.0, lengths[2]))
    raise ValidationError(f"Unsupported preview box type: {box_type}")
```

Implement the inverse-matrix fractional-coordinate calculation with the explicit 3×3 adjugate. For each fractional axis, calculate the physical cell height as `volume / norm(cross(other_vector_1, other_vector_2))`; the signed minimum face distance is the minimum of `fraction * height` and `(1 - fraction) * height` across all atoms and axes. Use tolerance `1e-7` for inside checks.

`planned_box_preview()` must select the same atoms as `box_selection._selected_atoms`, convert Å to nm, center their bounding-box midpoint at `0.5 * (a + b + c)`, and return revision `0`/structure revision `0`; the controller assigns live revisions later. `render_preview_pdb()` must render only selected atoms with coordinates in Å and deterministic `ATOM`/`HETATM`, chain, residue, serial and element fields. `read_gro_preview()` must parse fixed-column coordinates and the three/nine-value GRO box line without modifying the source file.

- [ ] **Step 4: Make box comparison consume the same matrices**

In `workflow/box_selection.py`, replace hard-coded `0.71`, `0.77` and vector-length estimates with:

```python
from .box_preview import gromacs_box_vectors, matrix_volume_nm3

vectors = gromacs_box_vectors(box_type, safe_extents, float(distance_nm))
volume = matrix_volume_nm3(vectors)
candidate["box_matrix_estimate_nm"] = [list(row) for row in vectors]
candidate["box_vectors_estimate_nm"] = [
    round(math.sqrt(sum(component * component for component in row)), 3)
    for row in vectors
]
```

Keep every pre-existing candidate key. Add the matrix key; do not rename the legacy vector-length key.

- [ ] **Step 5: Run focused geometry and existing science tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_box_preview_v0553.py tests\test_md_state_machine_v0541.py tests\test_qt_md_controls_v0537.py -q
```

Expected: all tests pass; existing candidate volume and recommendation assertions remain compatible.

- [ ] **Step 6: Commit when Git metadata exists**

```powershell
if (git rev-parse --is-inside-work-tree 2>$null) {
    git add workflow/box_preview.py workflow/box_selection.py tests/test_box_preview_v0553.py
    git commit -m "feat: add shared GROMACS box preview geometry"
} else {
    Write-Output 'No Git metadata; geometry task verified without commit.'
}
```

### Task 2: Add the safe persistent VMD state protocol

**Files:**
- Modify: `analysis/vmd_integration.py:29-64, 427-501, 684-744`
- Test: `tests/test_vmd_live_box_preview_v0553.py`
- Modify test: `tests/test_vmd_integration_v0540.py`

**Interfaces:**
- Consumes: `workflow.box_preview.BoxPreviewState`, trusted `VmdInstallation`, project preview directory and rendered PDB text.
- Produces: `VmdBoxPreviewLaunch`, `box_preview_session_dir()`, `write_vmd_box_preview_state()`, `render_vmd_box_preview_tcl()`, `prepare_vmd_box_preview_session()`, `launch_vmd_box_preview()`.

- [ ] **Step 1: Write failing serialization, Tcl and launch tests**

```python
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from analysis.vmd_integration import (
    VmdInstallation,
    launch_vmd_box_preview,
    prepare_vmd_box_preview_session,
    render_vmd_box_preview_tcl,
    write_vmd_box_preview_state,
)
from workflow.box_preview import BoxPreviewState


def _state(revision: int = 1) -> BoxPreviewState:
    return BoxPreviewState(
        1, revision, 1, "planned", "cubic", (0.0, 0.0, 0.0),
        ((4.0, 0.0, 0.0), (0.0, 4.0, 0.0), (0.0, 0.0, 4.0)),
        2, 0, 1.0, 64.0,
    )


def test_state_is_numeric_and_atomically_replaced(tmp_path: Path) -> None:
    path = write_vmd_box_preview_state(tmp_path, _state())
    text = path.read_text(encoding="utf-8")
    assert text.startswith("AUTOGMX_BOX_PREVIEW 1\n")
    assert "revision 1" in text
    assert "inside 1" in text
    assert "eval" not in text and "exec" not in text
    assert not path.with_suffix(".dat.tmp").exists()


def test_tcl_polls_without_socket_shell_or_eval() -> None:
    script = render_vmd_box_preview_tcl(poll_ms=250)
    assert "after 250 autogmx_poll" in script
    assert "draw line" in script
    assert "socket" not in script
    assert "exec " not in script
    assert "eval " not in script
    assert "display resetview" in script


def test_live_launch_passes_only_session_directory(tmp_path: Path) -> None:
    session = prepare_vmd_box_preview_session(
        tmp_path, "ATOM      1  CA  ALA A   1       0.000   0.000   0.000\nEND\n", _state(),
        ligand_resnames=(),
    )
    seen: dict[str, object] = {}

    class FakeProcess:
        pid = 731
        def poll(self):
            return None

    def fake_popen(command, **kwargs):
        seen["command"] = command
        seen["kwargs"] = kwargs
        return FakeProcess()

    launch = launch_vmd_box_preview(
        VmdInstallation(tmp_path / "vmd.exe", "1.9.4", "test", True, "ok"),
        session,
        popen=fake_popen,
        startup_delay=0.0,
    )
    assert launch.pid == 731
    assert seen["kwargs"]["shell"] is False
    assert seen["command"][-2:] == ["-args", str(tmp_path.resolve())]
```

- [ ] **Step 2: Run tests and confirm the public functions are missing**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_live_box_preview_v0553.py -q
```

Expected: import errors for the new live-preview interfaces.

- [ ] **Step 3: Implement the session types and fixed state format**

Add:

```python
@dataclass(frozen=True)
class VmdBoxPreviewLaunch:
    process: Any
    pid: int
    command: tuple[str, ...]
    session_dir: Path
    log_path: Path


def box_preview_session_dir(project_root: Path) -> Path:
    root = Path(project_root).expanduser().resolve()
    session = (root / ".autogmx_preview" / "vmd_box").resolve()
    if root not in session.parents:
        raise VmdIntegrationError("VMD box preview directory escaped the project root")
    if session.exists() and session.is_symlink():
        raise VmdIntegrationError("VMD box preview directory must not be a symbolic link")
    session.mkdir(parents=True, exist_ok=True)
    return session
```

`write_vmd_box_preview_state()` must write the exact fixed fields from the approved specification, format floats with `.9g`, write `box_state.dat.tmp`, flush it and replace `box_state.dat` with `os.replace()`. Reject non-finite floats, unsupported sources, non-positive revisions and matrices whose volume is zero.

- [ ] **Step 4: Render the watcher Tcl without executing state content**

Generate Tcl that:

1. requires exactly one `session_dir` argument;
2. opens fixed `box_state.dat` and tokenizes lines with `split`;
3. accepts only named numeric fields and rejects a bad magic/schema line;
4. compares integer `revision` and `structure_revision` with the last values;
5. reloads fixed `solute_preview.pdb` only when the structure revision changes;
6. creates Cartoon protein/nucleic representations and Licorice representations for the explicitly generated ligand residue list;
7. calculates the eight parallelepiped vertices from origin and vectors after converting nm to Å;
8. draws exactly 12 edges in VMD ColorID 7 for inside and ColorID 1 for outside;
9. calls `display resetview` only when the first structure is loaded;
10. schedules `after 250 autogmx_poll` and never calls `socket`, `exec` or `eval`.

Pass ligand residue names into the Tcl generator as validated uppercase `[A-Z0-9]{1,5}` values; reject unsafe names before rendering.

- [ ] **Step 5: Implement prepare and launch functions**

`prepare_vmd_box_preview_session()` writes `solute_preview.pdb`, `box_state.dat`, and `autogmx_box_preview.tcl` atomically and returns a mapping with resolved paths. `launch_vmd_box_preview()` uses:

```python
command = [
    str(installation.executable),
    "-e", str(script),
    "-args", str(session_dir),
]
process = popen(
    command,
    cwd=str(session_dir),
    stdin=subprocess.DEVNULL,
    stdout=log_handle,
    stderr=subprocess.STDOUT,
    shell=False,
    **_hidden_subprocess_options(),
)
```

After the injected `startup_delay` (default 0.35 s), fail with the log tail when `poll()` is neither `None` nor zero. Return the process object in `VmdBoxPreviewLaunch` so Qt can poll the same process without PID guessing.

- [ ] **Step 6: Run new and existing VMD tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_live_box_preview_v0553.py tests\test_vmd_integration_v0540.py -q
```

Expected: all tests pass; the full-trajectory session command and existing timeout behavior are unchanged.

- [ ] **Step 7: Commit when Git metadata exists**

```powershell
if (git rev-parse --is-inside-work-tree 2>$null) {
    git add analysis/vmd_integration.py tests/test_vmd_live_box_preview_v0553.py tests/test_vmd_integration_v0540.py
    git commit -m "feat: add persistent VMD box preview protocol"
} else {
    Write-Output 'No Git metadata; VMD protocol task verified without commit.'
}
```

### Task 3: Build the focused Qt live-preview controller

**Files:**
- Create: `app/gui/vmd_box_preview.py`
- Test: `tests/test_qt_vmd_box_preview_v0553.py`

**Interfaces:**
- Consumes: a callable returning `(project_root, pdb_text, ligand_resnames, BoxPreviewState)`, a validated `VmdInstallation`, and Task 2 session/launch functions.
- Produces: `BoxPreviewSnapshot`, `BoxPreviewUiStatus`, `publish_box_preview_snapshot()`, `VmdBoxPreviewController`, signals `status_changed(object)` and `launch_failed(str)`, and methods `schedule_update()`, `open_preview()`, `reconnect()`, `refresh_now()`, `set_measured_state(state, *, pdb_text)`, `note_actual_unavailable(message)`, and `shutdown()`.

- [ ] **Step 1: Write failing debounce and single-process tests**

```python
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.gui.vmd_box_preview import VmdBoxPreviewController


def test_rapid_changes_publish_once_and_keep_one_process(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    publishes: list[int] = []
    launches: list[object] = []
    revision = {"value": 0}

    def snapshot():
        revision["value"] += 1
        return SimpleNamespace(project_root=tmp_path, revision=revision["value"])

    controller = VmdBoxPreviewController(
        snapshot,
        publish=lambda item: publishes.append(item.revision),
        launcher=lambda installation, session: launches.append(session) or SimpleNamespace(
            process=SimpleNamespace(poll=lambda: None), pid=81,
        ),
        debounce_ms=30,
        process_poll_ms=20,
    )
    controller.schedule_update()
    controller.schedule_update()
    controller.schedule_update()
    QTest.qWait(80)
    assert len(publishes) == 1

    controller.open_preview(SimpleNamespace(validated=True))
    controller.open_preview(SimpleNamespace(validated=True))
    assert len(launches) == 1
    controller.shutdown()
    app.processEvents()
```

Add a second test where the fake process changes from `poll() is None` to return code zero; assert status becomes disconnected and `reconnect()` launches exactly once more.

- [ ] **Step 2: Run the test and confirm the controller module is missing**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_qt_vmd_box_preview_v0553.py -q
```

Expected: collection fails with `ModuleNotFoundError: app.gui.vmd_box_preview`.

- [ ] **Step 3: Implement controller state and timers**

Use this public surface:

```python
class VmdBoxPreviewController(QObject):
    status_changed = Signal(object)
    launch_failed = Signal(str)

    def __init__(
        self,
        snapshot_provider: Callable[[], BoxPreviewSnapshot],
        *,
        publish: Callable[[BoxPreviewSnapshot], object] = publish_box_preview_snapshot,
        launcher: Callable[[VmdInstallation, Mapping[str, object]], VmdBoxPreviewLaunch] = launch_vmd_box_preview,
        debounce_ms: int = 300,
        process_poll_ms: int = 500,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._snapshot_provider = snapshot_provider
        self._publish = publish
        self._launcher = launcher
        self._launch: VmdBoxPreviewLaunch | None = None
        self._installation: VmdInstallation | None = None
        self._pending_measured: BoxPreviewState | None = None
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(debounce_ms)
        self._debounce.timeout.connect(self.refresh_now)
        self._process_poll = QTimer(self)
        self._process_poll.setInterval(process_poll_ms)
        self._process_poll.timeout.connect(self._poll_process)
```

Define `publish_box_preview_snapshot(snapshot)` in the same module; it calls Task 2 `prepare_vmd_box_preview_session()` and returns the resulting session mapping. `schedule_update()` restarts the single-shot timer. `refresh_now()` obtains one snapshot, increments revision/structure revision only when their corresponding fingerprints changed, writes the session files, emits status, and never launches VMD. `open_preview()` first publishes a valid snapshot, then launches only when there is no process whose `poll()` is `None`. `reconnect()` requires a disconnected process and reuses the current session. `shutdown()` stops Qt timers but deliberately does not terminate VMD.

Define a frozen `BoxPreviewSnapshot` with exact fields `project_root`, `pdb_text`, `ligand_resnames`, `state`, and `structure_fingerprint`. Define a frozen `BoxPreviewUiStatus` with `level`, `text`, `details`, `connected`, `can_open`, and `can_reconnect`.

- [ ] **Step 4: Add measured-state precedence and invalid-snapshot recovery**

`set_measured_state(state, *, pdb_text)` accepts only `source == "actual"`, stores the state and measured solute PDB together, then schedules an update. `note_actual_unavailable(message)` preserves the planned state and adds an amber explanatory detail. Any subsequent user change to box type, distance, structure or selected IDs clears measured precedence and returns to a planned state. If snapshot generation fails, emit red status with the exception and leave the previous valid VMD state untouched.

- [ ] **Step 5: Run controller tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_qt_vmd_box_preview_v0553.py -q
```

Expected: all debounce, process reuse, disconnection, reconnection, measured precedence and shutdown tests pass.

- [ ] **Step 6: Commit when Git metadata exists**

```powershell
if (git rev-parse --is-inside-work-tree 2>$null) {
    git add app/gui/vmd_box_preview.py tests/test_qt_vmd_box_preview_v0553.py
    git commit -m "feat: add Qt controller for live VMD box preview"
} else {
    Write-Output 'No Git metadata; Qt controller task verified without commit.'
}
```

### Task 4: Integrate the preview row into the project parameter page

**Files:**
- Modify: `app/gui/main_window.py:13-21, 371-623, 1008-1018, 2640-2698`
- Modify test: `tests/test_qt_vmd_box_preview_v0553.py`
- Modify test: `tests/test_qt_md_controls_v0537.py:20-38`

**Interfaces:**
- Consumes: current `ProjectPage._structure_atoms`, `all_components`, `_selected_ids()`, `box_type`, `box_distance`, `project_root/output`, runtime VMD record and Task 3 controller.
- Produces: visible preview controls, `_box_preview_snapshot()`, `_schedule_box_preview_update()`, VMD probe callbacks and live UI status rendering.

- [ ] **Step 1: Add failing UI-order and status tests**

```python
def test_box_preview_controls_follow_box_comparison() -> None:
    app = QApplication.instance() or QApplication([])
    page = ProjectPage()
    assert page.vmd_box_open_button.text() == "打开实时预览"
    assert page.vmd_box_reconnect_button.text() == "重新连接"
    assert page.vmd_box_choose_button.text() == "选择 VMD…"
    assert not page.vmd_box_open_button.isEnabled()
    assert "尚未导入结构" in page.vmd_box_status.text()
    assert page.box_type.currentData() == "auto"
    assert page.box_distance.value() == 1.2
    page.deleteLater()
    app.processEvents()
```

Add a source-order assertion that `essential_form.addRow("盒型比较", self.box_summary)` appears before `essential_form.addRow("VMD 盒子预览", vmd_box_buttons)` and before temperature.

- [ ] **Step 2: Run the Qt tests and confirm controls are absent**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_qt_vmd_box_preview_v0553.py tests\test_qt_md_controls_v0537.py -q
```

Expected: failures report missing `vmd_box_*` attributes.

- [ ] **Step 3: Add the compact row and controller wiring**

Create three buttons and two word-wrapped labels in `ProjectPage.__init__`:

```python
self.vmd_box_open_button = QPushButton("打开实时预览")
self.vmd_box_reconnect_button = QPushButton("重新连接")
self.vmd_box_choose_button = QPushButton("选择 VMD…")
self.vmd_box_status = QLabel("尚未导入结构；识别后可查看当前盒子。")
self.vmd_box_geometry = QLabel("盒型、体积和最小边距将在这里显示。")
self.vmd_box_status.setObjectName("BoxPreviewNeutral")
self._box_preview_controller = VmdBoxPreviewController(
    self._box_preview_snapshot,
    parent=self,
)
```

Put the buttons in one zero-margin `QHBoxLayout`. Add rows immediately after `盒型比较` and before temperature. Connect controller status to `_render_box_preview_status()`, open/reconnect buttons to controller calls, and choose button to a background VMD probe using the already existing `VmdProbeWorker` and `RUNTIME_PREFIX / "install" / "vmd.json"` record.

- [ ] **Step 4: Build planned snapshots from current page state**

`_box_preview_snapshot()` must:

1. require `_structure_atoms`, `all_components`, at least one selected ID and a writable output/project path;
2. resolve `auto` to `compare_box_candidates(...)["recommended_type"]`;
3. call `planned_box_preview()` and `render_preview_pdb()` with the same selected IDs;
4. collect selected non-polymer residue names for VMD Licorice representations;
5. fingerprint the rendered PDB with SHA256;
6. return a `BoxPreviewSnapshot` without writing files.

Render status as:

```python
source_label = "GROMACS 实际盒" if state.source == "actual" else "规划盒"
containment = (
    f"全部 {state.atom_count:,} 个溶质原子位于盒内"
    if state.inside else
    f"有 {state.outside_atom_count:,} 个溶质原子位于盒外"
)
self.vmd_box_geometry.setText(
    f"{source_label} · {state.box_type} · {state.volume_nm3:.1f} nm³ · "
    f"最小几何边距 {state.minimum_face_distance_nm:.2f} nm · {containment}"
)
```

Use style object names for green/amber/red/gray status and extend the existing application stylesheet rather than inline CSS.

- [ ] **Step 5: Connect every relevant change without duplicate work**

Call `_schedule_box_preview_update()` from the existing box type/distance connections, `_component_selection_changed()`, successful `_scan()`, input replacement and output/project-path change. The controller's debounce is the only debounce; do not create a second timer in `ProjectPage`. Parameter changes clear measured precedence before scheduling.

During page destruction or main-window shutdown, call controller `shutdown()`; do not terminate the external VMD process.

- [ ] **Step 6: Run UI and existing parameter-page tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_qt_vmd_box_preview_v0553.py tests\test_qt_md_controls_v0537.py tests\test_main_window_startup_v0514.py -q
```

Expected: all tests pass; the new row is visible after box comparison, and existing Next/back/preflight buttons retain their behavior.

- [ ] **Step 7: Commit when Git metadata exists**

```powershell
if (git rev-parse --is-inside-work-tree 2>$null) {
    git add app/gui/main_window.py tests/test_qt_vmd_box_preview_v0553.py tests/test_qt_md_controls_v0537.py
    git commit -m "feat: add VMD live box controls to project page"
} else {
    Write-Output 'No Git metadata; project-page task verified without commit.'
}
```

### Task 5: Switch from planned vectors to measured preflight vectors

**Files:**
- Modify: `workflow/box_selection.py:122-188`
- Modify: `workflow/box_preview.py`
- Modify: `app/gui/main_window.py:4020-4140`
- Test: `tests/test_box_preview_v0553.py`
- Test: `tests/test_qt_vmd_box_preview_v0553.py`

**Interfaces:**
- Consumes: `reports/box_comparison.json`, the chosen actual box type and `preview_boxed_coordinates` emitted by measured preflight.
- Produces: `measured_box_preview(report_path, box_type) -> tuple[BoxPreviewState, str]` and a post-preflight controller update.

- [ ] **Step 1: Write failing measured-preview tests**

```python
def test_measured_preview_uses_boxed_gro_not_solvated_coordinates(tmp_path: Path) -> None:
    boxed = tmp_path / "dodecahedron_boxed.gro"
    boxed.write_text(
        "boxed\n1\n"
        "    1ALA     CA    1   1.000   1.000   1.000\n"
        "4.0 4.0 2.828427 0 0 0 0 2.0 2.0\n",
        encoding="utf-8",
    )
    report = tmp_path / "box_comparison.json"
    report.write_text(json.dumps({
        "candidates": [{
            "type": "dodecahedron",
            "measurement_status": "measured",
            "preview_boxed_coordinates": str(boxed),
        }],
    }), encoding="utf-8")
    state, pdb_text = measured_box_preview(report, "dodecahedron")
    assert state.source == "actual"
    assert state.atom_count == 1 and state.inside
    assert " CA " in pdb_text
```

Add a Qt test that invokes the successful validate completion branch with a measured report and asserts the controller receives `source == "actual"`. Add a failure fixture with missing boxed GRO and assert the prior planned state remains visible with an amber “实际盒尚不可用” note.

- [ ] **Step 2: Run focused tests and confirm measured interfaces are absent**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_box_preview_v0553.py tests\test_qt_vmd_box_preview_v0553.py -q
```

Expected: failures report missing `preview_boxed_coordinates` and `measured_box_preview`.

- [ ] **Step 3: Record the unsolvated measured coordinate path**

In `measure_box_candidates()`, add this field only after `editconf` and `solvate` both succeed:

```python
candidate.update({
    "measurement_status": "measured",
    "measured_box_values_nm": vectors,
    "measured_volume_nm3": box_volume_nm3(vectors),
    "measured_water_molecules": water_count,
    "measured_total_atoms": len(atoms),
    "preview_boxed_coordinates": str(boxed.resolve()),
    "preview_coordinates": str(solvated.resolve()),
})
```

Keep `preview_coordinates` for compatibility; VMD box preview uses `preview_boxed_coordinates` so the preview contains the selected solute without thousands of water atoms.

- [ ] **Step 4: Implement measured report loading**

`measured_box_preview()` must load JSON, locate exactly one matching candidate, require `measurement_status == "measured"`, resolve the boxed GRO, verify it remains under `<project>/.preflight/box_preview`, parse its coordinates/box vectors, evaluate containment, render a PDB, and return an actual `BoxPreviewState`. Reject missing, duplicated or escaped paths with `ValidationError`.

- [ ] **Step 5: Hook successful validate completion**

In the `code == 0` and `run_mode == "validate"` branch of `ProjectPage` process completion:

```python
try:
    state, pdb_text = measured_box_preview(
        self.project_root / "reports" / "box_comparison.json",
        str(self.active_config["box"]["type"]),
    )
    self._box_preview_controller.set_measured_state(state, pdb_text=pdb_text)
except (OSError, ValueError, ValidationError) as exc:
    self._box_preview_controller.note_actual_unavailable(str(exc))
```

Use the saved `active_config` box type, not the current unsaved combo value. If the user changes a box parameter after preflight, the controller immediately invalidates actual precedence and returns to the planned preview.

- [ ] **Step 6: Run measured integration and preflight tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_box_preview_v0553.py tests\test_qt_vmd_box_preview_v0553.py tests\test_validation_cache.py tests\test_project_environment_preflight_v0542.py -q
```

Expected: all tests pass; a cached validate path and a newly executed validate path both update measured preview without changing Next-button behavior.

- [ ] **Step 7: Commit when Git metadata exists**

```powershell
if (git rev-parse --is-inside-work-tree 2>$null) {
    git add workflow/box_selection.py workflow/box_preview.py app/gui/main_window.py tests/test_box_preview_v0553.py tests/test_qt_vmd_box_preview_v0553.py
    git commit -m "feat: show measured GROMACS box in live VMD preview"
} else {
    Write-Output 'No Git metadata; measured-preview task verified without commit.'
}
```

### Task 6: Harden lifecycle, accessibility and failure reporting

**Files:**
- Modify: `app/gui/vmd_box_preview.py`
- Modify: `app/gui/main_window.py`
- Modify: `analysis/vmd_integration.py`
- Test: `tests/test_qt_vmd_box_preview_v0553.py`
- Test: `tests/test_vmd_live_box_preview_v0553.py`

**Interfaces:**
- Consumes: Task 2 launch logs, Task 3 process handle and Task 4 UI controls.
- Produces: deterministic disconnected/error states, keyboard labels, high-DPI-safe layout and reusable log paths.

- [ ] **Step 1: Add failure-injection tests**

Add tests for:

```python
def test_vmd_exit_preserves_last_valid_state_and_enables_reconnect():
    # Fake process returns None once, then 9; controller must not erase state.
    assert status.connected is False
    assert status.can_reconnect is True
    assert "退出码 9" in status.details


def test_invalid_matrix_does_not_replace_live_state():
    # Publishing a zero-volume matrix raises; the previous state revision remains.
    assert controller.last_published_revision == 4
    assert emitted[-1].level == "error"
```

Also test missing VMD, invalid manually selected executable, unwritable preview directory, path with Chinese/spaces/parentheses, project-directory symlink escape, and user closing AutoGMX while fake VMD remains alive.

- [ ] **Step 2: Run tests and confirm failure states are incomplete**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_qt_vmd_box_preview_v0553.py tests\test_vmd_live_box_preview_v0553.py -q
```

Expected: new assertions fail until lifecycle handling is complete.

- [ ] **Step 3: Implement bounded recovery and actionable UI text**

- Poll the process every 500 ms only while a live launch exists.
- On exit, stop polling, keep the last PDB/state files, include exit code and `vmd_box_preview.log` path, disable Open, enable Reconnect.
- On missing VMD, set amber status and enable `选择 VMD…`; never call the launcher.
- On write/geometry error, emit red status and retain the last successful revision.
- Give each button a tooltip, accessible name and keyboard focus.
- Keep labels word-wrapped and let the form row expand horizontally; do not set a fixed pixel width.
- Use `QSizePolicy.Expanding` and the existing scroll area so maximized, narrow and high-DPI windows do not clip the row.

- [ ] **Step 4: Verify no command window, port or Tcl execution surface**

Run:

```powershell
$source = Get-Content -Raw 'analysis\vmd_integration.py'
if ($source -match 'socket|shell=True|\beval\b') { throw 'Unsafe VMD live-preview transport detected' }
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_live_box_preview_v0553.py -q
```

Expected: the static scan and all protocol tests pass. Occurrences inside comments that explain forbidden operations must be removed or phrased without the forbidden token so the scan remains literal and reviewable.

- [ ] **Step 5: Run Qt lifecycle tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_qt_vmd_box_preview_v0553.py tests\test_qt_md_controls_v0537.py tests\test_main_window_startup_v0514.py -q
```

Expected: all tests pass without leaked QThreads/QTimers or offscreen Qt warnings promoted to failures.

- [ ] **Step 6: Commit when Git metadata exists**

```powershell
if (git rev-parse --is-inside-work-tree 2>$null) {
    git add app/gui/vmd_box_preview.py app/gui/main_window.py analysis/vmd_integration.py tests/test_qt_vmd_box_preview_v0553.py tests/test_vmd_live_box_preview_v0553.py
    git commit -m "fix: harden VMD box preview lifecycle"
} else {
    Write-Output 'No Git metadata; lifecycle task verified without commit.'
}
```

### Task 7: Document, version, fully regress and package v0.5.53

**Files:**
- Modify: `README.md`
- Modify: `USER_GUIDE.md`
- Modify: `MODIFICATION_NOTES.md`
- Modify: `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py`, `install.py`
- Modify: `docker-compose.yml`, `packaging/installer.iss`, `packaging/installer.nsi`
- Create: `MODIFIED_FILES_V0553.md`
- Create: `PYTHON_TEST_REPORT_V0553.md`
- Modify: `packaging/build_release_archives.py`

**Interfaces:**
- Consumes: all completed code/tests and the approved design specification.
- Produces: consistent version `0.5.53`, user instructions, exact test report, one verified source ZIP and one SHA256 file.

- [ ] **Step 1: Update user documentation with exact behavior**

Document:

- location of `打开实时预览`, `重新连接` and `选择 VMD…`;
- one-window behavior and 0.8 s refresh target;
- green/amber/red/gray meanings;
- planning versus measured labels;
- expected slanted appearance of dodecahedron/octahedron periodic cells;
- VMD absence/exit recovery;
- `.autogmx_preview/vmd_box` contents and the fact that they are disposable preview files;
- explicit warning that geometric containment does not predict later protein motion.

- [ ] **Step 2: Bump every active version source to 0.5.53**

Run after editing:

```powershell
& '.\.test-venv\Scripts\python.exe' -c "import tomllib, version, app, workflow; from pathlib import Path; p=tomllib.loads(Path('pyproject.toml').read_text(encoding='utf-8'))['project']['version']; assert {version.__version__, app.__version__, workflow.__version__, p} == {'0.5.53'}; print('VersionConsistency=PASS')"
```

Expected: `VersionConsistency=PASS`.

- [ ] **Step 3: Compile and run the focused matrix**

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m compileall -q workflow analysis app installer tests install.py md_workflow.py launcher.py visual_installer.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_box_preview_v0553.py tests\test_vmd_live_box_preview_v0553.py tests\test_qt_vmd_box_preview_v0553.py tests\test_vmd_integration_v0540.py tests\test_qt_md_controls_v0537.py -q
```

Expected: compilation and all focused tests pass.

- [ ] **Step 4: Run the complete regression suite**

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: zero failures and zero unexpected skips. Record the exact passed/subtest count and elapsed time in `PYTHON_TEST_REPORT_V0553.md`; do not copy the previous release count.

- [ ] **Step 5: Create modification and test reports, then register them**

`MODIFIED_FILES_V0553.md` must enumerate geometry, VMD protocol, Qt controller, project-page integration, measured preflight handoff, tests, docs and version files. `PYTHON_TEST_REPORT_V0553.md` must include platform, Python/Qt mode, focused command/results, full command/results, compile result and the fact that tests use fake VMD rather than starting a user GUI.

Add both filenames to `SOURCE_FILES` in `packaging/build_release_archives.py`.

- [ ] **Step 6: Build and verify one source archive**

```powershell
& '.\.test-venv\Scripts\python.exe' packaging\build_release_archives.py --source-only
```

Expected outputs:

```text
dist/AutoGMX-Source-v0.5.53.zip
dist/AutoGMX-Source-v0.5.53.zip.sha256
```

Reopen the ZIP and assert it contains `workflow/box_preview.py`, `app/gui/vmd_box_preview.py`, all three new v0.5.53 test files, the approved spec, the implementation plan, modification report and test report. Assert it contains no `.test-venv`, `.pytest_cache`, `__pycache__`, `dist`, bytecode or nested ZIP/SHA file.

- [ ] **Step 7: Create a clean two-file handoff directory**

```powershell
$release = Join-Path (Resolve-Path '..\..').Path 'AutoGMX-v0.5.53-release'
if (Test-Path -LiteralPath $release) { throw "Refusing to overwrite existing release directory: $release" }
New-Item -ItemType Directory -Path $release | Out-Null
Copy-Item -LiteralPath '.\dist\AutoGMX-Source-v0.5.53.zip' -Destination $release
Copy-Item -LiteralPath '.\dist\AutoGMX-Source-v0.5.53.zip.sha256' -Destination $release
if ((Get-ChildItem -LiteralPath $release -File).Count -ne 2) { throw 'Release directory must contain exactly two files' }
```

Expected: the clean release directory contains only the source ZIP and matching SHA256.

- [ ] **Step 8: Commit when Git metadata exists**

```powershell
if (git rev-parse --is-inside-work-tree 2>$null) {
    git add README.md USER_GUIDE.md MODIFICATION_NOTES.md MODIFIED_FILES_V0553.md PYTHON_TEST_REPORT_V0553.md version.py pyproject.toml app/__init__.py workflow/__init__.py install.py docker-compose.yml packaging/installer.iss packaging/installer.nsi packaging/build_release_archives.py docs/superpowers/specs/2026-07-28-vmd-live-box-preview-design.md docs/superpowers/plans/2026-07-28-vmd-live-box-preview-implementation.md
    git commit -m "release: prepare AutoGMX 0.5.53"
} else {
    Write-Output 'No Git metadata; release task verified without commit.'
}
```

## Plan Self-Review

- Spec coverage: every approved requirement maps to Tasks 1–7, including official vectors, containment, one persistent VMD process, debounce/polling, planned/measured distinction, failure recovery, no new 3D dependency, tests and release.
- Placeholder scan: all interfaces, file paths, public names, test commands and expected outcomes are explicit; no unresolved placeholder remains.
- Type consistency: `BoxPreviewState` originates in Task 1; Task 2 serializes it; `BoxPreviewSnapshot` and `VmdBoxPreviewController` originate in Task 3; Tasks 4–6 consume the same names and field meanings.
- Scope: the plan implements the four existing ordinary box types only; arbitrary expert triclinic angles and embedded rendering remain outside this release.
