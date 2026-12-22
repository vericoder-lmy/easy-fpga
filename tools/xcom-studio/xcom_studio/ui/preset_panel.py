"""Upgraded ALIENTEK XCOM Multi-String Preset Command Drawer with batch sequential/loop send."""

import json
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..config_store import ConfigStore
from ..protocol import parse_hex_string
from ..themes import ThemePalette
from .icons import get_icon


class _PresetEditDialog(QDialog):
    """Modal dialog for creating or editing a preset command."""

    def __init__(self, item: Optional[Dict[str, Any]] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑预设指令" if item else "新增预设指令")
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(10)

        self.name_edit = QLineEdit(item.get("name", "") if item else "")
        self.name_edit.setPlaceholderText("例如：查询版本 / 读取温度")
        self.payload_edit = QLineEdit(item.get("payload", "") if item else "")
        self.payload_edit.setPlaceholderText("例如：AT+VER? 或 01 03 00 00 00 02 C4 0B")
        self.chk_hex = QCheckBox("HEX 格式发送")
        self.chk_hex.setChecked(bool(item.get("is_hex", False)) if item else False)
        self.chk_nl = QCheckBox("末尾附加 CRLF (\\r\\n)")
        self.chk_nl.setChecked(bool(item.get("newline", True)) if item else True)

        form.addRow("名称:", self.name_edit)
        form.addRow("内容:", self.payload_edit)
        form.addRow("", self.chk_hex)
        form.addRow("", self.chk_nl)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_item(self) -> Dict[str, Any]:
        payload = self.payload_edit.text().strip()
        name = self.name_edit.text().strip() or payload[:16] or "未命名指令"
        return {
            "enabled": True,
            "name": name,
            "payload": payload,
            "is_hex": self.chk_hex.isChecked(),
            "newline": self.chk_nl.isChecked(),
        }


class PresetPanel(QFrame):
    """Right-hand collapsible drawer for XCOM-style multi-command quick send & batch queue."""

    send_requested = Signal(bytes)
    error_occurred = Signal(str)

    def __init__(
        self,
        config_store: ConfigStore,
        theme: ThemePalette,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("SidePanel")
        self._store = config_store
        self._theme = theme
        self._items: List[Dict[str, Any]] = self._store.presets
        self._batch_queue: List[Dict[str, Any]] = []
        self._batch_loop = False

        self._batch_timer = QTimer(self)
        self._batch_timer.timeout.connect(self._on_batch_step)

        self._build_ui()
        self._rebuild_rows()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # Header
        hdr = QHBoxLayout()
        title = QLabel("多条快捷指令")
        title.setObjectName("SectionTitle")
        hdr.addWidget(title)
        hdr.addStretch(1)

        self.btn_add = QPushButton("新增")
        self.btn_add.setObjectName("MiniBtn")
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add.clicked.connect(self._add_preset)
        hdr.addWidget(self.btn_add)

        self.btn_import = QPushButton("导入")
        self.btn_import.setObjectName("MiniBtn")
        self.btn_import.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_import.clicked.connect(self._import_json)
        hdr.addWidget(self.btn_import)

        self.btn_export = QPushButton("导出")
        self.btn_export.setObjectName("MiniBtn")
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.clicked.connect(self._export_json)
        hdr.addWidget(self.btn_export)

        root.addLayout(hdr)

        # Scrollable cards
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("background: transparent;")

        self._list_host = QWidget()
        self._list_host.setStyleSheet("background: transparent;")
        self._list_layout = QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(0, 0, 4, 0)
        self._list_layout.setSpacing(6)
        self._list_layout.addStretch(1)
        self._scroll.setWidget(self._list_host)
        root.addWidget(self._scroll, 1)

        # Batch Send Footer
        batch_card = QFrame()
        batch_card.setObjectName("Card")
        bl = QVBoxLayout(batch_card)
        bl.setContentsMargins(10, 10, 10, 10)
        bl.setSpacing(8)

        row1 = QHBoxLayout()
        lbl = QLabel("轮询间隔:")
        lbl.setObjectName("MutedLabel")
        self.spin_delay = QSpinBox()
        self.spin_delay.setRange(50, 60000)
        self.spin_delay.setValue(500)
        self.spin_delay.setSuffix(" ms")
        self.chk_loop = QCheckBox("循环")
        row1.addWidget(lbl)
        row1.addWidget(self.spin_delay, 1)
        row1.addWidget(self.chk_loop)
        bl.addLayout(row1)

        self.btn_batch = QPushButton("按勾选顺序发送")
        self.btn_batch.setObjectName("SecondaryBtn")
        self.btn_batch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_batch.clicked.connect(self._toggle_batch_send)
        bl.addWidget(self.btn_batch)

        root.addWidget(batch_card)
        self.apply_theme(self._theme)

    def apply_theme(self, theme: ThemePalette) -> None:
        self._theme = theme
        self.btn_add.setIcon(get_icon("plus", theme.text_secondary, 12))
        self._rebuild_rows()

    def _rebuild_rows(self) -> None:
        while self._list_layout.count() > 1:
            child = self._list_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        t = self._theme
        for idx, item in enumerate(self._items):
            card = QFrame()
            card.setObjectName("Card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(9, 8, 9, 8)
            cl.setSpacing(4)

            top = QHBoxLayout()
            top.setSpacing(6)

            chk = QCheckBox()
            chk.setChecked(bool(item.get("enabled", True)))
            chk.toggled.connect(lambda c, i=idx: self._set_enabled(i, c))
            top.addWidget(chk)

            name_lbl = QLabel(item.get("name", "指令"))
            name_lbl.setStyleSheet(f"font-weight: 600; font-size: 12px; color: {t.text_primary};")
            top.addWidget(name_lbl, 1)

            tag = QLabel("HEX" if item.get("is_hex") else "ASC")
            tag_bg = t.accent_soft if item.get("is_hex") else t.bg_input
            tag_fg = t.accent if item.get("is_hex") else t.text_muted
            tag.setStyleSheet(
                f"background: {tag_bg}; color: {tag_fg}; border-radius: 5px; "
                f"padding: 1px 5px; font-size: 10px; font-weight: 700;"
            )
            top.addWidget(tag)

            btn_edit = QPushButton("改")
            btn_edit.setObjectName("MiniBtn")
            btn_edit.setFixedWidth(28)
            btn_edit.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_edit.clicked.connect(lambda _=False, i=idx: self._edit_preset(i))
            top.addWidget(btn_edit)

            btn_del = QPushButton("×")
            btn_del.setObjectName("MiniBtn")
            btn_del.setFixedWidth(24)
            btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_del.clicked.connect(lambda _=False, i=idx: self._delete_preset(i))
            top.addWidget(btn_del)

            cl.addLayout(top)

            bottom = QHBoxLayout()
            bottom.setSpacing(6)
            raw_payload = str(item.get("payload", ""))
            short_payload = raw_payload if len(raw_payload) <= 22 else raw_payload[:21] + "…"
            payload_lbl = QLabel(short_payload)
            payload_lbl.setToolTip(raw_payload)
            payload_lbl.setStyleSheet(
                f"font-family: 'Cascadia Code', Consolas, monospace; font-size: 11px; color: {t.text_secondary};"
            )
            payload_lbl.setWordWrap(False)
            payload_lbl.setMinimumWidth(0)
            bottom.addWidget(payload_lbl, 1)

            btn_send = QPushButton("发送")
            btn_send.setObjectName("MiniBtn")
            btn_send.setFixedWidth(44)
            btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_send.clicked.connect(lambda _=False, i=idx: self._send_item(self._items[i]))
            bottom.addWidget(btn_send)
            cl.addLayout(bottom)

            self._list_layout.insertWidget(self._list_layout.count() - 1, card)

    def _set_enabled(self, idx: int, enabled: bool) -> None:
        if 0 <= idx < len(self._items):
            self._items[idx]["enabled"] = enabled
            self._store.presets = self._items

    def _add_preset(self) -> None:
        dlg = _PresetEditDialog(parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._items.append(dlg.get_item())
            self._store.presets = self._items
            self._rebuild_rows()

    def _edit_preset(self, idx: int) -> None:
        if not (0 <= idx < len(self._items)):
            return
        dlg = _PresetEditDialog(self._items[idx], parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            updated = dlg.get_item()
            updated["enabled"] = self._items[idx].get("enabled", True)
            self._items[idx] = updated
            self._store.presets = self._items
            self._rebuild_rows()

    def _delete_preset(self, idx: int) -> None:
        if 0 <= idx < len(self._items):
            self._items.pop(idx)
            self._store.presets = self._items
            self._rebuild_rows()

    def _send_item(self, item: Dict[str, Any]) -> None:
        payload_str = item.get("payload", "")
        if not payload_str:
            return
        try:
            if item.get("is_hex"):
                data = parse_hex_string(payload_str)
            else:
                data = payload_str.encode("utf-8")
                if item.get("newline", True):
                    data += b"\r\n"
            self.send_requested.emit(data)
        except ValueError as exc:
            self.error_occurred.emit(f"预设 '{item.get('name')}' 解析失败: {exc}")

    def _toggle_batch_send(self) -> None:
        if self._batch_timer.isActive():
            self.stop_batch()
            return
        selected = [it for it in self._items if it.get("enabled", False)]
        if not selected:
            self.error_occurred.emit("请先勾选至少一条预设指令")
            return
        self._batch_queue = list(selected)
        self._batch_loop = self.chk_loop.isChecked()
        self.btn_batch.setText("停止批量发送")
        self._on_batch_step()
        if self._batch_queue or self._batch_loop:
            self._batch_timer.start(self.spin_delay.value())

    def _on_batch_step(self) -> None:
        if not self._batch_queue:
            if self._batch_loop:
                self._batch_queue = [it for it in self._items if it.get("enabled", False)]
            if not self._batch_queue:
                self.stop_batch()
                return
        item = self._batch_queue.pop(0)
        self._send_item(item)

    def stop_batch(self) -> None:
        self._batch_timer.stop()
        self._batch_queue.clear()
        self.btn_batch.setText("按勾选顺序发送")

    def _export_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出预设指令集", "xcom_presets.json", "JSON Files (*.json)"
        )
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self._items, f, ensure_ascii=False, indent=2)

    def _import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入预设指令集", "", "JSON Files (*.json)"
        )
        if not path:
            return
        try:
            data = json.loads(open(path, "r", encoding="utf-8").read())
            if isinstance(data, list):
                self._items = data
                self._store.presets = self._items
                self._rebuild_rows()
        except Exception as exc:
            self.error_occurred.emit(f"导入失败: {exc}")
