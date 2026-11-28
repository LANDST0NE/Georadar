"""Tactical Field HUD bar, floating OSD banner, and startup splash screen (800x480 optimized)."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSplashScreen, QWidget


class FieldHudBar(QFrame):
    """Compact dark telemetry bar sized to fit 800px screens without clipping."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("fieldHudBar")
        self.setFixedHeight(36)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(
            """
            QFrame#fieldHudBar {
                background-color: #0a0f1d;
                border: 1px solid #1e293b;
                border-radius: 4px;
            }
            """
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 6, 2)
        layout.setSpacing(6)

        self.status_label = QLabel("■ IDLE", self)
        self.status_label.setMinimumWidth(0)
        layout.addWidget(self.status_label)

        self.depth_label = QLabel("DEPTH: 3.0m", self)
        self.depth_label.setMinimumWidth(0)
        self.depth_label.setStyleSheet(
            "color: #ffd740; background-color: #1c1917; border: 1px solid #854d0e; "
            "border-radius: 3px; padding: 2px 6px; font-family: monospace; font-size: 11px; font-weight: 900;"
        )
        layout.addWidget(self.depth_label)

        self.ref_label = QPushButton("REF: OFF", self)
        self.ref_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ref_label.setMinimumWidth(0)
        self.ref_label.setFixedHeight(24)
        layout.addWidget(self.ref_label)

        self.peak_label = QLabel("PEAK: --", self)
        self.peak_label.setMinimumWidth(0)
        self.peak_label.setStyleSheet(
            "color: #ff9100; background-color: #1f140a; border: 1px solid #9a3412; "
            "border-radius: 3px; padding: 2px 6px; font-family: monospace; font-size: 11px; font-weight: 800;"
        )
        layout.addWidget(self.peak_label)

        layout.addStretch(1)

        self.field_view_button = QPushButton("PANEL [F11]", self)
        self.field_view_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.field_view_button.setFixedHeight(26)
        self.field_view_button.setMinimumWidth(0)
        layout.addWidget(self.field_view_button)

        self.update_status(running=False, fps_hz=0.0)
        self.update_reference(active=False)
        self.set_field_view_active(True)

    def update_status(self, *, running: bool, fps_hz: float) -> None:
        """Update SCAN / IDLE badge and refresh rate."""
        if running:
            rate_text = f" {fps_hz:.1f}Hz" if fps_hz > 0.0 else ""
            text = f"● SCAN{rate_text}"
            style = (
                "color: #00e676; background-color: #002915; border: 1px solid #00e676; "
                "border-radius: 3px; padding: 2px 6px; font-family: monospace; font-size: 11px; font-weight: 900;"
            )
        else:
            text = "■ IDLE"
            style = (
                "color: #ffb300; background-color: #291e00; border: 1px solid #ffb300; "
                "border-radius: 3px; padding: 2px 6px; font-family: monospace; font-size: 11px; font-weight: 900;"
            )
        if self.status_label.text() != text:
            self.status_label.setText(text)
            self.status_label.setStyleSheet(style)

    def update_depth(self, depth_m: float) -> None:
        """Update current maximum sounding depth readout."""
        text = f"DEPTH: {depth_m:.1f}m"
        if self.depth_label.text() != text:
            self.depth_label.setText(text)

    def update_reference(self, *, active: bool) -> None:
        """Update REF: ON / OFF indicator."""
        if active:
            text = "REF: ON"
            style = (
                "QPushButton { color: #40c4ff; background-color: #00283d; border: 1px solid #0288d1; "
                "border-radius: 3px; padding: 2px 6px; font-family: monospace; font-size: 11px; font-weight: 800; }"
                "QPushButton:hover { background-color: #003b5c; }"
            )
        else:
            text = "REF: OFF"
            style = (
                "QPushButton { color: #94a3b8; background-color: #1e293b; border: 1px solid #334155; "
                "border-radius: 3px; padding: 2px 6px; font-family: monospace; font-size: 11px; font-weight: 700; }"
                "QPushButton:hover { background-color: #334155; }"
            )
        if self.ref_label.text() != text:
            self.ref_label.setText(text)
            self.ref_label.setStyleSheet(style)

    def update_peak(self, peak_depth_m: float | None) -> None:
        """Update strongest reflection peak depth readout."""
        text = f"PEAK: {peak_depth_m:.2f}m" if peak_depth_m is not None else "PEAK: --"
        if self.peak_label.text() != text:
            self.peak_label.setText(text)

    def set_field_view_active(self, active: bool) -> None:
        """Style Panel / Field View toggle button according to current state."""
        if active:
            self.field_view_button.setText("PANEL [F11]")
            self.field_view_button.setStyleSheet(
                "QPushButton { color: #0f172a; background-color: #38bdf8; border: 1px solid #7dd3fc; "
                "border-radius: 3px; padding: 2px 8px; font-family: monospace; font-size: 10px; font-weight: 800; }"
                "QPushButton:hover { background-color: #7dd3fc; }"
            )
        else:
            self.field_view_button.setText("HIDE [F11]")
            self.field_view_button.setStyleSheet(
                "QPushButton { color: #e2e8f0; background-color: #1e293b; border: 1px solid #475569; "
                "border-radius: 3px; padding: 2px 8px; font-family: monospace; font-size: 10px; font-weight: 700; }"
                "QPushButton:hover { background-color: #334155; }"
            )


class OsdBanner(QLabel):
    """Semi-transparent floating OSD notification banner over the plot area."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_message(self, text: str, *, color: str = "#00e676", duration_ms: int = 1200) -> None:
        """Display centered semi-transparent banner for duration_ms milliseconds."""
        self.setText(text)
        self.setStyleSheet(
            f"""
            QLabel {{
                background-color: rgba(10, 15, 29, 228);
                color: {color};
                border: 2px solid {color};
                border-radius: 10px;
                padding: 10px 20px;
                font-family: monospace, "Segoe UI", sans-serif;
                font-size: 18px;
                font-weight: 900;
                letter-spacing: 1px;
            }}
            """
        )
        self.adjustSize()
        parent = self.parentWidget()
        if parent is not None:
            x = max(8, (parent.width() - self.width()) // 2)
            y = max(8, (parent.height() - self.height()) // 2 - 12)
            self.move(x, y)
        self.show()
        self.raise_()
        self._hide_timer.start(duration_ms)


def create_tactical_splash() -> QSplashScreen:
    """Build a dark tactical startup splash screen for 800x480 field operator boot."""
    width, height = 560, 280
    pixmap = QPixmap(width, height)
    pixmap.fill(QColor("#0a0f1d"))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    painter.setPen(QPen(QColor("#38bdf8"), 2))
    painter.drawRoundedRect(6, 6, width - 12, height - 12, 8, 8)

    painter.setPen(QPen(QColor("#1e293b"), 1))
    painter.drawLine(28, 105, width - 28, 105)

    painter.setPen(QColor("#38bdf8"))
    painter.setFont(QFont("monospace", 20, QFont.Weight.Black))
    painter.drawText(28, 60, "RADAR SYSTEM // B-SCAN")

    painter.setPen(QColor("#94a3b8"))
    painter.setFont(QFont("monospace", 10, QFont.Weight.Bold))
    painter.drawText(28, 88, "PORTABLE GEORADAR  |  1 - 6 GHz  |  LIBREVNA NATIVE")

    painter.setPen(QColor("#00e676"))
    painter.setFont(QFont("monospace", 10, QFont.Weight.Bold))
    painter.drawText(28, 145, "[OK]  HARDWARE: LIBREVNA USB")
    painter.drawText(28, 175, "[OK]  GPIO CONTROLS: 3-BUTTON (GPIO 5, 13, 21)")
    painter.drawText(28, 205, "[..]  LOADING B-SCAN + LIVE A-SCAN UI...")

    painter.end()

    splash = QSplashScreen(pixmap, Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint)
    splash.setEnabled(False)
    return splash
