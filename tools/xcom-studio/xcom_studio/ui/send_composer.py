"""Modern AI-chat-style serial send composer with HEX, Checksum/CRC, Timed Send, History, and File Send."""

from typing import List, Optional

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..protocol import CHECKSUM_METHODS, append_checksum, parse_hex_string, parse_line_ending
from ..themes import ThemePalette
from .icons import get_icon


class SendComposer(QFrame):
    """Elevated modern send composer card supporting ASCII/HEX, CRC append, timer send, and file send."""

    send_requested = Signal(bytes)
    error_occurred = Signal(str)

    def __init__(self, theme: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("ComposerCard")
        self._theme = theme
        self._history: List[str] = []
        self._history_idx = -1

        self._periodic_timer = QTimer(self)
        self._periodic_timer.timeout.connect(self.trigger_send)

        self._file_chunks: List[bytes] = []
        self._file_total = 0
        self._file_sent = 0
        self._file_timer = QTimer(self)
        self._file_timer.setInterval(20)
        self._file_timer.timeout.connect(self._send_next_file_chunk)

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # Input box
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("SendInput")
        self.editor.setPlaceholderText("输入发送内容（支持 ASCII / HEX）...  Ctrl+Enter 立即发送  |  Alt+↑/↓ 切换历史")
        self.editor.setFixedHeight(64)
        self.editor.installEventFilter(self)
        root.addWidget(self.editor)

        # File progress bar (hidden until sending file)
        self.file_progress_row = QWidget()
        fp_layout = QHBoxLayout(self.file_progress_row)
        fp_layout.setContentsMargins(0, 0, 0, 0)
        fp_layout.setSpacing(8)
        self.file_label = QLabel("发送文件中...")
        self.file_label.setObjectName("TinyMuted")
        self.file_progress = QProgressBar()
        self.file_progress.setRange(0, 100)
        self.btn_cancel_file = QPushButton("停止")
        self.btn_cancel_file.setObjectName("MiniBtn")
        self.btn_cancel_file.clicked.connect(self.cancel_file_send)
        fp_layout.addWidget(self.file_label)
        fp_layout.addWidget(self.file_progress, 1)
        fp_layout.addWidget(self.btn_cancel_file)
        self.file_progress_row.hide()
        root.addWidget(self.file_progress_row)

        # Bottom controls row
        controls = QHBoxLayout()
        controls.setSpacing(8)

        self.btn_hex = QPushButton("HEX 发送")
        self.btn_hex.setObjectName("PillToggle")
        self.btn_hex.setCheckable(True)
        self.btn_hex.setCursor(Qt.CursorShape.PointingHandCursor)
        controls.addWidget(self.btn_hex)

        self.combo_ending = QComboBox()
        self.combo_ending.addItems(["CRLF (\\r\\n)", "LF (\\n)", "CR (\\r)", "无 (None)"])
        self.combo_ending.setToolTip("发送末尾附加换行符（ASCII 模式）")
        self.combo_ending.setFixedWidth(108)
        controls.addWidget(self.combo_ending)

        self.combo_crc = QComboBox()
        self.combo_crc.addItems(["无校验"] + [k for k in CHECKSUM_METHODS if k != "None"])
        self.combo_crc.setToolTip("发送前自动附加帧校验码")
        self.combo_crc.setFixedWidth(116)
        controls.addWidget(self.combo_crc)

        self.chk_timer = QCheckBox("定时")
        self.chk_timer.toggled.connect(self._on_timer_toggled)
        controls.addWidget(self.chk_timer)

        self.spin_interval = QSpinBox()
        self.spin_interval.setRange(20, 600000)
        self.spin_interval.setValue(1000)
        self.spin_interval.setSuffix(" ms")
        self.spin_interval.setFixedWidth(88)
        self.spin_interval.valueChanged.connect(self._on_interval_changed)
        controls.addWidget(self.spin_interval)

        self.btn_file = QPushButton("发文件")
        self.btn_file.setObjectName("SecondaryBtn")
        self.btn_file.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_file.clicked.connect(self.start_file_send)
        controls.addWidget(self.btn_file)

        controls.addStretch(1)

        self.btn_clear = QPushButton("清空")
        self.btn_clear.setObjectName("SecondaryBtn")
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.clicked.connect(self.editor.clear)
        controls.addWidget(self.btn_clear)

        self.btn_send = QPushButton("发送")
        self.btn_send.setObjectName("PrimaryBtn")
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send.setMinimumWidth(92)
        self.btn_send.clicked.connect(self.trigger_send)
        controls.addWidget(self.btn_send)

        root.addLayout(controls)
        self.apply_theme(self._theme)

    def apply_theme(self, theme: ThemePalette) -> None:
        self._theme = theme
        self.btn_send.setIcon(get_icon("send", theme.text_on_accent, 14))
        self.btn_file.setIcon(get_icon("file", theme.text_secondary, 14))

    def eventFilter(self, obj, event) -> bool:
        if obj is self.editor and event.type() == QEvent.Type.KeyPress:
            key_ev: QKeyEvent = event
            if (
                key_ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and key_ev.modifiers() & Qt.KeyboardModifier.ControlModifier
            ):
                self.trigger_send()
                return True
            if key_ev.modifiers() & Qt.KeyboardModifier.AltModifier:
                if key_ev.key() == Qt.Key.Key_Up:
                    self._navigate_history(-1)
                    return True
                if key_ev.key() == Qt.Key.Key_Down:
                    self._navigate_history(1)
                    return True
        return super().eventFilter(obj, event)

    def _navigate_history(self, delta: int) -> None:
        if not self._history:
            return
        if self._history_idx == -1:
            self._history_idx = len(self._history) - 1
        else:
            self._history_idx = max(0, min(len(self._history) - 1, self._history_idx + delta))
        self.editor.setPlainText(self._history[self._history_idx])

    def build_payload(self) -> Optional[bytes]:
        raw_text = self.editor.toPlainText()
        if not raw_text:
            return None
        try:
            if self.btn_hex.isChecked():
                data = parse_hex_string(raw_text)
            else:
                data = raw_text.encode("utf-8") + parse_line_ending(self.combo_ending.currentText())
        except ValueError as exc:
            self.error_occurred.emit(str(exc))
            return None

        crc_choice = self.combo_crc.currentText()
        if crc_choice != "无校验":
            data = append_checksum(data, crc_choice)
        return data

    def trigger_send(self) -> None:
        text = self.editor.toPlainText()
        payload = self.build_payload()
        if payload is None:
            return
        if text and (not self._history or self._history[-1] != text):
            self._history.append(text)
            if len(self._history) > 50:
                self._history.pop(0)
        self._history_idx = -1
        self.send_requested.emit(payload)

    def _on_timer_toggled(self, checked: bool) -> None:
        if checked:
            self._periodic_timer.start(self.spin_interval.value())
        else:
            self._periodic_timer.stop()

    def _on_interval_changed(self, value: int) -> None:
        if self._periodic_timer.isActive():
            self._periodic_timer.setInterval(value)

    def stop_timers(self) -> None:
        self.chk_timer.setChecked(False)
        self._periodic_timer.stop()
        self.cancel_file_send()

    def start_file_send(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择要发送的文件", "", "All Files (*);;Binary (*.bin *.hex);;Text (*.txt)"
        )
        if not path:
            return
        try:
            with open(path, "rb") as f:
                content = f.read()
        except Exception as exc:
            self.error_occurred.emit(f"读取文件失败: {exc}")
            return
        if not content:
            self.error_occurred.emit("所选文件为空")
            return

        chunk_size = 256
        self._file_chunks = [content[i : i + chunk_size] for i in range(0, len(content), chunk_size)]
        self._file_total = len(content)
        self._file_sent = 0
        self.file_label.setText(f"发送中: {path.split('/')[-1].split(chr(92))[-1]} ({self._file_total} B)")
        self.file_progress.setValue(0)
        self.file_progress_row.show()
        self._file_timer.start()

    def _send_next_file_chunk(self) -> None:
        if not self._file_chunks:
            self._file_timer.stop()
            self.file_progress.setValue(100)
            self.file_label.setText("文件发送完成")
            QTimer.singleShot(1500, self.file_progress_row.hide)
            return
        chunk = self._file_chunks.pop(0)
        self._file_sent += len(chunk)
        self.send_requested.emit(chunk)
        pct = int((self._file_sent / max(self._file_total, 1)) * 100)
        self.file_progress.setValue(pct)

    def cancel_file_send(self) -> None:
        self._file_timer.stop()
        self._file_chunks.clear()
        self.file_progress_row.hide()
