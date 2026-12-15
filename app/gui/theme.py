"""Shared visual identity for the AutoGMX desktop application.

The design is a calm "scientific instrument" system: cool slate ink on light
surfaces, a molecular teal accent (evoking aqueous solvent and molecular
viewers rather than a generic UI blue), and one deliberate signature — the
live GROMACS logs and telemetry render as a dark instrument console.

Everything here is presentation only; importing or applying the theme never
changes workflow behaviour.  Colours live in one token table so the palette
and the stylesheet can never drift apart.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QPalette
from PySide6.QtWidgets import QApplication


# 4-6 named tokens drive both the QPalette and the stylesheet below.
PALETTE: dict[str, str] = {
    "bg": "#ECF1F5",            # window background, cool laboratory white
    "surface": "#FFFFFF",       # inputs, cards, active tab
    "surface_alt": "#F5F8FA",   # alternating rows, progress trough
    "ink": "#17242E",           # primary text, deep slate
    "muted": "#5E7183",         # secondary text and hints
    "border": "#D5DEE6",        # default separators
    "border_strong": "#BCC9D4", # button outlines, scrollbar handle
    "accent": "#0E8A8F",        # molecular teal, primary actions
    "accent_dk": "#0A6B70",     # hover / pressed / heading text
    "accent_soft": "#DFF0F0",   # selection + pressed wash
    "console_bg": "#0E1D26",    # signature: instrument console panel
    "console_fg": "#BFE3DF",    # console text
    "danger": "#B23A2E",        # reserved for errors only
    "success": "#256548",
    "warning": "#855819",
    "danger_surface": "#FFF1EE",
}

SPACING = {"micro": 4, "control": 8, "form": 12, "panel": 16, "section": 24, "page": 32}
TYPOGRAPHY = {"page": "17pt", "section": "11pt", "label": "10pt", "hint": "9pt"}
RADIUS = {"control": 6, "panel": 8}

# Font stack that stays legible for a Chinese-language scientific UI.
_FONT_FAMILIES = [
    "Segoe UI", "Inter", "Microsoft YaHei UI", "Microsoft YaHei",
    "PingFang SC", "Noto Sans CJK SC", "Noto Sans", "DejaVu Sans",
]
_MONO_STACK = (
    '"Cascadia Mono", "Noto Sans Mono CJK SC", "Microsoft YaHei UI", '
    '"Consolas", "JetBrains Mono", "DejaVu Sans Mono", monospace'
)
_CJK_SAMPLE = "中文分子动力学模拟"
_CJK_FONT_NAMES = (
    "NotoSansCJK", "NotoSerifCJK", "NotoSansMonoCJK",
    "msyh", "msyhbd", "simhei", "simsun",
)


def _supports_chinese(font: QFont) -> bool:
    metrics = QFontMetrics(font)
    return all(metrics.inFontUcs4(ord(character)) for character in _CJK_SAMPLE)


def _candidate_font_files() -> list[Path]:
    """Find user-space Conda CJK fonts and installed Windows fonts under WSL."""
    roots: list[Path] = []
    conda_prefix = os.environ.get("CONDA_PREFIX")
    if conda_prefix:
        roots.append(Path(conda_prefix) / "fonts")
    roots.append(Path(sys.prefix) / "fonts")
    if sys.platform.startswith("linux"):
        # Reuse the user's licensed Windows fonts through the standard WSL
        # mount. Nothing is copied or redistributed.
        roots.append(Path("/mnt/c/Windows/Fonts"))
    elif sys.platform == "win32":
        windows = os.environ.get("WINDIR")
        if windows:
            roots.append(Path(windows) / "Fonts")

    files: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        try:
            candidates = root.rglob("*") if root != Path("/mnt/c/Windows/Fonts") else root.iterdir()
            for path in candidates:
                if len(files) >= 48:
                    return files
                if not path.is_file() or path.suffix.lower() not in {".ttf", ".otf", ".ttc"}:
                    continue
                lowered = path.name.lower()
                if not any(token.lower() in lowered for token in _CJK_FONT_NAMES):
                    continue
                resolved = path.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    files.append(resolved)
        except OSError:
            continue
    return files


def _load_cjk_application_fonts() -> list[str]:
    families: list[str] = []
    for path in _candidate_font_files():
        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id < 0:
            continue
        for family in QFontDatabase.applicationFontFamilies(font_id):
            if family not in families:
                families.append(family)
    return families


def configure_cjk_font(app: QApplication) -> dict[str, object]:
    """Select a font that actually contains Chinese glyphs, loading local fonts if needed."""
    preferred = [
        "Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC",
        "Noto Sans Mono CJK SC", "Noto Serif CJK SC", "SimHei", "SimSun",
    ]
    available = list(QFontDatabase.families())
    selected = next(
        (family for family in preferred if family in available and _supports_chinese(QFont(family))),
        None,
    )
    loaded: list[str] = []
    if selected is None:
        loaded = _load_cjk_application_fonts()
        available = list(QFontDatabase.families())
        ordered = [*preferred, *loaded, *available]
        selected = next(
            (family for family in dict.fromkeys(ordered) if family in available and _supports_chinese(QFont(family))),
            None,
        )

    font = QFont(selected) if selected else QFont()
    if not selected:
        font.setFamilies(_FONT_FAMILIES)
    font.setPointSize(10)
    app.setFont(font)
    ok = _supports_chinese(app.font())
    status = {
        "ok": ok,
        "family": app.font().family(),
        "loaded_families": loaded,
        "sample": _CJK_SAMPLE,
    }
    app.setProperty("autogmxCjkFontOk", ok)
    app.setProperty("autogmxCjkFontFamily", app.font().family())
    return status


def cjk_font_status(app: QApplication) -> dict[str, object]:
    return {
        "ok": _supports_chinese(app.font()),
        "family": app.font().family(),
        "sample": _CJK_SAMPLE,
    }


def _palette() -> QPalette:
    """Base colours so even un-styled widgets match the theme."""
    p = PALETTE
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(p["bg"]))
    pal.setColor(QPalette.WindowText, QColor(p["ink"]))
    pal.setColor(QPalette.Base, QColor(p["surface"]))
    pal.setColor(QPalette.AlternateBase, QColor(p["surface_alt"]))
    pal.setColor(QPalette.Text, QColor(p["ink"]))
    pal.setColor(QPalette.Button, QColor(p["surface"]))
    pal.setColor(QPalette.ButtonText, QColor(p["ink"]))
    pal.setColor(QPalette.Highlight, QColor(p["accent"]))
    pal.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
    pal.setColor(QPalette.ToolTipBase, QColor(p["ink"]))
    pal.setColor(QPalette.ToolTipText, QColor("#FFFFFF"))
    pal.setColor(QPalette.PlaceholderText, QColor(p["muted"]))
    pal.setColor(QPalette.Link, QColor(p["accent_dk"]))
    disabled_text = QColor(p["muted"])
    pal.setColor(QPalette.Disabled, QPalette.Text, disabled_text)
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, disabled_text)
    pal.setColor(QPalette.Disabled, QPalette.WindowText, disabled_text)
    return pal


def build_stylesheet() -> str:
    """Return the application Qt Style Sheet built from the token table."""
    p = PALETTE
    return f"""
    QMainWindow, QDialog, QWizard {{ background-color: {p['bg']}; }}
    QLabel {{ background: transparent; }}
    QListWidget#WorkspaceMatches {{
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        padding: 4px;
        outline: none;
    }}
    QListWidget#WorkspaceMatches::item {{ padding: 7px 10px; border-radius: 5px; }}
    QListWidget#WorkspaceMatches::item:selected {{
        background: {p['accent_soft']}; color: {p['accent_dk']}; font-weight: 600;
    }}
    QFrame#WorkspaceNavigation {{
        background: {p['surface_alt']};
        border-right: 1px solid {p['border']};
    }}
    QWidget#WorkspaceSurface {{ background: {p['surface']}; }}
    QLabel#NavigationBrand {{
        font-weight: 700;
        font-size: 16px;
        color: {p['ink']};
        padding: 2px 6px;
    }}
    QPushButton#NavigationItem {{
        background: transparent;
        border-color: transparent;
        text-align: left;
        padding: 7px 9px;
    }}
    QPushButton#NavigationItem:hover, QPushButton#NavigationItem:focus {{
        border-color: {p['accent']};
        color: {p['accent_dk']};
    }}
    QPushButton#NavigationItem:checked {{
        background: {p['accent_soft']};
        border-left: 3px solid {p['accent']};
        color: {p['accent_dk']};
        font-weight: 600;
    }}
    QFrame#WorkspaceHeader {{
        background: {p['surface']}; border-bottom: 1px solid {p['border']};
    }}
    QLabel#WorkspaceProduct {{ font-weight: 700; font-size: {TYPOGRAPHY['section']}; }}
    QLabel#WorkspaceContext, QLabel#NavigationGroup {{
        color: {p['muted']}; font-size: {TYPOGRAPHY['hint']};
    }}
    QLabel#WorkspaceContext[environmentState="ready"] {{ color: {p['success']}; }}
    QLabel#WorkspaceContext[environmentState="warning"] {{ color: {p['warning']}; }}
    QLabel#NavigationGroup {{ padding: {SPACING['control']}px 6px 2px 6px; font-weight: 600; }}
    QFrame#WorkflowNavigation {{
        background: {p['surface_alt']}; border: 1px solid {p['border']};
        border-radius: {RADIUS['panel']}px;
    }}
    QPushButton#WorkflowStep {{
        background: transparent; border: 1px solid transparent;
        border-radius: {RADIUS['control']}px; min-width: 0; padding: 5px 4px;
    }}
    QPushButton#WorkflowStep:hover {{ background: {p['surface']}; }}
    QPushButton#WorkflowStep:checked {{
        background: {p['accent_soft']}; color: {p['accent_dk']};
        border-color: {p['accent_soft']}; font-weight: 700;
    }}
    QPushButton#WorkflowStep:focus {{ border-color: {p['accent']}; }}
    QPushButton#Tertiary {{
        background: transparent; color: {p['accent_dk']}; border-color: {p['border']};
    }}
    QPushButton#Tertiary:hover {{ background: {p['accent_soft']}; }}
    QPushButton#Tertiary:disabled {{ color: {p['muted']}; background: transparent; }}
    QLabel#LiveSummary {{
        background: {p['surface_alt']}; border: 1px solid {p['border']};
        border-radius: {RADIUS['panel']}px; padding: {SPACING['control']}px;
    }}
    QPushButton#TaskTile {{
        text-align: left; padding: 12px 16px; min-height: 40px;
        font-weight: 600; border-color: {p['border']}; background: {p['surface']};
        border-radius: {RADIUS['panel']}px;
    }}
    QPushButton#TaskTile:hover, QPushButton#TaskTile:focus {{
        background: {p['accent_soft']}; border-color: {p['accent']};
    }}
    QPushButton#DangerCritical {{
        background: {p['danger']}; color: white; border-color: {p['danger']};
        font-weight: 700;
    }}
    QPushButton#DangerCritical:focus {{ border-color: {p['ink']}; }}
    QPushButton#DangerCritical:hover {{ background: #923026; }}
    QToolButton[popupMode="2"] {{
        border: 1px solid {p['border']}; border-radius: {RADIUS['control']}px;
        background: {p['surface']}; padding: 5px 14px 5px 6px;
    }}
    QToolButton[popupMode="2"]:focus {{ border-color: {p['accent']}; }}
    QPushButton#DangerCritical:disabled {{ background: {p['surface_alt']}; color: {p['muted']}; }}
    QLabel#PageTitle {{ font-weight: 700; font-size: {TYPOGRAPHY['page']}; color: {p['ink']}; }}
    QToolButton#SectionDisclosure {{
        text-align: left; border: 1px solid {p['border']}; border-radius: 6px;
        padding: 6px 10px; background: {p['surface']}; color: {p['ink']};
    }}
    QToolButton#SectionDisclosure:focus {{ border-color: {p['accent']}; }}

    QLineEdit, QPlainTextEdit, QComboBox, QAbstractSpinBox {{
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 6px;
        padding: 5px 8px;
        min-height: 20px;
        selection-background-color: {p['accent']};
        selection-color: #FFFFFF;
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{
        border: 1px solid {p['accent']};
    }}
    QComboBox:disabled, QLineEdit:disabled, QAbstractSpinBox:disabled {{
        background-color: {p['bg']}; color: {p['muted']};
    }}
    QComboBox QAbstractItemView {{
        background-color: {p['surface']};
        border: 1px solid {p['border_strong']};
        selection-background-color: {p['accent_soft']};
        selection-color: {p['ink']};
        outline: 0;
    }}

    QPushButton {{
        background-color: {p['surface']};
        border: 1px solid {p['border_strong']};
        border-radius: 6px;
        padding: 6px 14px;
        min-height: 20px;
    }}
    QPushButton:hover {{ border-color: {p['accent']}; color: {p['accent_dk']}; }}
    QPushButton:pressed {{ background-color: {p['accent_soft']}; }}
    QPushButton:disabled {{ color: {p['muted']}; border-color: {p['border']}; background-color: {p['bg']}; }}

    QPushButton#Primary {{
        background-color: {p['accent']};
        border: 1px solid {p['accent_dk']};
        color: #FFFFFF;
        font-weight: 600;
        padding: 8px 18px;
    }}
    QPushButton#Primary:hover {{ background-color: {p['accent_dk']}; color: #FFFFFF; }}
    QPushButton#Primary:pressed {{ background-color: {p['accent_dk']}; }}
    QPushButton#Primary:disabled {{ background-color: {p['border']}; border-color: {p['border']}; color: {p['muted']}; }}

    QPushButton#Secondary {{
        background-color: transparent;
        border: 1px solid {p['accent']};
        color: {p['accent_dk']};
        font-weight: 600;
    }}
    QPushButton#Secondary:hover {{ background-color: {p['accent_soft']}; color: {p['accent_dk']}; }}

    QPushButton#Danger {{
        background-color: transparent;
        border: 1px solid {p['danger']};
        color: {p['danger']};
        font-weight: 600;
    }}
    QPushButton#Danger:hover {{ background-color: #FFF1EE; color: {p['danger']}; }}
    QPushButton#Danger:pressed {{ background-color: #FFE4DE; }}
    QPushButton#Danger:disabled {{
        background-color: {p['bg']};
        border-color: {p['border']};
        color: {p['muted']};
    }}

    QLabel#Title {{ font-size: 22pt; font-weight: 800; color: {p['ink']}; }}
    QLabel#Subtitle {{ color: {p['muted']}; font-size: 11pt; }}
    QLabel#SectionHeader {{
        color: {p['accent_dk']};
        font-size: 11pt;
        font-weight: 700;
        border-left: 3px solid {p['accent']};
        padding: 2px 0 2px 8px;
        margin-top: 8px;
    }}
    QLabel#Hint {{ color: {p['muted']}; font-size: 9pt; }}
    QLabel#BoxPreviewNeutral,
    QLabel#BoxPreviewSuccess,
    QLabel#BoxPreviewWarning,
    QLabel#BoxPreviewError {{
        border: 1px solid {p['border']};
        border-left-width: 4px;
        border-radius: 6px;
        padding: 7px 9px;
        background-color: {p['surface_alt']};
        color: {p['ink']};
        font-weight: 600;
    }}
    QLabel#BoxPreviewNeutral {{ border-left-color: {p['muted']}; }}
    QLabel#BoxPreviewSuccess {{ border-left-color: {p['accent']}; background-color: {p['accent_soft']}; }}
    QLabel#BoxPreviewWarning {{ border-left-color: #A16600; background-color: #FFF7E6; }}
    QLabel#BoxPreviewError {{ border-left-color: {p['danger']}; background-color: #FFF1EE; }}
    QLabel#Telemetry {{
        font-family: {_MONO_STACK};
        color: {p['ink']};
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 6px;
        padding: 6px 10px;
    }}

    QPlainTextEdit#Console {{
        background-color: {p['console_bg']};
        color: {p['console_fg']};
        border: 1px solid {p['accent_dk']};
        border-radius: 8px;
        padding: 8px;
        font-family: {_MONO_STACK};
        font-size: 10pt;
        selection-background-color: {p['accent']};
        selection-color: #FFFFFF;
    }}

    QPlainTextEdit#ErrorConsole {{
        background-color: #FFF7F5;
        color: {p['ink']};
        border: 1px solid {p['danger']};
        border-left: 4px solid {p['danger']};
        border-radius: 7px;
        padding: 8px;
        font-family: {_MONO_STACK};
        font-size: 9.5pt;
        selection-background-color: {p['danger']};
        selection-color: #FFFFFF;
    }}

    QSplitter#AdjustablePanelSplitter::handle {{
        background-color: {p['surface_alt']};
        border: 1px solid {p['border_strong']};
        border-radius: 3px;
    }}
    QSplitter#AdjustablePanelSplitter::handle:vertical {{
        height: 8px;
        margin: 2px 36px;
    }}
    QSplitter#AdjustablePanelSplitter::handle:hover,
    QSplitter#AdjustablePanelSplitter::handle:pressed {{
        background-color: {p['accent_soft']};
        border-color: {p['accent']};
    }}

    QTreeWidget, QTreeView {{
        background-color: {p['surface']};
        border: 1px solid {p['border']};
        border-radius: 6px;
        alternate-background-color: {p['surface_alt']};
    }}
    QTreeWidget::item {{ padding: 3px 2px; }}
    QTreeWidget::item:selected {{ background-color: {p['accent_soft']}; color: {p['ink']}; }}
    QHeaderView::section {{
        background-color: {p['surface_alt']};
        color: {p['muted']};
        border: none;
        padding: 4px 6px;
    }}

    QTabWidget::pane {{
        border: 1px solid {p['border']};
        border-radius: 8px;
        top: -1px;
        background: {p['surface']};
    }}
    QTabBar::tab {{
        background: transparent;
        color: {p['muted']};
        padding: 8px 18px;
        margin-right: 2px;
        border: 1px solid transparent;
        border-top-left-radius: 8px;
        border-top-right-radius: 8px;
        font-weight: 600;
    }}
    QTabBar::tab:selected {{
        color: {p['accent_dk']};
        background: {p['surface']};
        border: 1px solid {p['border']};
        border-bottom-color: {p['surface']};
    }}
    QTabBar::tab:hover {{ color: {p['accent_dk']}; }}
    QTabWidget#WorkspaceTabs QTabBar::tab {{
        padding: 7px 7px;
        margin-right: 0;
    }}

    QProgressBar {{
        border: 1px solid {p['border']};
        border-radius: 8px;
        background-color: {p['surface_alt']};
        text-align: center;
        min-height: 18px;
        color: {p['ink']};
    }}
    QProgressBar::chunk {{ background-color: {p['accent']}; border-radius: 7px; }}

    QScrollArea {{ border: none; background: transparent; }}
    QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {p['border_strong']}; border-radius: 5px; min-height: 32px; }}
    QScrollBar::handle:vertical:hover {{ background: {p['accent']}; }}
    QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: {p['border_strong']}; border-radius: 5px; min-width: 32px; }}
    QScrollBar::handle:horizontal:hover {{ background: {p['accent']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

    QCheckBox {{ spacing: 8px; }}
    QCheckBox:disabled {{ color: {p['muted']}; }}

    QToolTip {{ background-color: {p['ink']}; color: #FFFFFF; border: none; padding: 5px 8px; }}
    """


def apply_theme(app: QApplication) -> None:
    """Apply the AutoGMX visual identity to a running QApplication."""
    app.setStyle("Fusion")
    configure_cjk_font(app)
    app.setPalette(_palette())
    app.setStyleSheet(build_stylesheet())
