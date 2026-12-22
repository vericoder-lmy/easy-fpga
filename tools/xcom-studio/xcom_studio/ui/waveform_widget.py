"""Real-time antialiased multi-channel waveform oscilloscope/plotter (VOFA+ FireWater / CSV / key:val)."""

from collections import deque
import csv
from datetime import datetime
import math
from typing import Deque, Dict, List, Optional

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..themes import ThemePalette
from .icons import get_icon


class _PlotCanvas(QWidget):
    """Custom 60fps QPainter antialiased multi-channel oscilloscope canvas with crosshair hover."""

    def __init__(self, theme: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.channels: Dict[str, Deque[float]] = {}
        self.channel_order: List[str] = []
        self.channel_visible: Dict[str, bool] = {}
        self.window_size = 240
        self.auto_scale = True
        self.y_min = -10.0
        self.y_max = 100.0
        self._hover_pos: Optional[QPointF] = None

        self.setMouseTracking(True)
        self.setMinimumHeight(180)

    def set_theme(self, theme: ThemePalette) -> None:
        self._theme = theme
        self.update()

    def channel_color(self, idx: int) -> QColor:
        palette = self._theme.plot_channels
        return QColor(palette[idx % len(palette)])

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._hover_pos = event.position()
        self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_pos = None
        self.update()
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self.auto_scale = True
        self.update()
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        self.auto_scale = False
        center = (self.y_min + self.y_max) / 2.0
        half = max((self.y_max - self.y_min) / 2.0, 1e-3)
        factor = 0.85 if delta > 0 else 1.18
        self.y_min = center - half * factor
        self.y_max = center + half * factor
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = self._theme

        rect = self.rect()
        bg_path = QPainterPath()
        bg_path.addRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), t.radius_card, t.radius_card)
        painter.fillPath(bg_path, QColor(t.bg_plot))
        painter.setPen(QPen(QColor(t.border), 1.0))
        painter.drawPath(bg_path)

        margin_l, margin_r, margin_t, margin_b = 58, 18, 18, 28
        plot_rect = QRectF(
            margin_l,
            margin_t,
            max(rect.width() - margin_l - margin_r, 40),
            max(rect.height() - margin_t - margin_b, 40),
        )

        active_channels = [
            name for name in self.channel_order
            if self.channel_visible.get(name, True) and len(self.channels.get(name, ())) > 0
        ]

        if not active_channels:
            painter.setPen(QColor(t.text_muted))
            font = QFont("Segoe UI", 10)
            painter.setFont(font)
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignCenter,
                "等待波形数据...\n支持格式: temp:25.4, pwm:50.2  |  1.2, 3.4, 5.6  |  d:1.2,3.4 (VOFA+ FireWater)",
            )
            painter.end()
            return

        # Compute Y range
        if self.auto_scale:
            vmin = math.inf
            vmax = -math.inf
            for name in active_channels:
                pts = list(self.channels[name])[-self.window_size :]
                if pts:
                    vmin = min(vmin, min(pts))
                    vmax = max(vmax, max(pts))
            if not math.isfinite(vmin) or not math.isfinite(vmax):
                vmin, vmax = 0.0, 1.0
            span = vmax - vmin
            if span < 1e-6:
                span = max(abs(vmax) * 0.2, 1.0)
            pad = span * 0.14
            self.y_min = vmin - pad
            self.y_max = vmax + pad

        y_span = max(self.y_max - self.y_min, 1e-6)

        # Draw grid & axis labels
        grid_pen = QPen(QColor(t.plot_grid), 1.0, Qt.PenStyle.DashLine)
        axis_font = QFont("Consolas", 8)
        painter.setFont(axis_font)

        y_steps = 5
        for i in range(y_steps + 1):
            frac = i / y_steps
            y = plot_rect.bottom() - frac * plot_rect.height()
            val = self.y_min + frac * y_span
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(plot_rect.left(), y), QPointF(plot_rect.right(), y))
            painter.setPen(QColor(t.plot_axis))
            label = f"{val:.2f}" if abs(y_span) < 20 else f"{val:.1f}"
            painter.drawText(
                QRectF(4, y - 9, margin_l - 10, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                label,
            )

        x_steps = 6
        for i in range(x_steps + 1):
            frac = i / x_steps
            x = plot_rect.left() + frac * plot_rect.width()
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(x, plot_rect.top()), QPointF(x, plot_rect.bottom()))
            painter.setPen(QColor(t.plot_axis))
            idx_lbl = f"-{int((1.0 - frac) * self.window_size)}" if i < x_steps else "now"
            painter.drawText(
                QRectF(x - 24, plot_rect.bottom() + 4, 48, 18),
                Qt.AlignmentFlag.AlignCenter,
                idx_lbl,
            )

        # Clip to plot region for curves
        painter.save()
        painter.setClipRect(plot_rect)

        max_len = max(len(self.channels[name]) for name in active_channels)
        n_visible = min(max_len, self.window_size)
        dx = plot_rect.width() / max(self.window_size - 1, 1)

        # Draw curves
        for idx, name in enumerate(self.channel_order):
            if name not in active_channels:
                continue
            pts = list(self.channels[name])[-self.window_size :]
            if len(pts) < 2:
                continue
            color = self.channel_color(idx)
            offset = self.window_size - len(pts)
            path = QPainterPath()
            first_x = plot_rect.left() + offset * dx
            for j, val in enumerate(pts):
                x = plot_rect.left() + (offset + j) * dx
                y = plot_rect.bottom() - ((val - self.y_min) / y_span) * plot_rect.height()
                if j == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)

            # Soft gradient area fill for first 2 channels
            if len(active_channels) <= 3 and idx < 2:
                fill_path = QPainterPath(path)
                last_x = plot_rect.left() + (offset + len(pts) - 1) * dx
                fill_path.lineTo(last_x, plot_rect.bottom())
                fill_path.lineTo(first_x, plot_rect.bottom())
                fill_path.closeSubpath()
                grad = QLinearGradient(0, plot_rect.top(), 0, plot_rect.bottom())
                c_top = QColor(color)
                c_top.setAlpha(45)
                c_bot = QColor(color)
                c_bot.setAlpha(0)
                grad.setColorAt(0.0, c_top)
                grad.setColorAt(1.0, c_bot)
                painter.fillPath(fill_path, grad)

            pen = QPen(color, 2.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPath(path)

        painter.restore()

        # Hover crosshair & tooltip card
        if self._hover_pos and plot_rect.contains(self._hover_pos) and n_visible > 0:
            rel_x = self._hover_pos.x() - plot_rect.left()
            sample_slot = int(round(rel_x / dx))
            sample_slot = max(0, min(self.window_size - 1, sample_slot))
            snap_x = plot_rect.left() + sample_slot * dx

            cross_pen = QPen(QColor(t.text_muted), 1.0, Qt.PenStyle.DotLine)
            painter.setPen(cross_pen)
            painter.drawLine(QPointF(snap_x, plot_rect.top()), QPointF(snap_x, plot_rect.bottom()))

            tooltip_rows = []
            for idx, name in enumerate(self.channel_order):
                if name not in active_channels:
                    continue
                pts = list(self.channels[name])[-self.window_size :]
                offset = self.window_size - len(pts)
                local_i = sample_slot - offset
                if 0 <= local_i < len(pts):
                    val = pts[local_i]
                    y = plot_rect.bottom() - ((val - self.y_min) / y_span) * plot_rect.height()
                    color = self.channel_color(idx)
                    if plot_rect.top() <= y <= plot_rect.bottom():
                        painter.setBrush(color)
                        painter.setPen(QPen(QColor(t.bg_plot), 2.0))
                        painter.drawEllipse(QPointF(snap_x, y), 4.0, 4.0)
                    tooltip_rows.append((name, val, color))

            if tooltip_rows:
                row_h = 18
                box_w = 152
                box_h = 12 + len(tooltip_rows) * row_h
                box_x = snap_x + 12
                if box_x + box_w > plot_rect.right():
                    box_x = snap_x - box_w - 12
                box_y = max(plot_rect.top() + 6, min(self._hover_pos.y() - box_h / 2, plot_rect.bottom() - box_h - 6))
                box_rect = QRectF(box_x, box_y, box_w, box_h)

                card_bg = QColor(t.bg_card)
                card_bg.setAlpha(235)
                card_path = QPainterPath()
                card_path.addRoundedRect(box_rect, 8, 8)
                painter.fillPath(card_path, card_bg)
                painter.setPen(QPen(QColor(t.border_strong), 1.0))
                painter.drawPath(card_path)

                painter.setFont(QFont("Consolas", 8))
                for i, (name, val, color) in enumerate(tooltip_rows):
                    ry = box_y + 6 + i * row_h
                    painter.setBrush(color)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawEllipse(QPointF(box_x + 12, ry + 9), 3.5, 3.5)
                    painter.setPen(QColor(t.text_primary))
                    painter.drawText(
                        QRectF(box_x + 22, ry, box_w - 28, row_h),
                        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                        f"{name[:10]:<10} {val:7.2f}",
                    )

        painter.end()


class WaveformWidget(QWidget):
    """Complete waveform toolbar + interactive channel legend + 60fps canvas."""

    MAX_HISTORY = 2000

    def __init__(self, theme: ThemePalette, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._paused = False
        self._dirty = False
        self._channel_pills: Dict[str, QPushButton] = {}
        self._latest_values: Dict[str, float] = {}

        self._build_ui()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(33)  # ~30fps smooth UI update
        self._refresh_timer.timeout.connect(self._on_tick)
        self._refresh_timer.start()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # Toolbar (2 clean rows: controls row + dedicated live channel legend strip)
        bar = QFrame()
        bar.setObjectName("SubToolbar")
        bar_outer = QVBoxLayout(bar)
        bar_outer.setContentsMargins(10, 6, 10, 6)
        bar_outer.setSpacing(5)

        bar_layout = QHBoxLayout()
        bar_layout.setContentsMargins(0, 0, 0, 0)
        bar_layout.setSpacing(6)

        title = QLabel("实时波形")
        title.setObjectName("SectionTitle")
        bar_layout.addWidget(title)

        hint = QLabel("悬停查看数值 · 滚轮缩放 · 双击复原")
        hint.setObjectName("TinyMuted")
        bar_layout.addWidget(hint)
        bar_layout.addStretch(1)

        # Window size combo
        self.combo_points = QComboBox()
        self.combo_points.addItems(["120 点", "240 点", "500 点", "1000 点"])
        self.combo_points.setCurrentIndex(1)
        self.combo_points.setFixedWidth(84)
        self.combo_points.currentIndexChanged.connect(self._on_window_changed)
        bar_layout.addWidget(self.combo_points)

        self.btn_autoscale = QPushButton("自动量程")
        self.btn_autoscale.setObjectName("PillToggle")
        self.btn_autoscale.setCheckable(True)
        self.btn_autoscale.setChecked(True)
        self.btn_autoscale.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_autoscale.toggled.connect(self._on_autoscale)
        bar_layout.addWidget(self.btn_autoscale)

        self.btn_pause = QPushButton("暂停")
        self.btn_pause.setObjectName("PillToggle")
        self.btn_pause.setCheckable(True)
        self.btn_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pause.toggled.connect(self._on_pause)
        bar_layout.addWidget(self.btn_pause)

        self.btn_export = QPushButton("CSV")
        self.btn_export.setObjectName("IconToolBtn")
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_export.clicked.connect(self.export_csv)
        bar_layout.addWidget(self.btn_export)

        self.btn_clear = QPushButton("清空")
        self.btn_clear.setObjectName("IconToolBtn")
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.clicked.connect(self.clear)
        bar_layout.addWidget(self.btn_clear)

        bar_outer.addLayout(bar_layout)

        # Dedicated live channel pills row
        self._pills_host = QWidget()
        self._pills_host.setStyleSheet("background: transparent;")
        self._pills_layout = QHBoxLayout(self._pills_host)
        self._pills_layout.setContentsMargins(0, 0, 0, 0)
        self._pills_layout.setSpacing(6)
        self._empty_legend_lbl = QLabel("通道图例：连接传感器后自动识别并显示实时数值")
        self._empty_legend_lbl.setObjectName("TinyMuted")
        self._pills_layout.addWidget(self._empty_legend_lbl)
        self._pills_layout.addStretch(1)
        bar_outer.addWidget(self._pills_host)

        root.addWidget(bar)

        self.canvas = _PlotCanvas(self._theme)
        root.addWidget(self.canvas, 1)

        self.apply_theme(self._theme)

    def apply_theme(self, theme: ThemePalette) -> None:
        self._theme = theme
        self.canvas.set_theme(theme)
        self.btn_export.setIcon(get_icon("save", theme.text_secondary, 14))
        self.btn_clear.setIcon(get_icon("trash", theme.text_secondary, 14))
        self._refresh_pill_styles()

    def feed_sample(self, sample: Dict[str, float]) -> None:
        if self._paused or not sample:
            return
        for name, val in sample.items():
            if name not in self.canvas.channels:
                self.canvas.channels[name] = deque(maxlen=self.MAX_HISTORY)
                self.canvas.channel_order.append(name)
                self.canvas.channel_visible[name] = True
                self._add_channel_pill(name)
            self.canvas.channels[name].append(val)
            self._latest_values[name] = val
        self._dirty = True

    def _add_channel_pill(self, name: str) -> None:
        self._empty_legend_lbl.hide()
        idx = self.canvas.channel_order.index(name)
        btn = QPushButton(f"● {name}")
        btn.setCheckable(True)
        btn.setChecked(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.toggled.connect(lambda checked, n=name: self._toggle_channel(n, checked))
        self._channel_pills[name] = btn
        self._pills_layout.insertWidget(self._pills_layout.count() - 1, btn)
        self._style_channel_pill(btn, idx, True)

    def _style_channel_pill(self, btn: QPushButton, idx: int, visible: bool) -> None:
        color = self.canvas.channel_color(idx).name()
        t = self._theme
        if visible:
            btn.setStyleSheet(
                f"QPushButton {{ background: {t.bg_input}; border: 1px solid {color}; "
                f"border-radius: 11px; padding: 2px 9px; font-size: 11px; font-weight: 600; color: {color}; }}"
            )
        else:
            btn.setStyleSheet(
                f"QPushButton {{ background: transparent; border: 1px solid {t.border}; "
                f"border-radius: 11px; padding: 2px 9px; font-size: 11px; color: {t.text_muted}; }}"
            )

    def _refresh_pill_styles(self) -> None:
        for idx, name in enumerate(self.canvas.channel_order):
            btn = self._channel_pills.get(name)
            if btn:
                self._style_channel_pill(btn, idx, self.canvas.channel_visible.get(name, True))

    def _toggle_channel(self, name: str, checked: bool) -> None:
        self.canvas.channel_visible[name] = checked
        idx = self.canvas.channel_order.index(name)
        btn = self._channel_pills.get(name)
        if btn:
            self._style_channel_pill(btn, idx, checked)
        self.canvas.update()

    def _on_tick(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        for name, val in self._latest_values.items():
            btn = self._channel_pills.get(name)
            if btn:
                btn.setText(f"● {name}: {val:.2f}")
        self.canvas.update()

    def _on_window_changed(self, index: int) -> None:
        sizes = [120, 240, 500, 1000]
        self.canvas.window_size = sizes[index]
        self.canvas.update()

    def _on_autoscale(self, checked: bool) -> None:
        self.canvas.auto_scale = checked
        self.canvas.update()

    def _on_pause(self, checked: bool) -> None:
        self._paused = checked
        self.btn_pause.setText("继续" if checked else "暂停")

    def clear(self) -> None:
        self.canvas.channels.clear()
        self.canvas.channel_order.clear()
        self.canvas.channel_visible.clear()
        self._latest_values.clear()
        for btn in self._channel_pills.values():
            btn.deleteLater()
        self._channel_pills.clear()
        self._empty_legend_lbl.show()
        self.canvas.update()

    def export_csv(self) -> None:
        if not self.canvas.channel_order:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出波形数据 CSV",
            f"waveform_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            "CSV Files (*.csv)",
        )
        if not path:
            return
        cols = self.canvas.channel_order
        max_len = max(len(self.canvas.channels[c]) for c in cols)
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["index"] + cols)
            for i in range(max_len):
                row = [i]
                for c in cols:
                    pts = self.canvas.channels[c]
                    row.append(pts[i] if i < len(pts) else "")
                writer.writerow(row)
