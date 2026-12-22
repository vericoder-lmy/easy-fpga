"""Theme definitions and QSS stylesheet generator for Claude, ChatGPT, and Gemini skins."""

from dataclasses import dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class ThemePalette:
    id: str
    name: str
    mode: str  # "light" or "dark"
    badge_text: str

    # Surfaces
    bg_window: str
    bg_sidebar: str
    bg_card: str
    bg_input: str
    bg_hover: str
    bg_terminal: str
    bg_plot: str

    # Borders
    border: str
    border_strong: str

    # Text
    text_primary: str
    text_secondary: str
    text_muted: str
    text_on_accent: str

    # Accents
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str
    accent_gradient: str  # CSS linear-gradient or solid color for primary CTA

    # Semantic
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    danger: str
    danger_soft: str
    info: str

    # Terminal syntax colors
    rx_color: str
    tx_color: str
    timestamp_color: str
    hex_color: str
    err_color: str
    warn_color: str
    ok_color: str

    # Plotter
    plot_grid: str
    plot_axis: str
    plot_channels: Tuple[str, ...]

    # Geometry
    radius_card: int
    radius_control: int
    radius_pill: int


THEMES: Dict[Tuple[str, str], ThemePalette] = {
    # ==================== CLAUDE ====================
    ("claude", "light"): ThemePalette(
        id="claude",
        name="Claude",
        mode="light",
        badge_text="Warm Parchment",
        bg_window="#FAF9F5",
        bg_sidebar="#F2EFE7",
        bg_card="#FFFFFF",
        bg_input="#FFFFFF",
        bg_hover="#ECE8DD",
        bg_terminal="#F6F4EC",
        bg_plot="#FCFBF7",
        border="#E3DFD3",
        border_strong="#CEC8B8",
        text_primary="#1F1E1C",
        text_secondary="#5E5B52",
        text_muted="#8D887C",
        text_on_accent="#FFFFFF",
        accent="#D97757",
        accent_hover="#C66646",
        accent_pressed="#B3583A",
        accent_soft="#F7E8E1",
        accent_gradient="qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #D97757, stop:1 #C96442)",
        success="#2E7D5B",
        success_soft="#E4F2EC",
        warning="#B97817",
        warning_soft="#FBF1DE",
        danger="#C54646",
        danger_soft="#FBE9E9",
        info="#466F96",
        rx_color="#2E7D5B",
        tx_color="#C96442",
        timestamp_color="#948E82",
        hex_color="#6E5A9E",
        err_color="#C54646",
        warn_color="#B97817",
        ok_color="#2E7D5B",
        plot_grid="#E8E3D7",
        plot_axis="#7A756A",
        plot_channels=("#D97757", "#2E7D5B", "#6B5CA5", "#C48B28", "#C84B5B", "#3B7A9E"),
        radius_card=12,
        radius_control=8,
        radius_pill=14,
    ),
    ("claude", "dark"): ThemePalette(
        id="claude",
        name="Claude",
        mode="dark",
        badge_text="Warm Charcoal",
        bg_window="#1C1B18",
        bg_sidebar="#22211E",
        bg_card="#282723",
        bg_input="#302E2A",
        bg_hover="#373530",
        bg_terminal="#161513",
        bg_plot="#191815",
        border="#3A3832",
        border_strong="#4E4B43",
        text_primary="#F2EFE9",
        text_secondary="#B0AAA0",
        text_muted="#7D786F",
        text_on_accent="#FFFFFF",
        accent="#E08262",
        accent_hover="#EB9274",
        accent_pressed="#CC7050",
        accent_soft="#3D2A23",
        accent_gradient="qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #E08262, stop:1 #CC6C4C)",
        success="#52B788",
        success_soft="#1E352B",
        warning="#E5A93C",
        warning_soft="#3A2F1B",
        danger="#E56B6F",
        danger_soft="#3C2224",
        info="#7AA6D6",
        rx_color="#67C99A",
        tx_color="#EB9274",
        timestamp_color="#7D786F",
        hex_color="#B39DDB",
        err_color="#F0787C",
        warn_color="#F0B856",
        ok_color="#67C99A",
        plot_grid="#2D2C28",
        plot_axis="#9B958B",
        plot_channels=("#E08262", "#52B788", "#A78BFA", "#E5A93C", "#F0787C", "#60A5FA"),
        radius_card=12,
        radius_control=8,
        radius_pill=14,
    ),
    # ==================== CHATGPT ====================
    ("chatgpt", "light"): ThemePalette(
        id="chatgpt",
        name="ChatGPT",
        mode="light",
        badge_text="Minimal Neutral",
        bg_window="#FFFFFF",
        bg_sidebar="#F7F7F8",
        bg_card="#FFFFFF",
        bg_input="#F4F4F4",
        bg_hover="#ECECEC",
        bg_terminal="#F9F9FB",
        bg_plot="#FFFFFF",
        border="#E5E5E5",
        border_strong="#D1D1D6",
        text_primary="#0D0D0D",
        text_secondary="#5D5D5D",
        text_muted="#8E8EA0",
        text_on_accent="#FFFFFF",
        accent="#10A37F",
        accent_hover="#0E8F6F",
        accent_pressed="#0A7A5E",
        accent_soft="#E6F6F2",
        accent_gradient="qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10A37F, stop:1 #0D8E6E)",
        success="#10A37F",
        success_soft="#E6F6F2",
        warning="#D97706",
        warning_soft="#FEF3C7",
        danger="#DC2626",
        danger_soft="#FEE2E2",
        info="#2563EB",
        rx_color="#0D8E6E",
        tx_color="#2563EB",
        timestamp_color="#8E8EA0",
        hex_color="#7C3AED",
        err_color="#DC2626",
        warn_color="#D97706",
        ok_color="#10A37F",
        plot_grid="#EFEFEF",
        plot_axis="#6E6E80",
        plot_channels=("#10A37F", "#2563EB", "#F59E0B", "#EF4444", "#8B5CF6", "#06B6D4"),
        radius_card=12,
        radius_control=8,
        radius_pill=15,
    ),
    ("chatgpt", "dark"): ThemePalette(
        id="chatgpt",
        name="ChatGPT",
        mode="dark",
        badge_text="Obsidian Studio",
        bg_window="#212121",
        bg_sidebar="#171717",
        bg_card="#2A2A2A",
        bg_input="#2F2F2F",
        bg_hover="#383838",
        bg_terminal="#141414",
        bg_plot="#191919",
        border="#3A3A3A",
        border_strong="#4F4F4F",
        text_primary="#ECECEC",
        text_secondary="#B4B4B4",
        text_muted="#808080",
        text_on_accent="#FFFFFF",
        accent="#19C37D",
        accent_hover="#22D68B",
        accent_pressed="#14A368",
        accent_soft="#1B342B",
        accent_gradient="qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #19C37D, stop:1 #10A37F)",
        success="#19C37D",
        success_soft="#1B342B",
        warning="#F59E0B",
        warning_soft="#3B2E16",
        danger="#F87171",
        danger_soft="#3E2020",
        info="#60A5FA",
        rx_color="#34D399",
        tx_color="#60A5FA",
        timestamp_color="#7A7A7A",
        hex_color="#C084FC",
        err_color="#F87171",
        warn_color="#FBBF24",
        ok_color="#34D399",
        plot_grid="#292929",
        plot_axis="#9B9B9B",
        plot_channels=("#19C37D", "#60A5FA", "#FBBF24", "#F87171", "#C084FC", "#22D3EE"),
        radius_card=12,
        radius_control=8,
        radius_pill=15,
    ),
    # ==================== GEMINI ====================
    ("gemini", "light"): ThemePalette(
        id="gemini",
        name="Gemini",
        mode="light",
        badge_text="Aurora Light",
        bg_window="#F8FAFD",
        bg_sidebar="#EFF4FA",
        bg_card="#FFFFFF",
        bg_input="#F1F5FB",
        bg_hover="#E4ECF7",
        bg_terminal="#F4F7FC",
        bg_plot="#FFFFFF",
        border="#DCE4F0",
        border_strong="#C4D1E6",
        text_primary="#1F1F1F",
        text_secondary="#525B6B",
        text_muted="#838C9E",
        text_on_accent="#FFFFFF",
        accent="#1A73E8",
        accent_hover="#1665CC",
        accent_pressed="#1255AD",
        accent_soft="#E8F0FE",
        accent_gradient="qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4285F4, stop:0.55 #8E6CE8, stop:1 #D96570)",
        success="#1E8E3E",
        success_soft="#E6F4EA",
        warning="#E37400",
        warning_soft="#FEF7E0",
        danger="#D93025",
        danger_soft="#FCE8E6",
        info="#1A73E8",
        rx_color="#1E8E3E",
        tx_color="#1A73E8",
        timestamp_color="#838C9E",
        hex_color="#8430CE",
        err_color="#D93025",
        warn_color="#E37400",
        ok_color="#1E8E3E",
        plot_grid="#E9EEF6",
        plot_axis="#5F6368",
        plot_channels=("#4285F4", "#9B72CB", "#D96570", "#1E8E3E", "#F9AB00", "#00ACC1"),
        radius_card=14,
        radius_control=10,
        radius_pill=16,
    ),
    ("gemini", "dark"): ThemePalette(
        id="gemini",
        name="Gemini",
        mode="dark",
        badge_text="Deep Cosmos",
        bg_window="#131314",
        bg_sidebar="#18191C",
        bg_card="#1E1F22",
        bg_input="#26282C",
        bg_hover="#2F3238",
        bg_terminal="#0D0E10",
        bg_plot="#141518",
        border="#2E3138",
        border_strong="#444954",
        text_primary="#E3E3E3",
        text_secondary="#A2A9B5",
        text_muted="#717885",
        text_on_accent="#FFFFFF",
        accent="#7BAEF8",
        accent_hover="#99C2FA",
        accent_pressed="#5F97EC",
        accent_soft="#1F2C43",
        accent_gradient="qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4E86F5, stop:0.55 #9B72CB, stop:1 #D96570)",
        success="#5BB974",
        success_soft="#193224",
        warning="#FDD663",
        warning_soft="#382F18",
        danger="#F28B82",
        danger_soft="#3A2020",
        info="#8AB4F8",
        rx_color="#6DD58C",
        tx_color="#8AB4F8",
        timestamp_color="#6E7582",
        hex_color="#C58AF9",
        err_color="#F28B82",
        warn_color="#FDD663",
        ok_color="#6DD58C",
        plot_grid="#24272D",
        plot_axis="#9AA0A6",
        plot_channels=("#669DF6", "#B388FF", "#F07178", "#5BB974", "#FDD663", "#4DD0E1"),
        radius_card=14,
        radius_control=10,
        radius_pill=16,
    ),
}

THEME_IDS: List[str] = ["claude", "chatgpt", "gemini"]


def get_theme(theme_id: str, mode: str) -> ThemePalette:
    key = (theme_id.lower(), mode.lower())
    return THEMES.get(key, THEMES[("claude", "dark")])


def build_stylesheet(t: ThemePalette) -> str:
    """Build a crisp, modern Qt6 stylesheet from the selected ThemePalette."""
    return f"""
    * {{
        font-family: "Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif;
        font-size: 13px;
        color: {t.text_primary};
    }}

    QMainWindow, QWidget#RootWindow {{
        background-color: {t.bg_window};
    }}

    /* Header Bar */
    QFrame#TopHeader {{
        background-color: {t.bg_sidebar};
        border-bottom: 1px solid {t.border};
    }}

    QLabel#BrandTitle {{
        font-size: 15px;
        font-weight: 700;
        color: {t.text_primary};
        letter-spacing: 0.3px;
    }}

    QLabel#BrandSubtitle {{
        font-size: 11px;
        color: {t.text_muted};
    }}

    /* Theme Switcher Pill Container */
    QFrame#ThemeSwitcherGroup {{
        background-color: {t.bg_card};
        border: 1px solid {t.border};
        border-radius: {t.radius_pill}px;
        padding: 2px;
    }}

    QPushButton[themeBtn="true"] {{
        background: transparent;
        border: none;
        border-radius: {max(t.radius_pill - 3, 6)}px;
        padding: 4px 12px;
        font-size: 12px;
        font-weight: 600;
        color: {t.text_secondary};
    }}

    QPushButton[themeBtn="true"]:hover {{
        background-color: {t.bg_hover};
        color: {t.text_primary};
    }}

    QPushButton[themeBtn="true"][active="true"] {{
        background: {t.accent_gradient};
        color: {t.text_on_accent};
        border-radius: {max(t.radius_pill - 3, 8)}px;
    }}

    /* Mode / Icon Buttons */
    QPushButton#IconToolBtn, QToolButton#IconToolBtn {{
        background-color: {t.bg_card};
        border: 1px solid {t.border};
        border-radius: {t.radius_control}px;
        padding: 5px 10px;
        font-size: 12px;
        font-weight: 500;
        color: {t.text_primary};
    }}

    QPushButton#IconToolBtn:hover, QToolButton#IconToolBtn:hover {{
        background-color: {t.bg_hover};
        border-color: {t.border_strong};
    }}

    QPushButton#IconToolBtn:checked, QToolButton#IconToolBtn:checked {{
        background-color: {t.accent_soft};
        border-color: {t.accent};
        color: {t.accent};
    }}

    /* Cards & Panels */
    QFrame#Card, QFrame#SidePanel, QFrame#ComposerCard {{
        background-color: {t.bg_card};
        border: 1px solid {t.border};
        border-radius: {t.radius_card}px;
    }}

    QFrame#SidePanel {{
        background-color: {t.bg_sidebar};
    }}

    QFrame#ComposerCard {{
        background-color: {t.bg_card};
        border: 1px solid {t.border_strong};
        border-radius: {t.radius_card + 2}px;
    }}

    QFrame#SubToolbar {{
        background-color: {t.bg_card};
        border: 1px solid {t.border};
        border-radius: {t.radius_control + 2}px;
    }}

    QLabel#SectionTitle {{
        font-size: 12px;
        font-weight: 700;
        color: {t.text_secondary};
        letter-spacing: 0.4px;
    }}

    QLabel#MutedLabel {{
        font-size: 12px;
        color: {t.text_secondary};
    }}

    QLabel#TinyMuted {{
        font-size: 11px;
        color: {t.text_muted};
    }}

    /* Tabs */
    QTabWidget#SessionTabs {{
        background-color: {t.bg_sidebar};
    }}

    QTabWidget#SessionTabs::pane {{
        border: none;
        border-top: 1px solid {t.border};
        background: {t.bg_window};
    }}

    QTabWidget#SessionTabs > QTabBar {{
        background-color: {t.bg_sidebar};
    }}

    QTabWidget#SessionTabs > QTabBar::tab {{
        background: transparent;
        color: {t.text_secondary};
        border: 1px solid transparent;
        border-bottom: none;
        border-top-left-radius: {t.radius_control + 2}px;
        border-top-right-radius: {t.radius_control + 2}px;
        padding: 7px 14px;
        margin-right: 4px;
        margin-top: 4px;
        margin-left: 6px;
        font-weight: 500;
        min-width: 110px;
    }}

    QTabWidget#SessionTabs > QTabBar::tab:hover {{
        background: {t.bg_hover};
        color: {t.text_primary};
    }}

    QTabWidget#SessionTabs > QTabBar::tab:selected {{
        background: {t.bg_window};
        color: {t.text_primary};
        border: 1px solid {t.border};
        border-bottom: 2px solid {t.accent};
        font-weight: 600;
    }}

    QTabBar::close-button {{
        subcontrol-position: right;
        margin-left: 6px;
    }}

    /* Inputs & Combos */
    QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
        background-color: {t.bg_input};
        border: 1px solid {t.border};
        border-radius: {t.radius_control}px;
        padding: 5px 9px;
        color: {t.text_primary};
        selection-background-color: {t.accent};
        selection-color: {t.text_on_accent};
    }}

    QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
        border: 1px solid {t.accent};
    }}

    QComboBox::drop-down {{
        border: none;
        width: 22px;
    }}

    QSpinBox::up-button, QSpinBox::down-button {{
        background: transparent;
        border: none;
        width: 16px;
    }}

    QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
        background-color: {t.bg_hover};
        border-radius: 3px;
    }}

    QComboBox QAbstractItemView {{
        background-color: {t.bg_card};
        border: 1px solid {t.border_strong};
        border-radius: {t.radius_control}px;
        selection-background-color: {t.accent_soft};
        selection-color: {t.text_primary};
        outline: none;
        padding: 4px;
    }}

    /* Primary Button */
    QPushButton#PrimaryBtn {{
        background: {t.accent_gradient};
        color: {t.text_on_accent};
        border: none;
        border-radius: {t.radius_control}px;
        padding: 7px 16px;
        font-weight: 600;
    }}

    QPushButton#PrimaryBtn:hover {{
        background-color: {t.accent_hover};
    }}

    QPushButton#PrimaryBtn:pressed {{
        background-color: {t.accent_pressed};
    }}

    QPushButton#PrimaryBtn:disabled {{
        background: {t.bg_hover};
        color: {t.text_muted};
    }}

    /* Danger / Disconnect Button */
    QPushButton#DangerBtn {{
        background-color: {t.danger};
        color: #FFFFFF;
        border: none;
        border-radius: {t.radius_control}px;
        padding: 7px 16px;
        font-weight: 600;
    }}

    QPushButton#DangerBtn:hover {{
        background-color: {t.danger};
        opacity: 0.9;
    }}

    /* Secondary / Ghost Buttons */
    QPushButton#SecondaryBtn {{
        background-color: {t.bg_card};
        color: {t.text_primary};
        border: 1px solid {t.border};
        border-radius: {t.radius_control}px;
        padding: 5px 12px;
        font-weight: 500;
    }}

    QPushButton#SecondaryBtn:hover {{
        background-color: {t.bg_hover};
        border-color: {t.border_strong};
    }}

    QPushButton#SecondaryBtn:checked {{
        background-color: {t.accent_soft};
        border-color: {t.accent};
        color: {t.accent};
        font-weight: 600;
    }}

    QPushButton#PillToggle {{
        background-color: transparent;
        color: {t.text_secondary};
        border: 1px solid {t.border};
        border-radius: {t.radius_pill}px;
        padding: 3px 9px;
        font-size: 12px;
        font-weight: 500;
    }}

    QPushButton#PillToggle:hover {{
        background-color: {t.bg_hover};
        color: {t.text_primary};
    }}

    QPushButton#PillToggle:checked {{
        background-color: {t.accent_soft};
        border-color: {t.accent};
        color: {t.accent};
        font-weight: 600;
    }}

    QPushButton#MiniBtn {{
        background-color: {t.bg_input};
        color: {t.text_primary};
        border: 1px solid {t.border};
        border-radius: 6px;
        padding: 3px 8px;
        font-size: 11px;
        font-weight: 500;
    }}

    QPushButton#MiniBtn:hover {{
        background-color: {t.accent_soft};
        border-color: {t.accent};
        color: {t.accent};
    }}

    /* Segmented View Tabs */
    QFrame#SegmentedControl {{
        background-color: {t.bg_input};
        border: 1px solid {t.border};
        border-radius: {t.radius_control + 2}px;
        padding: 2px;
    }}

    QPushButton[segBtn="true"] {{
        background: transparent;
        border: none;
        border-radius: {t.radius_control}px;
        padding: 4px 10px;
        font-size: 12px;
        font-weight: 500;
        color: {t.text_secondary};
    }}

    QPushButton[segBtn="true"]:hover {{
        color: {t.text_primary};
    }}

    QPushButton[segBtn="true"][active="true"] {{
        background-color: {t.bg_card};
        color: {t.text_primary};
        border: 1px solid {t.border};
        font-weight: 600;
    }}

    /* Terminal View */
    QPlainTextEdit#TerminalView {{
        background-color: {t.bg_terminal};
        border: 1px solid {t.border};
        border-radius: {t.radius_card}px;
        padding: 8px 10px;
        font-family: "Cascadia Code", "JetBrains Mono", "Consolas", "Courier New", monospace;
        font-size: 12.5px;
        color: {t.text_primary};
    }}

    QPlainTextEdit#SendInput {{
        background-color: transparent;
        border: none;
        padding: 4px 6px;
        font-family: "Cascadia Code", "JetBrains Mono", "Consolas", "Courier New", monospace;
        font-size: 13px;
        color: {t.text_primary};
    }}

    /* Checkbox */
    QCheckBox {{
        spacing: 6px;
        color: {t.text_primary};
        font-size: 12px;
    }}

    QCheckBox::indicator {{
        width: 15px;
        height: 15px;
        border-radius: 4px;
        border: 1px solid {t.border_strong};
        background-color: {t.bg_input};
    }}

    QCheckBox::indicator:checked {{
        background-color: {t.accent};
        border-color: {t.accent};
    }}

    /* Table / List for Presets */
    QListWidget, QTableWidget {{
        background-color: {t.bg_card};
        border: 1px solid {t.border};
        border-radius: {t.radius_control}px;
        outline: none;
    }}

    /* Scrollbars */
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 2px;
    }}

    QScrollBar::handle:vertical {{
        background: {t.border_strong};
        border-radius: 4px;
        min-height: 28px;
    }}

    QScrollBar::handle:vertical:hover {{
        background: {t.text_muted};
    }}

    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}

    QScrollBar:horizontal {{
        background: transparent;
        height: 8px;
        margin: 2px;
    }}

    QScrollBar::handle:horizontal {{
        background: {t.border_strong};
        border-radius: 4px;
        min-width: 28px;
    }}

    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
        width: 0px;
    }}

    /* Splitter */
    QSplitter::handle {{
        background-color: transparent;
    }}

    QSplitter::handle:horizontal {{
        width: 6px;
    }}

    QSplitter::handle:vertical {{
        height: 6px;
    }}

    QSplitter::handle:hover {{
        background-color: {t.accent_soft};
        border-radius: 3px;
    }}

    /* Status Footer */
    QFrame#StatusFooter {{
        background-color: {t.bg_sidebar};
        border-top: 1px solid {t.border};
    }}

    QLabel#StatusPillConnected {{
        background-color: {t.success_soft};
        color: {t.success};
        border-radius: 10px;
        padding: 2px 10px;
        font-size: 11px;
        font-weight: 700;
    }}

    QLabel#StatusPillDisconnected {{
        background-color: {t.bg_hover};
        color: {t.text_muted};
        border-radius: 10px;
        padding: 2px 10px;
        font-size: 11px;
        font-weight: 600;
    }}

    QLabel#StatusPillReconnecting {{
        background-color: {t.warning_soft};
        color: {t.warning};
        border-radius: 10px;
        padding: 2px 10px;
        font-size: 11px;
        font-weight: 700;
    }}

    QProgressBar {{
        background-color: {t.bg_input};
        border: 1px solid {t.border};
        border-radius: 5px;
        height: 8px;
        text-align: center;
        font-size: 10px;
    }}

    QProgressBar::chunk {{
        background: {t.accent_gradient};
        border-radius: 4px;
    }}

    QToolTip {{
        background-color: {t.bg_card};
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        border-radius: 6px;
        padding: 4px 8px;
    }}
    """
