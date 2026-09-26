#!/usr/bin/env python3
"""PyInstaller entry point for the self-contained Windows setup executable."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _bundle_payload() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    payload = base / "payload"
    if not payload.is_dir():
        raise RuntimeError(f"安装包缺少 payload：{payload}")
    return payload


def _default_application_root() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return (base / "AutoGMX").resolve()
    return (Path.home() / ".local" / "share" / "autogmx").resolve()


def _location_preference_path() -> Path:
    override = os.environ.get("AUTOGMX_LOCATION_FILE")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return (base / "AutoGMX-bootstrap" / "install-location.json").resolve()
    return (Path.home() / ".config" / "autogmx" / "install-location.json").resolve()


def _load_saved_application_root() -> Path | None:
    path = _location_preference_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        selected = Path(str(data["application_root"])).expanduser()
        return selected.resolve() if selected.is_absolute() else None
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _save_application_root(root: Path) -> None:
    path = _location_preference_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"schema_version": 1, "application_root": str(root.resolve())}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def _application_root() -> Path:
    override = os.environ.get("AUTOGMX_APP_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    return _load_saved_application_root() or _default_application_root()


def _choose_application_root(initial: Path) -> Path | None:
    """Show the first visual step before any persistent payload is installed."""
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    window = tk.Tk()
    window.title("AutoGMX 安装位置")
    window.geometry("700x280")
    window.resizable(False, False)
    selected: list[Path] = []
    value = tk.StringVar(value=str(initial))

    frame = ttk.Frame(window, padding=22)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="选择 AutoGMX 安装位置", font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w")
    ttk.Label(
        frame,
        text=(
            "程序文件、运行环境和下载缓存都将放在这个目录中。\n"
            "建议选择专用且路径较短的目录，例如 F:\\AutoGMX。"
        ),
        justify="left",
    ).pack(anchor="w", pady=(8, 16))
    row = ttk.Frame(frame)
    row.pack(fill="x")
    entry = ttk.Entry(row, textvariable=value)
    entry.pack(side="left", fill="x", expand=True)

    def browse() -> None:
        chosen = filedialog.askdirectory(title="选择 AutoGMX 安装目录", initialdir=value.get() or str(initial))
        if chosen:
            value.set(chosen)

    ttk.Button(row, text="浏览…", command=browse).pack(side="left", padx=(8, 0))
    ttk.Label(frame, text="运行环境：<所选目录>\\runtime    包缓存：<所选目录>\\pkgs").pack(anchor="w", pady=(10, 0))

    def proceed() -> None:
        raw = value.get().strip()
        if not raw:
            messagebox.showerror("位置无效", "请选择安装目录。", parent=window)
            return
        target = Path(raw).expanduser()
        if not target.is_absolute():
            messagebox.showerror("位置无效", "安装目录必须是绝对路径。", parent=window)
            return
        target = target.resolve()
        if target == Path(target.anchor):
            messagebox.showerror("位置无效", "请不要直接选择磁盘根目录；请创建 AutoGMX 子目录。", parent=window)
            return
        if len(str(target)) > 60 and not messagebox.askyesno(
            "路径较长",
            "该目录路径较长，科学软件包内部文件可能触及 Windows 路径限制。仍要继续吗？",
            parent=window,
        ):
            return
        try:
            target.mkdir(parents=True, exist_ok=True)
            probe = target / ".autogmx-write-test"
            probe.write_text("ok", encoding="ascii")
            probe.unlink()
        except OSError as exc:
            messagebox.showerror("目录不可写", f"无法写入所选目录：\n{exc}", parent=window)
            return
        selected.append(target)
        window.destroy()

    buttons = ttk.Frame(frame)
    buttons.pack(fill="x", pady=(22, 0))
    ttk.Button(buttons, text="取消", command=window.destroy).pack(side="right")
    ttk.Button(buttons, text="下一步：安装设置 →", command=proceed).pack(side="right", padx=(0, 10))
    entry.focus_set()
    window.protocol("WM_DELETE_WINDOW", window.destroy)
    window.mainloop()
    return selected[0] if selected else None


def stage_payload(application_root: Path | None = None) -> Path:
    """Verify and atomically refresh program files in a persistent user directory."""
    source = _bundle_payload()
    manifest_path = source / "payload-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    root = (application_root or _application_root()).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    for item in manifest.get("files", []):
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise RuntimeError(f"安装包包含非法路径：{relative}")
        origin = source / relative
        if not origin.is_file() or _sha256(origin) != item["sha256"]:
            raise RuntimeError(f"安装包资源校验失败：{relative}")
        destination = root / relative
        if destination.is_file() and destination.stat().st_size == origin.stat().st_size:
            try:
                if _sha256(destination) == item["sha256"]:
                    continue
            except OSError:
                pass
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".setup-new")
        shutil.copy2(origin, temporary)
        temporary.replace(destination)
    (root / "payload-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    if getattr(sys, "frozen", False):
        installed_exe = root / "AutoGMX-Setup.exe"
        current_exe = Path(sys.executable).resolve()
        if current_exe != installed_exe.resolve():
            temporary_exe = installed_exe.with_suffix(".exe.setup-new")
            shutil.copy2(current_exe, temporary_exe)
            try:
                temporary_exe.replace(installed_exe)
            except PermissionError:
                temporary_exe.unlink(missing_ok=True)
    return root


def _hide_console() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        window = ctypes.windll.kernel32.GetConsoleWindow()
        if window:
            ctypes.windll.user32.ShowWindow(window, 0)
    except (AttributeError, OSError):
        pass


def _show_error(message: str) -> None:
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "AutoGMX Setup", 0x10)
            return
        except (AttributeError, OSError):
            pass
    print(message, file=sys.stderr)


def _configure_utf8_stdio() -> None:
    """Keep Chinese installer logs readable when the frozen child is piped."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main() -> int:
    _configure_utf8_stdio()
    arguments = sys.argv[1:]
    selected_root: Path | None = None
    if not arguments and not os.environ.get("AUTOGMX_APP_ROOT"):
        _hide_console()
        try:
            selected_root = _choose_application_root(_application_root())
        except (OSError, RuntimeError) as exc:
            _show_error(f"无法打开安装位置选择窗口：\n{exc}")
            return 2
        if selected_root is None:
            return 0
    try:
        root = stage_payload(selected_root)
        if selected_root is not None:
            _save_application_root(root)
    except (OSError, ValueError, json.JSONDecodeError, RuntimeError) as exc:
        _show_error(f"AutoGMX 安装包无法释放程序文件：\n{exc}")
        return 2
    os.environ["AUTOGMX_APP_ROOT"] = str(root)
    os.chdir(root)
    if arguments and arguments[0] == "--run-installer-cli":
        from install import main as installer_main
        return installer_main(arguments[1:])
    if arguments and arguments[0] == "--launch-autogmx":
        from launcher import main as launcher_main
        return launcher_main(arguments[1:])
    _hide_console()
    from visual_installer import main as visual_main
    return visual_main()


if __name__ == "__main__":
    raise SystemExit(main())
