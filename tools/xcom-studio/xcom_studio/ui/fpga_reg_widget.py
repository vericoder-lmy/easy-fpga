"""FPGA ULBUS 32-bit Register Live Monitor & Bit-Field Debugger (CS0..CS6 896 regs + CS7 timeout block)."""

from collections import deque
import csv
from datetime import datetime
import time
from typing import Deque, Dict, List, Optional, Tuple

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..fpga_regs import (
    CS_BLOCKS,
    RegisterState,
    build_default_register_table,
    decode_hw_cfg,
    format_rd_cmd,
    format_wr_cmd,
    parse_fpga_response,
)
from ..themes import ThemePalette
from .icons import get_icon


class FpgaRegisterWidget(QWidget):
    """Real-time continuous register monitor, inline editor, 32-bit bit inspector, and self-test suite."""

    # Emitted when FPGA engine needs to transmit a UART command: (payload, silent_flag)
    tx_command_requested = Signal(bytes, bool)
    status_message = Signal(str, bool)  # message, is_error

    COL_WATCH = 0
    COL_ADDR = 1
    COL_CS = 2
    COL_NAME = 3
    COL_ACCESS = 4
    COL_HEX = 5
    COL_DEC = 6
    COL_STATUS = 7

    def __init__(self, theme: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._regs: Dict[int, RegisterState] = build_default_register_table()
        self._active_bank = "CS0"  # CS0..CS7, ALL_RW, WATCH
        self._filter_query = ""
        self._visible_addrs: List[int] = []
        self._addr_to_row: Dict[int, int] = {}
        self._selected_addr: int = 0x000
        self._suppress_item_changed = False

        # Command queue state machine (1-in-flight reply-driven for zero FIFO overflow & exact timeout handling)
        # Queue item: (op, addr, value_or_None, tag)
        self._cmd_queue: Deque[Tuple[str, int, Optional[int], str]] = deque()
        self._inflight: Optional[Tuple[str, int, Optional[int], str]] = None
        self._rx_line_buf = ""
        self._polling_active = False
        self._round_done_count = 0
        self._round_total = 0
        self._round_start_ts = 0.0
        self._last_fps = 0.0
        self._is_connected = False

        # Self-test tracking
        self._selftest_active = False
        self._selftest_results: List[Tuple[str, bool, str]] = []

        self._cmd_timeout_timer = QTimer(self)
        self._cmd_timeout_timer.setSingleShot(True)
        self._cmd_timeout_timer.setInterval(450)
        self._cmd_timeout_timer.timeout.connect(self._on_cmd_timeout)

        self._next_round_timer = QTimer(self)
        self._next_round_timer.setSingleShot(True)
        self._next_round_timer.timeout.connect(self._enqueue_poll_round)

        self._flash_timer = QTimer(self)
        self._flash_timer.setInterval(300)
        self._flash_timer.timeout.connect(self._decay_change_flashes)
        self._flash_timer.start()

        self._build_ui()
        self._rebuild_table()
        self._select_address(0x000)

    @property
    def silent_poll(self) -> bool:
        return self.chk_silent.isChecked()

    @property
    def is_polling_or_busy(self) -> bool:
        return self._polling_active or self._inflight is not None or bool(self._cmd_queue)

    def set_connected(self, connected: bool) -> None:
        self._is_connected = connected
        if not connected:
            self.stop_polling()
            self._clear_queue()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # ==================== 1. HARDWARE & POLLING CONTROL BAR ====================
        top_card = QFrame()
        top_card.setObjectName("SubToolbar")
        top_v = QVBoxLayout(top_card)
        top_v.setContentsMargins(10, 8, 10, 8)
        top_v.setSpacing(7)

        # Row 1: Title + main actions (generous spacing, zero overlap)
        row1 = QHBoxLayout()
        row1.setSpacing(8)

        title = QLabel("FPGA 寄存器实时调试")
        title.setObjectName("SectionTitle")
        row1.addWidget(title)

        self.lbl_hw_id = QLabel("ID: --")
        self.lbl_hw_id.setObjectName("TinyMuted")
        self.lbl_uptime = QLabel("运行: --")
        self.lbl_uptime.setObjectName("TinyMuted")
        row1.addWidget(self.lbl_hw_id)
        row1.addWidget(self.lbl_uptime)

        row1.addStretch(1)

        self.btn_identify = QPushButton("识别 0x010")
        self.btn_identify.setObjectName("SecondaryBtn")
        self.btn_identify.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_identify.setToolTip("读取 0x000(ID)、0x00C(状态)、0x010(硬件能力字)")
        self.btn_identify.clicked.connect(self.identify_hardware)
        row1.addWidget(self.btn_identify)

        self.btn_selftest = QPushButton("一键自检")
        self.btn_selftest.setObjectName("SecondaryBtn")
        self.btn_selftest.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_selftest.setToolTip("自动验证 CS0~CS6 读写与 CS7(0xE00) 超时返回 ERR_RD_TIMEOUT")
        self.btn_selftest.clicked.connect(self.run_selftest)
        row1.addWidget(self.btn_selftest)

        self.btn_read_once = QPushButton("单次读取")
        self.btn_read_once.setObjectName("SecondaryBtn")
        self.btn_read_once.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_read_once.clicked.connect(self.read_once_scope)
        row1.addWidget(self.btn_read_once)

        self.btn_poll = QPushButton("开始连续监控")
        self.btn_poll.setObjectName("PrimaryBtn")
        self.btn_poll.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_poll.setMinimumWidth(112)
        self.btn_poll.clicked.connect(self.toggle_polling)
        row1.addWidget(self.btn_poll)

        top_v.addLayout(row1)

        # Row 2: Polling scope, interval, silent toggle, search, export
        row2 = QHBoxLayout()
        row2.setSpacing(6)

        lbl_scope = QLabel("范围:")
        lbl_scope.setObjectName("MutedLabel")
        row2.addWidget(lbl_scope)

        self.combo_scope = QComboBox()
        self.combo_scope.addItems([
            "当前视野 (极速)",
            "当前 CS 块 (128)",
            "CS0~CS6 (896)",
            "仅 ★ 关注列表",
        ])
        self.combo_scope.setFixedWidth(142)
        row2.addWidget(self.combo_scope)

        self.combo_interval = QComboBox()
        self.combo_interval.addItems(["全速连续", "100 ms", "250 ms", "500 ms", "1000 ms"])
        self.combo_interval.setCurrentIndex(1)
        self.combo_interval.setFixedWidth(84)
        row2.addWidget(self.combo_interval)

        self.chk_silent = QCheckBox("静默")
        self.chk_silent.setChecked(True)
        self.chk_silent.setToolTip("勾选后，连续轮询的 rd 指令不刷屏到终端日志区")
        row2.addWidget(self.chk_silent)

        self.lbl_poll_stat = QLabel("就绪")
        self.lbl_poll_stat.setObjectName("TinyMuted")
        row2.addWidget(self.lbl_poll_stat)

        row2.addStretch(1)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("地址 / 名称...")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMinimumWidth(96)
        self.search_input.setMaximumWidth(142)
        self.search_input.textChanged.connect(self._on_search_changed)
        row2.addWidget(self.search_input)

        self.btn_export = QPushButton("CSV")
        self.btn_export.setObjectName("IconToolBtn")
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.clicked.connect(self.export_csv)
        row2.addWidget(self.btn_export)

        top_v.addLayout(row2)

        # Compact hardware summary strip
        self.lbl_hw_cfg = QLabel("架构：CS0~CS6 有效读写 (0x000~0xDFC, 896×32b)  |  CS7 预留超时测试区 (0xE00~0xFFC)")
        self.lbl_hw_cfg.setObjectName("TinyMuted")
        top_v.addWidget(self.lbl_hw_cfg)

        root.addWidget(top_card)

        # ==================== 2. CS0..CS7 BANK SELECTOR PILLS ====================
        bank_bar = QFrame()
        bank_bar.setObjectName("SubToolbar")
        bl = QVBoxLayout(bank_bar)
        bl.setContentsMargins(8, 6, 8, 6)
        bl.setSpacing(4)

        pills_row = QHBoxLayout()
        pills_row.setSpacing(4)
        self._bank_btns: Dict[str, QPushButton] = {}
        bank_defs = [
            ("CS0", "CS0"),
            ("CS1", "CS1"),
            ("CS2", "CS2"),
            ("CS3", "CS3"),
            ("CS4", "CS4"),
            ("CS5", "CS5"),
            ("CS6", "CS6"),
            ("CS7", "CS7 超时"),
            ("ALL_RW", "CS0~CS6 (896)"),
            ("WATCH", "★ 关注"),
        ]
        for bid, label in bank_defs:
            btn = QPushButton(label)
            btn.setObjectName("PillToggle")
            btn.setCheckable(True)
            btn.setChecked(bid == self._active_bank)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, b=bid: self.set_active_bank(b))
            pills_row.addWidget(btn)
            self._bank_btns[bid] = btn
        pills_row.addStretch(1)
        bl.addLayout(pills_row)

        self.lbl_bank_desc = QLabel()
        self.lbl_bank_desc.setObjectName("TinyMuted")
        bl.addWidget(self.lbl_bank_desc)
        root.addWidget(bank_bar)

        # ==================== 3. LIVE 32-BIT REGISTER TABLE ====================
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["★", "地址", "片选", "名称 / 用途", "权限", "HEX (32-bit) [双击写入]", "DEC (无符号)", "状态"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(28)

        hdr = self.table.horizontalHeader()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(self.COL_WATCH, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(self.COL_ADDR, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(self.COL_CS, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(self.COL_NAME, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(self.COL_ACCESS, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(self.COL_HEX, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(self.COL_DEC, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(self.COL_STATUS, QHeaderView.ResizeMode.Fixed)

        self.table.setColumnWidth(self.COL_WATCH, 32)
        self.table.setColumnWidth(self.COL_ADDR, 66)
        self.table.setColumnWidth(self.COL_CS, 46)
        self.table.setColumnWidth(self.COL_ACCESS, 78)
        self.table.setColumnWidth(self.COL_HEX, 126)
        self.table.setColumnWidth(self.COL_DEC, 102)
        self.table.setColumnWidth(self.COL_STATUS, 136)

        self.table.cellClicked.connect(self._on_cell_clicked)
        self.table.itemChanged.connect(self._on_item_edited)
        root.addWidget(self.table, 1)

        # ==================== 4. 32-BIT BIT-FIELD INSPECTOR & QUICK WRITE ====================
        bit_card = QFrame()
        bit_card.setObjectName("Card")
        bv = QVBoxLayout(bit_card)
        bv.setContentsMargins(10, 8, 10, 8)
        bv.setSpacing(6)

        # Top control row of Bit Inspector
        insp_top = QHBoxLayout()
        insp_top.setSpacing(8)
        self.lbl_sel_reg = QLabel("0x000 · SYS_ID [RO]")
        self.lbl_sel_reg.setStyleSheet("font-weight: 700; font-family: 'Cascadia Code', Consolas, monospace;")
        insp_top.addWidget(self.lbl_sel_reg)

        self.lbl_sel_note = QLabel()
        self.lbl_sel_note.setObjectName("TinyMuted")
        insp_top.addWidget(self.lbl_sel_note, 1)

        # Quick LED helper (visible when 0x008 selected)
        self.btn_led_hb = QPushButton("LED心跳(0)")
        self.btn_led_hb.setObjectName("MiniBtn")
        self.btn_led_hb.clicked.connect(lambda: self.write_register(0x008, 0))
        self.btn_led_on = QPushButton("LED常亮(3)")
        self.btn_led_on.setObjectName("MiniBtn")
        self.btn_led_on.clicked.connect(lambda: self.write_register(0x008, 3))
        insp_top.addWidget(self.btn_led_hb)
        insp_top.addWidget(self.btn_led_on)

        self.edit_write_hex = QLineEdit("00000000")
        self.edit_write_hex.setFixedWidth(104)
        self.edit_write_hex.setPlaceholderText("32-bit HEX")
        self.edit_write_hex.setStyleSheet("font-family: 'Cascadia Code', Consolas, monospace;")
        self.edit_write_hex.returnPressed.connect(self._on_write_selected)
        self.edit_write_hex.textEdited.connect(self._on_hex_box_edited)
        insp_top.addWidget(self.edit_write_hex)

        self.btn_read_sel = QPushButton("读")
        self.btn_read_sel.setObjectName("SecondaryBtn")
        self.btn_read_sel.setFixedWidth(48)
        self.btn_read_sel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_read_sel.clicked.connect(lambda: self.read_register(self._selected_addr))
        insp_top.addWidget(self.btn_read_sel)

        self.btn_write_sel = QPushButton("写入")
        self.btn_write_sel.setObjectName("PrimaryBtn")
        self.btn_write_sel.setFixedWidth(68)
        self.btn_write_sel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_write_sel.clicked.connect(self._on_write_selected)
        insp_top.addWidget(self.btn_write_sel)
        bv.addLayout(insp_top)

        # 32 clickable bit buttons (2 rows of 16 bits for clean fit at any window width)
        self._bit_btns: List[QPushButton] = [None] * 32  # type: ignore[list-item]
        for row_hi in (31, 15):
            brow = QHBoxLayout()
            brow.setSpacing(3)
            for bit in range(row_hi, row_hi - 16, -1):
                if bit < row_hi and (bit + 1) % 4 == 0:
                    brow.addSpacing(6)
                col_box = QVBoxLayout()
                col_box.setSpacing(1)
                idx_lbl = QLabel(str(bit))
                idx_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                idx_lbl.setStyleSheet("font-size: 9px; font-family: Consolas, monospace;")
                btn = QPushButton("0")
                btn.setCheckable(True)
                btn.setFixedSize(24, 21)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda checked, b=bit: self._on_bit_toggled(b, checked))
                self._bit_btns[bit] = btn
                col_box.addWidget(idx_lbl)
                col_box.addWidget(btn)
                brow.addLayout(col_box)
            brow.addStretch(1)
            bv.addLayout(brow)

        root.addWidget(bit_card)
        self.apply_theme(self._theme)

    def apply_theme(self, theme: ThemePalette) -> None:
        self._theme = theme
        self.btn_export.setIcon(get_icon("save", theme.text_secondary, 14))
        self.table.setStyleSheet(
            f"""
            QTableWidget {{
                background-color: {theme.bg_card};
                border: 1px solid {theme.border};
                border-radius: {theme.radius_card}px;
                gridline-color: {theme.border};
                selection-background-color: {theme.accent_soft};
                selection-color: {theme.text_primary};
            }}
            QTableWidget::item {{
                padding: 2px 6px;
                border-bottom: 1px solid {theme.border};
            }}
            QHeaderView::section {{
                background-color: {theme.bg_sidebar};
                color: {theme.text_secondary};
                border: none;
                border-bottom: 1px solid {theme.border};
                padding: 5px 6px;
                font-size: 11px;
                font-weight: 700;
            }}
            """
        )
        self._refresh_bit_button_styles()
        self._refresh_all_row_colors()
        self._update_bank_desc()

    def set_active_bank(self, bank_id: str) -> None:
        self._active_bank = bank_id
        for bid, btn in self._bank_btns.items():
            btn.setChecked(bid == bank_id)
        self._update_bank_desc()
        self._rebuild_table()

    def _update_bank_desc(self) -> None:
        t = self._theme
        if self._active_bank == "ALL_RW":
            self.lbl_bank_desc.setText("有效读写全区间：CS0 ~ CS6（0x000 ~ 0xDFC，共 7 块 × 128 = 896 个 32 位寄存器）")
            self.lbl_bank_desc.setStyleSheet(f"color: {t.text_secondary}; font-size: 11px;")
        elif self._active_bank == "WATCH":
            cnt = sum(1 for r in self._regs.values() if r.watched)
            self.lbl_bank_desc.setText(f"★ 关注列表：共 {cnt} 个置顶寄存器（点击表格最左侧 ★ 可自由添加/移除）")
            self.lbl_bank_desc.setStyleSheet(f"color: {t.accent}; font-size: 11px; font-weight: 600;")
        else:
            cs_idx = int(self._active_bank[2:])
            blk = CS_BLOCKS[cs_idx]
            if not blk.populated:
                self.lbl_bank_desc.setText(
                    f"⚠ {blk.name}（0x{blk.start_addr:03X} ~ 0x{blk.end_addr:03X}）：{blk.description}"
                )
                self.lbl_bank_desc.setStyleSheet(f"color: {t.warning}; font-size: 11px; font-weight: 600;")
            else:
                self.lbl_bank_desc.setText(
                    f"{blk.name}（0x{blk.start_addr:03X} ~ 0x{blk.end_addr:03X}，共 {blk.reg_count} 个 32-bit）：{blk.description}"
                )
                self.lbl_bank_desc.setStyleSheet(f"color: {t.text_secondary}; font-size: 11px;")

    def _on_search_changed(self, text: str) -> None:
        self._filter_query = text.strip().lower()
        self._rebuild_table()

    def _filtered_addresses(self) -> List[int]:
        addrs: List[int] = []
        q = self._filter_query
        for addr, reg in self._regs.items():
            if self._active_bank == "ALL_RW":
                if reg.cs_index > 6:
                    continue
            elif self._active_bank == "WATCH":
                if not reg.watched:
                    continue
            else:
                if reg.cs_index != int(self._active_bank[2:]):
                    continue

            if q:
                addr_hex = f"0x{addr:03x}"
                addr_short = f"{addr:x}"
                if (
                    q not in addr_hex
                    and q not in addr_short
                    and q not in reg.name.lower()
                    and q not in reg.note.lower()
                ):
                    continue
            addrs.append(addr)
        return addrs

    def _rebuild_table(self) -> None:
        self._suppress_item_changed = True
        self._visible_addrs = self._filtered_addresses()
        self._addr_to_row = {addr: i for i, addr in enumerate(self._visible_addrs)}
        self.table.setRowCount(len(self._visible_addrs))

        mono = QFont("Cascadia Code", 9)
        mono_bold = QFont("Cascadia Code", 9)
        mono_bold.setBold(True)

        for row, addr in enumerate(self._visible_addrs):
            reg = self._regs[addr]

            it_watch = QTableWidgetItem("★" if reg.watched else "☆")
            it_watch.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_watch.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

            it_addr = QTableWidgetItem(f"0x{addr:03X}")
            it_addr.setFont(mono_bold)
            it_addr.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_addr.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

            it_cs = QTableWidgetItem(f"CS{reg.cs_index}")
            it_cs.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_cs.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

            it_name = QTableWidgetItem(f"{reg.name}  —  {reg.note}")
            it_name.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

            it_acc = QTableWidgetItem(reg.access)
            it_acc.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_acc.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

            hex_txt = f"0x{reg.value:08X}" if reg.value is not None else "--------"
            it_hex = QTableWidgetItem(hex_txt)
            it_hex.setFont(mono_bold)
            it_hex.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if reg.access == "RW":
                it_hex.setFlags(
                    Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEditable
                )
            else:
                it_hex.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

            dec_txt = str(reg.value) if reg.value is not None else "--"
            it_dec = QTableWidgetItem(dec_txt)
            it_dec.setFont(mono)
            it_dec.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            it_dec.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

            it_st = QTableWidgetItem(reg.status)
            it_st.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_st.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

            self.table.setItem(row, self.COL_WATCH, it_watch)
            self.table.setItem(row, self.COL_ADDR, it_addr)
            self.table.setItem(row, self.COL_CS, it_cs)
            self.table.setItem(row, self.COL_NAME, it_name)
            self.table.setItem(row, self.COL_ACCESS, it_acc)
            self.table.setItem(row, self.COL_HEX, it_hex)
            self.table.setItem(row, self.COL_DEC, it_dec)
            self.table.setItem(row, self.COL_STATUS, it_st)

            self._style_row(row, reg)

        self._suppress_item_changed = False

    def _style_row(self, row: int, reg: RegisterState) -> None:
        t = self._theme
        it_watch = self.table.item(row, self.COL_WATCH)
        it_acc = self.table.item(row, self.COL_ACCESS)
        it_hex = self.table.item(row, self.COL_HEX)
        it_st = self.table.item(row, self.COL_STATUS)
        if not it_hex or not it_st:
            return

        if it_watch:
            it_watch.setForeground(QBrush(QColor(t.accent if reg.watched else t.text_muted)))

        if it_acc:
            if reg.access == "TIMEOUT":
                it_acc.setForeground(QBrush(QColor(t.warning)))
            elif reg.access == "RO":
                it_acc.setForeground(QBrush(QColor(t.info)))
            else:
                it_acc.setForeground(QBrush(QColor(t.success)))

        # Highlight value changes brightly!
        if reg.change_flash > 0:
            it_hex.setBackground(QBrush(QColor(t.accent_soft)))
            it_hex.setForeground(QBrush(QColor(t.accent)))
            it_st.setForeground(QBrush(QColor(t.accent)))
        elif reg.status.startswith("ERR_"):
            it_hex.setBackground(QBrush(QColor(t.warning_soft)))
            it_hex.setForeground(QBrush(QColor(t.warning)))
            it_st.setForeground(QBrush(QColor(t.warning)))
        else:
            it_hex.setBackground(QBrush(Qt.BrushStyle.NoBrush))
            it_hex.setForeground(QBrush(QColor(t.text_primary if reg.value is not None else t.text_muted)))
            it_st.setForeground(
                QBrush(QColor(t.success if reg.status == "OK" else t.text_muted))
            )

    def _refresh_all_row_colors(self) -> None:
        for row, addr in enumerate(self._visible_addrs):
            self._style_row(row, self._regs[addr])

    def _update_single_row(self, addr: int) -> None:
        row = self._addr_to_row.get(addr)
        if row is None:
            return
        reg = self._regs[addr]
        self._suppress_item_changed = True
        it_hex = self.table.item(row, self.COL_HEX)
        it_dec = self.table.item(row, self.COL_DEC)
        it_st = self.table.item(row, self.COL_STATUS)
        if it_hex:
            it_hex.setText(f"0x{reg.value:08X}" if reg.value is not None else "--------")
        if it_dec:
            it_dec.setText(str(reg.value) if reg.value is not None else "--")
        if it_st:
            it_st.setText(reg.status)
        self._style_row(row, reg)
        self._suppress_item_changed = False

    def _decay_change_flashes(self) -> None:
        for addr, reg in self._regs.items():
            if reg.change_flash > 0:
                reg.change_flash -= 1
                if reg.change_flash == 0 and reg.status == "CHANGED":
                    reg.status = "OK"
                self._update_single_row(addr)

    # ==================== TABLE INTERACTION & BIT INSPECTOR ====================
    def _on_cell_clicked(self, row: int, col: int) -> None:
        if not (0 <= row < len(self._visible_addrs)):
            return
        addr = self._visible_addrs[row]
        if col == self.COL_WATCH:
            reg = self._regs[addr]
            reg.watched = not reg.watched
            it = self.table.item(row, self.COL_WATCH)
            if it:
                it.setText("★" if reg.watched else "☆")
                self._style_row(row, reg)
            if self._active_bank == "WATCH":
                self._rebuild_table()
            else:
                self._update_bank_desc()
            return
        self._select_address(addr)

    def _on_item_edited(self, item: QTableWidgetItem) -> None:
        if self._suppress_item_changed or item.column() != self.COL_HEX:
            return
        row = item.row()
        if not (0 <= row < len(self._visible_addrs)):
            return
        addr = self._visible_addrs[row]
        raw = item.text().strip().replace("0x", "").replace("0X", "").replace("_", "")
        try:
            val = int(raw, 16) & 0xFFFFFFFF
        except ValueError:
            self.status_message.emit(f"地址 0x{addr:03X} 输入的 HEX 无效: {item.text()}", True)
            self._update_single_row(addr)
            return
        self.write_register(addr, val)

    def _select_address(self, addr: int) -> None:
        self._selected_addr = addr
        reg = self._regs[addr]
        self.lbl_sel_reg.setText(f"0x{addr:03X} · {reg.name} [{reg.access}]")
        self.lbl_sel_note.setText(reg.note)
        is_led = addr == 0x008
        self.btn_led_hb.setVisible(is_led)
        self.btn_led_on.setVisible(is_led)
        self.btn_write_sel.setEnabled(reg.access != "RO")
        val = reg.value if reg.value is not None else 0
        self.edit_write_hex.setText(f"{val:08X}")
        self._sync_bit_buttons_from_value(val)

    def _sync_bit_buttons_from_value(self, val: int) -> None:
        for b in range(32):
            bit_set = bool((val >> b) & 1)
            btn = self._bit_btns[b]
            btn.blockSignals(True)
            btn.setChecked(bit_set)
            btn.setText("1" if bit_set else "0")
            btn.blockSignals(False)
        self._refresh_bit_button_styles()

    def _refresh_bit_button_styles(self) -> None:
        t = self._theme
        for btn in self._bit_btns:
            if btn is None:
                continue
            if btn.isChecked():
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t.accent}; color: {t.text_on_accent}; "
                    f"border: none; border-radius: 4px; font-family: Consolas, monospace; font-weight: 700; font-size: 11px; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background: {t.bg_input}; color: {t.text_muted}; "
                    f"border: 1px solid {t.border}; border-radius: 4px; font-family: Consolas, monospace; font-size: 11px; }}"
                )

    def _on_bit_toggled(self, bit: int, checked: bool) -> None:
        try:
            cur = int(self.edit_write_hex.text().strip().replace("0x", ""), 16)
        except ValueError:
            cur = 0
        if checked:
            cur |= (1 << bit)
        else:
            cur &= ~(1 << bit)
        self.edit_write_hex.setText(f"{cur & 0xFFFFFFFF:08X}")
        self._bit_btns[bit].setText("1" if checked else "0")
        self._refresh_bit_button_styles()

    def _on_hex_box_edited(self, text: str) -> None:
        cleaned = text.strip().replace("0x", "").replace("0X", "")
        if not cleaned:
            return
        try:
            val = int(cleaned, 16) & 0xFFFFFFFF
            self._sync_bit_buttons_from_value(val)
        except ValueError:
            pass

    def _on_write_selected(self) -> None:
        raw = self.edit_write_hex.text().strip().replace("0x", "").replace("0X", "")
        try:
            val = int(raw, 16) & 0xFFFFFFFF
        except ValueError:
            self.status_message.emit(f"请输入合法的 32 位 HEX 数值: {raw}", True)
            return
        self.write_register(self._selected_addr, val)

    # ==================== UART REGISTER COMMAND ENGINE ====================
    def _ensure_connected(self) -> bool:
        if not self._is_connected:
            self.status_message.emit("请先点击左侧「打开串口」连接 FPGA 或 [SIM] FPGA 模拟器", True)
            return False
        return True

    def read_register(self, addr: int) -> None:
        if not self._ensure_connected():
            return
        self._cmd_queue.appendleft(("rd", addr, None, "manual"))
        self._dispatch_next()

    def write_register(self, addr: int, value: int) -> None:
        if not self._ensure_connected():
            return
        # Prioritize interactive writes ahead of background polling and read back immediately
        self._cmd_queue.appendleft(("rd", addr, None, "manual"))
        self._cmd_queue.appendleft(("wr", addr, value & 0xFFFFFFFF, "manual"))
        self._dispatch_next()

    def identify_hardware(self) -> None:
        if not self._ensure_connected():
            return
        for addr in (0x010, 0x00C, 0x000):
            self._cmd_queue.appendleft(("rd", addr, None, "manual"))
        self._dispatch_next()

    def run_selftest(self) -> None:
        """One-click hardware verification matching uart_reg_test.py (CS0..CS6 RW + CS7 timeout)."""
        if not self._ensure_connected():
            return
        self.stop_polling()
        self._clear_queue()
        self._selftest_active = True
        self._selftest_results.clear()
        seq = [
            ("rd", 0x000, None, "st_id"),
            ("rd", 0x010, None, "st_cfg"),
            ("wr", 0x1FC, 0xA1B2C3D4, "st_cs0_wr"),
            ("rd", 0x1FC, None, "st_cs0_rd"),
            ("wr", 0x204, 0x11223344, "st_cs1_wr"),
            ("rd", 0x204, None, "st_cs1_rd"),
            ("wr", 0xDFC, 0x55AA5A5A, "st_cs6_wr"),
            ("rd", 0xDFC, None, "st_cs6_rd"),
            ("rd", 0xE00, None, "st_cs7_to"),
        ]
        for item in seq:
            self._cmd_queue.append(item)
        self.lbl_poll_stat.setText("自检进行中...")
        self._dispatch_next()

    def _collect_scope_addresses(self) -> List[int]:
        scope_idx = self.combo_scope.currentIndex()
        if scope_idx == 0:
            # Current visible viewport rows in QTableWidget (ultra-fast 10-20 Hz live refresh!)
            if not self._visible_addrs:
                return []
            top_row = self.table.rowAt(0)
            if top_row < 0:
                top_row = 0
            bot_row = self.table.rowAt(max(self.table.viewport().height() - 1, 1))
            if bot_row < 0:
                bot_row = min(top_row + 24, len(self._visible_addrs) - 1)
            return self._visible_addrs[top_row : bot_row + 1]
        if scope_idx == 1:
            return list(self._visible_addrs)
        if scope_idx == 2:
            # All 896 valid RW registers CS0..CS6 (0x000..0xDFC)
            return [a for a in range(0x000, 0xE00, 4)]
        # Watch list
        return [addr for addr, reg in self._regs.items() if reg.watched]

    def read_once_scope(self) -> None:
        if not self._ensure_connected():
            return
        addrs = self._collect_scope_addresses()
        if not addrs:
            self.status_message.emit("当前范围没有可读取的寄存器", True)
            return
        self._round_done_count = 0
        self._round_total = len(addrs)
        self._round_start_ts = time.monotonic()
        for addr in addrs:
            self._cmd_queue.append(("rd", addr, None, "once"))
        self._dispatch_next()

    def toggle_polling(self) -> None:
        if self._polling_active:
            self.stop_polling()
        else:
            if not self._ensure_connected():
                return
            self._polling_active = True
            self.btn_poll.setText("停止监控")
            self.btn_poll.setObjectName("DangerBtn")
            self.btn_poll.style().unpolish(self.btn_poll)
            self.btn_poll.style().polish(self.btn_poll)
            self._enqueue_poll_round()

    def stop_polling(self) -> None:
        self._polling_active = False
        self._next_round_timer.stop()
        # Drop queued background poll reads, keep manual ops clean
        self._cmd_queue = deque(x for x in self._cmd_queue if x[3] == "manual")
        self.btn_poll.setText("开始连续监控")
        self.btn_poll.setObjectName("PrimaryBtn")
        self.btn_poll.style().unpolish(self.btn_poll)
        self.btn_poll.style().polish(self.btn_poll)
        self.lbl_poll_stat.setText("已停止")

    def _clear_queue(self) -> None:
        self._cmd_queue.clear()
        self._inflight = None
        self._rx_line_buf = ""
        self._cmd_timeout_timer.stop()
        self._next_round_timer.stop()

    def _enqueue_poll_round(self) -> None:
        if not self._polling_active or not self._is_connected:
            return
        addrs = self._collect_scope_addresses()
        if not addrs:
            self._next_round_timer.start(300)
            return
        self._round_done_count = 0
        self._round_total = len(addrs)
        self._round_start_ts = time.monotonic()
        for addr in addrs:
            self._cmd_queue.append(("rd", addr, None, "poll"))
        self._dispatch_next()

    def _dispatch_next(self) -> None:
        if self._inflight is not None or not self._cmd_queue or not self._is_connected:
            return
        op, addr, val, tag = self._cmd_queue.popleft()
        self._inflight = (op, addr, val, tag)
        payload = format_rd_cmd(addr) if op == "rd" else format_wr_cmd(addr, val or 0)
        silent = self.silent_poll and tag in ("poll", "once")
        self._cmd_timeout_timer.start()
        self.tx_command_requested.emit(payload, silent)

    def feed_rx_bytes(self, data: bytes) -> bool:
        """
        Consume incoming UART bytes when an FPGA command is in flight.
        Returns True if these bytes belonged to silent FPGA polling (so SessionTab can skip flooding Terminal).
        """
        if self._inflight is None:
            return False
        silent_current = self.silent_poll and self._inflight[3] in ("poll", "once")
        text = data.decode("ascii", errors="ignore")
        if not text:
            return silent_current
        self._rx_line_buf += text
        while "\n" in self._rx_line_buf:
            line, self._rx_line_buf = self._rx_line_buf.split("\n", 1)
            cleaned = line.strip()
            if not cleaned:
                continue
            self._handle_response_line(cleaned)
        return silent_current

    def _handle_response_line(self, line: str) -> None:
        if self._inflight is None:
            return
        kind, val, raw = parse_fpga_response(line)
        if kind == "UNKNOWN":
            return

        self._cmd_timeout_timer.stop()
        op, addr, wr_val, tag = self._inflight
        self._inflight = None

        reg = self._regs.get(addr)
        if reg is not None:
            if op == "rd":
                if kind == "VALUE" and val is not None:
                    changed = reg.value is not None and reg.value != val
                    reg.prev_value = reg.value
                    reg.value = val
                    if changed:
                        reg.status = "CHANGED"
                        reg.change_flash = 5
                    else:
                        if reg.change_flash == 0:
                            reg.status = "OK"
                    self._update_hw_badges_if_sys(addr, val)
                elif kind == "ERROR":
                    reg.status = raw
                    reg.value = None
                self._update_single_row(addr)
                if addr == self._selected_addr and reg.value is not None:
                    self.edit_write_hex.setText(f"{reg.value:08X}")
                    self._sync_bit_buttons_from_value(reg.value)
            elif op == "wr":
                if kind == "OK":
                    reg.status = "OK"
                    if tag == "manual":
                        self.status_message.emit(f"写入成功: 0x{addr:03X} = 0x{(wr_val or 0):08X}", False)
                elif kind == "ERROR":
                    reg.status = raw
                    self.status_message.emit(f"写入 0x{addr:03X} 返回 {raw}", True)
                self._update_single_row(addr)

        if tag.startswith("st_"):
            self._record_selftest_step(tag, kind, val, raw)

        if tag in ("poll", "once"):
            self._round_done_count += 1
            if self._round_done_count >= max(self._round_total, 1):
                dt = max(time.monotonic() - self._round_start_ts, 0.001)
                self._last_fps = 1.0 / dt
                self.lbl_poll_stat.setText(
                    f"已刷新 {self._round_done_count}/{self._round_total} · {self._last_fps:.1f} 轮/秒"
                )
            else:
                if self._round_done_count % 8 == 0:
                    self.lbl_poll_stat.setText(f"读取中 {self._round_done_count}/{self._round_total}...")

        if self._cmd_queue:
            self._dispatch_next()
        elif self._polling_active:
            intervals = [0, 100, 250, 500, 1000]
            delay = intervals[self.combo_interval.currentIndex()]
            self._next_round_timer.start(delay)

    def _on_cmd_timeout(self) -> None:
        if self._inflight is None:
            return
        op, addr, _val, tag = self._inflight
        self._inflight = None
        reg = self._regs.get(addr)
        if reg:
            reg.status = "ERR_UART_TO"
            self._update_single_row(addr)
        if tag.startswith("st_"):
            self._record_selftest_step(tag, "ERROR", None, "ERR_UART_TO")
        if self._cmd_queue:
            self._dispatch_next()
        elif self._polling_active:
            self._next_round_timer.start(300)

    def _update_hw_badges_if_sys(self, addr: int, val: int) -> None:
        if addr == 0x000:
            self.lbl_hw_id.setText(f"ID: 0x{val:08X}")
        elif addr == 0x010:
            mode, cs_num, reg_num = decode_hw_cfg(val)
            valid_cs = max(cs_num - 1, 0)
            self.lbl_hw_cfg.setText(
                f"MODE={mode} · CS0~CS{valid_cs - 1} ({valid_cs * reg_num}×32b) | CS{cs_num - 1} 超时区"
            )
        elif addr == 0x00C:
            uptime_s = (val >> 16) & 0xFFFF
            self.lbl_uptime.setText(f"运行: {uptime_s}s")

    def _record_selftest_step(self, tag: str, kind: str, val: Optional[int], raw: str) -> None:
        checks = {
            "st_id": ("CS0 ID(0x000)", kind == "VALUE" and val == 0x55AA0002, raw),
            "st_cfg": ("HW_CFG(0x010)", kind == "VALUE" and val is not None and (val & 0xFF) == 128, raw),
            "st_cs0_wr": ("CS0 写 0x1FC", kind == "OK", raw),
            "st_cs0_rd": ("CS0 读 0x1FC", kind == "VALUE" and val == 0xA1B2C3D4, raw),
            "st_cs1_wr": ("CS1 写 0x204", kind == "OK", raw),
            "st_cs1_rd": ("CS1 读 0x204", kind == "VALUE" and val == 0x11223344, raw),
            "st_cs6_wr": ("CS6 写 0xDFC", kind == "OK", raw),
            "st_cs6_rd": ("CS6 读 0xDFC", kind == "VALUE" and val == 0x55AA5A5A, raw),
            "st_cs7_to": ("CS7 超时 0xE00", kind == "ERROR" and raw == "ERR_RD_TIMEOUT", raw),
        }
        if tag in checks:
            self._selftest_results.append(checks[tag])
        if not self._cmd_queue and self._selftest_active:
            self._selftest_active = False
            passed = sum(1 for _, ok, _ in self._selftest_results if ok)
            total = len(self._selftest_results)
            summary = f"FPGA 自检完成: {passed}/{total} 项通过"
            self.lbl_poll_stat.setText(summary)
            self.status_message.emit(summary, passed != total)

    def export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出 FPGA 寄存器快照 CSV",
            f"fpga_regs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            "CSV Files (*.csv)",
        )
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["Address", "CS", "Name", "Access", "Hex", "Dec", "Status", "Note"])
            for addr in self._visible_addrs:
                r = self._regs[addr]
                writer.writerow([
                    f"0x{addr:03X}",
                    f"CS{r.cs_index}",
                    r.name,
                    r.access,
                    f"0x{r.value:08X}" if r.value is not None else "",
                    r.value if r.value is not None else "",
                    r.status,
                    r.note,
                ])
        self.status_message.emit(f"已导出 {len(self._visible_addrs)} 条寄存器快照到 {path}", False)

    def cleanup(self) -> None:
        self._flash_timer.stop()
        self.stop_polling()
        self._clear_queue()
