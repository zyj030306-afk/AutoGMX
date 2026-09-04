"""Qt controller for one persistent, file-driven VMD box preview."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Mapping

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from analysis.vmd_integration import (
    VmdBoxPreviewLaunch,
    VmdInstallation,
    launch_vmd_box_preview,
    prepare_vmd_box_preview_session,
)
from workflow.box_preview import BoxPreviewState


@dataclass(frozen=True)
class BoxPreviewSnapshot:
    project_root: Path
    pdb_text: str
    ligand_resnames: tuple[str, ...]
    state: BoxPreviewState
    structure_fingerprint: str


@dataclass(frozen=True)
class BoxPreviewUiStatus:
    level: str
    text: str
    details: str
    connected: bool
    can_open: bool
    can_reconnect: bool
    state: BoxPreviewState | None = None


def publish_box_preview_snapshot(snapshot: BoxPreviewSnapshot) -> Mapping[str, object]:
    return prepare_vmd_box_preview_session(
        snapshot.project_root,
        snapshot.pdb_text,
        snapshot.state,
        ligand_resnames=snapshot.ligand_resnames,
    )


class VmdBoxPreviewController(QObject):
    """Debounce preview updates and keep at most one VMD process connected."""

    status_changed = Signal(object)
    launch_failed = Signal(str)

    def __init__(
        self,
        snapshot_provider: Callable[[], BoxPreviewSnapshot],
        *,
        publish: Callable[[BoxPreviewSnapshot], Mapping[str, object]] = publish_box_preview_snapshot,
        launcher: Callable[[VmdInstallation, Mapping[str, object]], VmdBoxPreviewLaunch] = launch_vmd_box_preview,
        debounce_ms: int = 300,
        process_poll_ms: int = 500,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._snapshot_provider = snapshot_provider
        self._publish = publish
        self._launcher = launcher
        self._launch: VmdBoxPreviewLaunch | object | None = None
        self._installation: VmdInstallation | None = None
        self._last_session: Mapping[str, object] | None = None
        self._last_snapshot: BoxPreviewSnapshot | None = None
        self._last_geometry_key: tuple[object, ...] | None = None
        self._last_structure_fingerprint: str | None = None
        self._revision = 0
        self._structure_revision = 0
        self._measured_override: tuple[BoxPreviewState, str, str] | None = None
        self._actual_unavailable_note = ""
        self._disconnected_returncode: int | None = None
        self._disconnected_log = ""
        self._active_project_root: Path | None = None
        self._closed = False

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(max(1, int(debounce_ms)))
        self._debounce.timeout.connect(self.refresh_now)
        self._process_poll = QTimer(self)
        self._process_poll.setInterval(max(10, int(process_poll_ms)))
        self._process_poll.timeout.connect(self._poll_process)

    @property
    def connected(self) -> bool:
        if self._launch is None:
            return False
        process = getattr(self._launch, "process", None)
        poll = getattr(process, "poll", None)
        return bool(callable(poll) and poll() is None)

    @property
    def last_published_revision(self) -> int:
        return self._revision if self._last_snapshot is not None else 0

    def _geometry_key(self, state: BoxPreviewState) -> tuple[object, ...]:
        return (
            state.source,
            state.box_type,
            state.origin_nm,
            state.vectors_nm,
            state.atom_count,
            state.outside_atom_count,
            round(state.minimum_face_distance_nm, 12),
            round(state.volume_nm3, 12),
        )

    def _status_for_state(
        self,
        state: BoxPreviewState,
        *,
        connected: bool | None = None,
        text: str | None = None,
        details: str = "",
    ) -> BoxPreviewUiStatus:
        is_connected = self.connected if connected is None else bool(connected)
        if not details:
            source = "GROMACS 实际盒" if state.source == "actual" else "规划盒"
            containment = (
                f"全部 {state.atom_count:,} 个溶质原子位于盒内"
                if state.inside else
                f"有 {state.outside_atom_count:,} 个溶质原子位于盒外"
            )
            details = (
                f"{source} · {state.box_type} · {state.volume_nm3:.1f} nm³ · "
                f"最小几何边距 {state.minimum_face_distance_nm:.2f} nm · {containment}"
            )
            if self._actual_unavailable_note:
                details += f" · 实际盒尚不可用：{self._actual_unavailable_note}"
        level = "error" if not state.inside else ("success" if is_connected else "warning")
        disconnected = not is_connected and self._disconnected_returncode is not None
        if disconnected:
            text = "VMD 连接已断开"
            details += (
                f" · VMD 退出码 {self._disconnected_returncode}"
                f"；日志：{self._disconnected_log}"
            )
        return BoxPreviewUiStatus(
            level=level,
            text=text or ("VMD 实时预览已连接" if is_connected else "VMD 尚未启动"),
            details=details,
            connected=is_connected,
            can_open=not is_connected and not disconnected,
            can_reconnect=disconnected and self._installation is not None,
            state=state,
        )

    def _emit_error(self, message: str) -> None:
        previous = self._last_snapshot.state if self._last_snapshot else None
        self.status_changed.emit(BoxPreviewUiStatus(
            level="error",
            text="VMD 盒子预览更新失败",
            details=str(message),
            connected=self.connected,
            can_open=previous is not None and not self.connected,
            can_reconnect=self._disconnected_returncode is not None and self._installation is not None,
            state=previous,
        ))

    @Slot()
    def schedule_update(self) -> None:
        if not self._closed:
            self._debounce.start()

    def invalidate_measured(self) -> None:
        self._measured_override = None
        self._actual_unavailable_note = ""

    def set_measured_state(self, state: BoxPreviewState, *, pdb_text: str) -> None:
        if state.source != "actual":
            raise ValueError("Measured VMD preview state must use source='actual'")
        fingerprint = hashlib.sha256(str(pdb_text).encode("utf-8")).hexdigest()
        self._measured_override = (state, str(pdb_text), fingerprint)
        self._actual_unavailable_note = ""
        self.schedule_update()

    def note_actual_unavailable(self, message: str) -> None:
        self._actual_unavailable_note = str(message)
        if self._last_snapshot is not None:
            self.status_changed.emit(self._status_for_state(self._last_snapshot.state))

    def _snapshot_with_live_revisions(
        self,
        raw: BoxPreviewSnapshot,
    ) -> BoxPreviewSnapshot | None:
        if self._measured_override is not None:
            state, pdb_text, fingerprint = self._measured_override
            raw = replace(
                raw,
                state=state,
                pdb_text=pdb_text,
                structure_fingerprint=fingerprint,
            )
        if self.connected and self._active_project_root is not None:
            raw = replace(raw, project_root=self._active_project_root)
        geometry_key = self._geometry_key(raw.state)
        structure_changed = raw.structure_fingerprint != self._last_structure_fingerprint
        geometry_changed = geometry_key != self._last_geometry_key
        if not structure_changed and not geometry_changed and self._last_snapshot is not None:
            return None
        if structure_changed:
            self._structure_revision += 1
        if self._structure_revision < 1:
            self._structure_revision = 1
        self._revision += 1
        state = raw.state.with_revisions(self._revision, self._structure_revision)
        self._last_structure_fingerprint = raw.structure_fingerprint
        self._last_geometry_key = geometry_key
        return replace(raw, state=state)

    @Slot()
    def refresh_now(self) -> None:
        if self._closed:
            return
        try:
            raw = self._snapshot_provider()
            snapshot = self._snapshot_with_live_revisions(raw)
            if snapshot is None:
                if self._last_snapshot is not None:
                    self.status_changed.emit(self._status_for_state(self._last_snapshot.state))
                return
            session = self._publish(snapshot)
            self._last_snapshot = snapshot
            self._last_session = session
            self.status_changed.emit(self._status_for_state(snapshot.state))
        except Exception as exc:  # noqa: BLE001 - Qt user-facing boundary
            self._emit_error(f"{type(exc).__name__}: {exc}")

    def open_preview(self, installation: VmdInstallation) -> None:
        if self._closed:
            return
        if self.connected:
            if self._last_snapshot is not None:
                self.status_changed.emit(self._status_for_state(self._last_snapshot.state))
            return
        if not getattr(installation, "validated", False):
            self._emit_error("VMD 尚未通过验证；请先扫描或手动选择 VMD。")
            return
        self._installation = installation
        if self._last_session is None:
            self.refresh_now()
        if self._last_session is None or self._last_snapshot is None:
            return
        try:
            self._launch = self._launcher(installation, self._last_session)
            self._active_project_root = self._last_snapshot.project_root
            self._disconnected_returncode = None
            self._disconnected_log = ""
            self._process_poll.start()
            self.status_changed.emit(self._status_for_state(
                self._last_snapshot.state,
                connected=True,
                text=f"VMD 实时预览已连接（PID {getattr(self._launch, 'pid', '未知')}）",
            ))
        except Exception as exc:  # noqa: BLE001 - Qt user-facing boundary
            self._launch = None
            message = f"{type(exc).__name__}: {exc}"
            self.launch_failed.emit(message)
            self._emit_error(message)

    def reconnect(self) -> None:
        if self.connected:
            return
        if self._installation is None:
            self._emit_error("没有可用于重新连接的已验证 VMD。")
            return
        self._launch = None
        self._active_project_root = None
        self._last_session = None
        self._last_snapshot = None
        self._last_geometry_key = None
        self._last_structure_fingerprint = None
        self._disconnected_returncode = None
        self._disconnected_log = ""
        self.open_preview(self._installation)

    @Slot()
    def close_preview(self) -> None:
        """Close only the VMD process explicitly launched by this controller."""
        if self._launch is None:
            self._process_poll.stop()
            if self._last_snapshot is not None:
                self.status_changed.emit(self._status_for_state(
                    self._last_snapshot.state,
                    connected=False,
                    text="VMD 预览未在运行",
                ))
            return
        process = getattr(self._launch, "process", None)
        poll = getattr(process, "poll", None)
        terminate = getattr(process, "terminate", None)
        try:
            running = bool(callable(poll) and poll() is None)
            if running:
                if not callable(terminate):
                    raise RuntimeError("当前 VMD 启动记录不支持安全关闭")
                terminate()
        except Exception as exc:  # noqa: BLE001 - Qt user-facing boundary
            self._emit_error(f"关闭 VMD 预览失败：{type(exc).__name__}: {exc}")
            return
        self._process_poll.stop()
        self._launch = None
        self._active_project_root = None
        self._disconnected_returncode = None
        self._disconnected_log = ""
        if self._last_snapshot is not None:
            self.status_changed.emit(self._status_for_state(
                self._last_snapshot.state,
                connected=False,
                text="VMD 预览已关闭",
                details="已关闭由当前 AutoGMX 会话启动的 VMD；手动打开的其他 VMD 不受影响。",
            ))

    @Slot()
    def _poll_process(self) -> None:
        if self._launch is None:
            self._process_poll.stop()
            return
        process = getattr(self._launch, "process", None)
        poll = getattr(process, "poll", None)
        if not callable(poll):
            return
        returncode = poll()
        if returncode is None:
            return
        log_path = getattr(self._launch, "log_path", "")
        self._process_poll.stop()
        self._launch = None
        self._disconnected_returncode = int(returncode)
        self._disconnected_log = str(log_path)
        state = self._last_snapshot.state if self._last_snapshot else None
        self.status_changed.emit(BoxPreviewUiStatus(
            level="warning",
            text="VMD 连接已断开",
            details=f"VMD 已退出，退出码 {returncode}；日志：{log_path}",
            connected=False,
            can_open=False,
            can_reconnect=self._installation is not None and state is not None,
            state=state,
        ))

    def shutdown(self) -> None:
        """Stop AutoGMX timers while leaving the user's VMD window untouched."""
        self._closed = True
        self._debounce.stop()
        self._process_poll.stop()
