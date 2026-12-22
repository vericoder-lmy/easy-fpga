"""High-performance, theme-aware serial terminal widget with ASCII/HEX/Mixed views and regex filtering."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime
import html
import re
import time
from typing import Deque, List, Optional

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..protocol import format_ascii_safe, format_hex_bytes, format_mixed_dump
from ..themes import ThemePalette
from .icons import get_icon


@dataclass
class TerminalEntry:
    timestamp: str
    direction: str  # "RX", "TX", "SYS", "ERR"
    data: bytes
    text_override: Optional[str] = None


class TerminalWidget(QWidget):
    """Batched, filterable serial log viewer supporting ASCII, HEX, and Mixed formats."""

    MAX_ENTRIES = 4000
    LINE_GAP_S = 0.1  # an unfinished line is shown when nothing follows for this long

    def __init__(self, theme: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._entries: Deque[TerminalEntry] = deque(maxlen=self.MAX_ENTRIES)
        self._pending: List[TerminalEntry] = []
        self._display_mode = "ascii"  # ascii | hex | mixed
        self._show_timestamp = True
        self._show_tx = True
        self._auto_scroll = True
        self._word_wrap = True
        self._paused = False
        self._rx_time = 0.0
        self._filter_text = ""
        self._filter_regex: Optional[re.Pattern[str]] = None

        self._build_ui()
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(35)
        self._flush_timer.timeout.connect(self._flush_pending)
        self._flush_timer.start()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # Toolbar
        bar = QFrame()
        bar.setObjectName("SubToolbar")
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(8, 6, 8, 6)
        bar_layout.setSpacing(6)

        # Mode segmented control
        seg = QFrame()
        seg.setObjectName("SegmentedControl")
        seg_layout = QHBoxLayout(seg)
        seg_layout.setContentsMargins(2, 2, 2, 2)
        seg_layout.setSpacing(2)

        self._mode_btns = {}
        for mode_id, label in [("ascii", "ASCII"), ("hex", "HEX"), ("mixed", "混合")]:
            btn = QPushButton(label)
            btn.setProperty("segBtn", True)
            btn.setProperty("active", mode_id == self._display_mode)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, m=mode_id: self.set_display_mode(m))
            seg_layout.addWidget(btn)
            self._mode_btns[mode_id] = btn
        bar_layout.addWidget(seg)

        # Toggles
        self.btn_ts = self._make_pill("时间戳", True, self._on_toggle_ts)
        self.btn_tx = self._make_pill("回显TX", True, self._on_toggle_tx)
        self.btn_wrap = self._make_pill("换行", True, self._on_toggle_wrap)
        self.btn_scroll = self._make_pill("滚屏", True, self._on_toggle_scroll)
        self.btn_pause = self._make_pill("暂停", False, self._on_toggle_pause)

        for b in (self.btn_ts, self.btn_tx, self.btn_wrap, self.btn_scroll, self.btn_pause):
            bar_layout.addWidget(b)

        bar_layout.addStretch(1)

        # Filter search box
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("过滤 / 正则...")
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.setMinimumWidth(100)
        self.filter_input.setMaximumWidth(150)
        self.filter_input.textChanged.connect(self._on_filter_changed)
        bar_layout.addWidget(self.filter_input)

        # Export & Clear
        self.btn_save = QPushButton("导出")
        self.btn_save.setObjectName("IconToolBtn")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.clicked.connect(self.export_log)
        bar_layout.addWidget(self.btn_save)

        self.btn_clear = QPushButton("清空")
        self.btn_clear.setObjectName("IconToolBtn")
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.clicked.connect(self.clear)
        bar_layout.addWidget(self.btn_clear)

        root.addWidget(bar)

        # Main terminal editor
        self.view = QPlainTextEdit()
        self.view.setObjectName("TerminalView")
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(self.MAX_ENTRIES)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        root.addWidget(self.view, 1)

        self.apply_theme(self._theme)

    def _make_pill(self, text: str, checked: bool, slot) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("PillToggle")
        btn.setCheckable(True)
        btn.setChecked(checked)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.toggled.connect(slot)
        return btn

    def apply_theme(self, theme: ThemePalette) -> None:
        self._theme = theme
        self.btn_save.setIcon(get_icon("save", theme.text_secondary, 14))
        self.btn_clear.setIcon(get_icon("trash", theme.text_secondary, 14))
        self._rerender_all()

    def set_display_mode(self, mode: str) -> None:
        if mode == self._display_mode:
            return
        self._display_mode = mode
        for m, btn in self._mode_btns.items():
            btn.setProperty("active", m == mode)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._rerender_all()

    def _on_toggle_ts(self, checked: bool) -> None:
        self._show_timestamp = checked
        self._rerender_all()

    def _on_toggle_tx(self, checked: bool) -> None:
        self._show_tx = checked
        self._rerender_all()

    def _on_toggle_wrap(self, checked: bool) -> None:
        self._word_wrap = checked
        self.view.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth
            if checked
            else QPlainTextEdit.LineWrapMode.NoWrap
        )

    def _on_toggle_scroll(self, checked: bool) -> None:
        self._auto_scroll = checked

    def _on_toggle_pause(self, checked: bool) -> None:
        self._paused = checked
        self.btn_pause.setText("已暂停" if checked else "暂停")
        if not checked:
            self._flush_pending()

    def _on_filter_changed(self, text: str) -> None:
        self._filter_text = text.strip()
        if not self._filter_text:
            self._filter_regex = None
        else:
            try:
                self._filter_regex = re.compile(self._filter_text, re.IGNORECASE)
            except re.error:
                self._filter_regex = re.compile(re.escape(self._filter_text), re.IGNORECASE)
        self._rerender_all()

    @staticmethod
    def _is_open_line(entry: TerminalEntry) -> bool:
        return entry.direction == "RX" and entry.text_override is None and not entry.data.endswith(b"\n")

    def append_rx(self, data: bytes) -> None:
        """USB serial chips deliver data in packets (often 32 bytes). In ASCII mode the packets of one line are joined,
        so that every line of text becomes one entry."""
        self._rx_time = time.monotonic()
        if self._display_mode != "ascii":
            self._enqueue(TerminalEntry(self._now_ts(), "RX", data))
            return
        for part in re.findall(rb"[^\n]*\n|[^\n]+", data):
            if self._pending and self._is_open_line(self._pending[-1]):
                self._pending[-1].data += part
            else:
                self._enqueue(TerminalEntry(self._now_ts(), "RX", part))

    def append_tx(self, data: bytes) -> None:
        self._enqueue(TerminalEntry(self._now_ts(), "TX", data))

    def append_system(self, message: str, is_error: bool = False) -> None:
        self._enqueue(
            TerminalEntry(self._now_ts(), "ERR" if is_error else "SYS", b"", text_override=message)
        )

    def _enqueue(self, entry: TerminalEntry) -> None:
        self._entries.append(entry)
        self._pending.append(entry)

    @staticmethod
    def _now_ts() -> str:
        return datetime.now().strftime("%H:%M:%S.%f")[:-3]

    def _flush_pending(self) -> None:
        if self._paused or not self._pending:
            return
        batch = self._pending
        self._pending = []
        if (self._display_mode == "ascii" and self._is_open_line(batch[-1])
                and time.monotonic() - self._rx_time < self.LINE_GAP_S):
            self._pending.append(batch.pop())  # the rest of this line is probably on its way

        html_chunks: List[str] = []
        for entry in batch:
            rendered = self._format_entry_html(entry)
            if rendered:
                html_chunks.append(rendered)

        if not html_chunks:
            return

        cursor = self.view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        for chunk in html_chunks:
            self.view.appendHtml(chunk)

        if self._auto_scroll:
            sb = self.view.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _format_entry_text(self, entry: TerminalEntry) -> str:
        if entry.text_override is not None:
            return entry.text_override
        if self._display_mode == "hex":
            return format_hex_bytes(entry.data)
        if self._display_mode == "mixed":
            return format_mixed_dump(entry.data)
        return format_ascii_safe(entry.data).rstrip("\r\n")

    def _format_entry_html(self, entry: TerminalEntry) -> Optional[str]:
        if entry.direction == "TX" and not self._show_tx:
            return None

        body = self._format_entry_text(entry)
        if not body and entry.direction in ("RX", "TX"):
            return None

        if self._filter_regex is not None and not self._filter_regex.search(body):
            return None

        t = self._theme
        parts: List[str] = []
        if self._show_timestamp:
            parts.append(f'<span style="color:{t.timestamp_color};">[{entry.timestamp}]</span> ')

        if entry.direction == "RX":
            parts.append(f'<span style="color:{t.rx_color}; font-weight:700;">RX</span> ')
        elif entry.direction == "TX":
            parts.append(f'<span style="color:{t.tx_color}; font-weight:700;">TX</span> ')
        elif entry.direction == "ERR":
            parts.append(f'<span style="color:{t.err_color}; font-weight:700;">ERR</span> ')
        else:
            parts.append(f'<span style="color:{t.info}; font-weight:700;">SYS</span> ')

        # Determine body tint
        body_color = t.text_primary
        if entry.direction == "ERR":
            body_color = t.err_color
        elif entry.direction == "SYS":
            body_color = t.text_secondary
        elif self._display_mode == "hex":
            body_color = t.hex_color
        else:
            upper = body.upper()
            if "[ERROR]" in upper or "ERROR:" in upper or "FAIL" in upper:
                body_color = t.err_color
            elif "[WARN]" in upper or "WARNING" in upper:
                body_color = t.warn_color
            elif "[OK]" in upper or upper == "OK":
                body_color = t.ok_color

        escaped = html.escape(body).replace("\n", "<br/>").replace(" ", "&nbsp;")
        if self._filter_regex is not None:
            # Highlight filter match softly
            escaped = self._filter_regex.sub(
                lambda m: f'<span style="background-color:{t.accent_soft}; color:{t.accent}; font-weight:700;">{m.group(0)}</span>',
                escaped,
            )

        parts.append(f'<span style="color:{body_color};">{escaped}</span>')
        return "".join(parts)

    def _rerender_all(self) -> None:
        self.view.clear()
        self._pending.clear()
        for entry in self._entries:
            rendered = self._format_entry_html(entry)
            if rendered:
                self.view.appendHtml(rendered)
        if self._auto_scroll:
            sb = self.view.verticalScrollBar()
            sb.setValue(sb.maximum())

    def clear(self) -> None:
        self._entries.clear()
        self._pending.clear()
        self.view.clear()

    def export_log(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出串口日志",
            f"xcom_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log",
            "Log Files (*.log *.txt);;All Files (*)",
        )
        if not path:
            return
        lines: List[str] = []
        for e in self._entries:
            body = self._format_entry_text(e)
            lines.append(f"[{e.timestamp}] [{e.direction}] {body}")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
