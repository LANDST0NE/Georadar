"""Tactical Field HUD bar, floating OSD banner, and startup splash screen."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSplashScreen, QWidget


class FieldHudBar(QFrame):
    """Compact dark telemetry bar displayed at the top of the radar window."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("fieldHudBar")
        self.setFixedHeight(48)
        self.setStyleSheet(
            """
            QFrame#fieldHudBar {
                background-color: #0a0f1d;
                border: 1px solid #1e293b;
                border-radius: 6px;
            }
            """
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(8)

        self.title_label = QLabel("RADAR // FIELD OPS", self)
        self.title_label.setStyleSheet(
            "color: #64b5f6; font-family: monospace; font-size: 13px; font-weight: 800; letter-spacing: 1px;"
        )
        layout.addWidget(self.title_label)

        self.status_label = QLabel("■ STANDBY", self)
        layout.addWidget(self.status_label)

        self.depth_label = QLabel("DEPTH: 14.0 m", self)
        self.depth_label.setStyleSheet(
            "color: #ffd740; background-color: #1c1917; border: 1px solid #854d0e; "
            "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 15px; font-weight: 900;"
        )
        layout.addWidget(self.depth_label)

        self.ref_label = QLabel("REF: NONE", self)
        layout.addWidget(self.ref_label)

        self.snr_label = QLabel("SNR: -- dB", self)
        layout.addWidget(self.snr_label)

        self.peak_label = QLabel("PEAK: -- m", self)
        self.peak_label.setStyleSheet(
            "color: #ff9100; background-color: #1f140a; border: 1px solid #9a3412; "
            "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 800;"
        )
        layout.addWidget(self.peak_label)

        self.target_label = QLabel("TGT: NONE", self)
        layout.addWidget(self.target_label)

        layout.addStretch(1)

        self.field_view_button = QPushButton("FIELD VIEW [F11]", self)
        self.field_view_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.field_view_button.setFixedHeight(32)
        layout.addWidget(self.field_view_button)

        self.update_status(running=False, fps_hz=0.0)
        self.update_reference(active=False)
        self.update_snr(None)
        self.update_target(None)
        self.set_field_view_active(True)

    def update_status(self, *, running: bool, fps_hz: float) -> None:
        """Update SCANNING / STANDBY badge and refresh rate."""
        if running:
            rate_text = f" [{fps_hz:.1f} Hz]" if fps_hz > 0.0 else ""
            text = f"● SCANNING{rate_text}"
            style = (
                "color: #00e676; background-color: #002915; border: 1px solid #00e676; "
                "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 900;"
            )
        else:
            text = "■ STANDBY"
            style = (
                "color: #ffb300; background-color: #291e00; border: 1px solid #ffb300; "
                "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 900;"
            )
        if self.status_label.text() != text:
            self.status_label.setText(text)
            self.status_label.setStyleSheet(style)

    def update_depth(self, depth_m: float) -> None:
        """Update current maximum sounding depth readout."""
        text = f"DEPTH: {depth_m:.1f} m"
        if self.depth_label.text() != text:
            self.depth_label.setText(text)

    def update_reference(self, *, active: bool) -> None:
        """Update REF: ACTIVE / NONE indicator."""
        if active:
            text = "REF: ACTIVE"
            style = (
                "color: #40c4ff; background-color: #00283d; border: 1px solid #0288d1; "
                "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 800;"
            )
        else:
            text = "REF: NONE"
            style = (
                "color: #94a3b8; background-color: #1e293b; border: 1px solid #334155; "
                "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 700;"
            )
        if self.ref_label.text() != text:
            self.ref_label.setText(text)
            self.ref_label.setStyleSheet(style)

    def update_snr(self, snr_db: float | None) -> None:
        """Update antenna coupling / signal-to-noise quality badge."""
        if snr_db is None:
            text = "SNR: -- dB"
            style = (
                "color: #94a3b8; background-color: #1e293b; border: 1px solid #334155; "
                "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 700;"
            )
        elif snr_db >= 12.0:
            text = f"SNR: {snr_db:.0f} dB (GOOD)"
            style = (
                "color: #00e676; background-color: #002915; border: 1px solid #059669; "
                "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 800;"
            )
        elif snr_db >= 6.0:
            text = f"SNR: {snr_db:.0f} dB (FAIR)"
            style = (
                "color: #ffd740; background-color: #291e00; border: 1px solid #d97706; "
                "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 800;"
            )
        else:
            text = f"SNR: {snr_db:.0f} dB (WEAK)"
            style = (
                "color: #ff5252; background-color: #2c0b0e; border: 1px solid #dc2626; "
                "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 800;"
            )
        if self.snr_label.text() != text:
            self.snr_label.setText(text)
            self.snr_label.setStyleSheet(style)

    def update_peak(self, peak_depth_m: float | None) -> None:
        """Update strongest reflection peak depth readout."""
        text = f"PEAK: {peak_depth_m:.2f} m" if peak_depth_m is not None else "PEAK: -- m"
        if self.peak_label.text() != text:
            self.peak_label.setText(text)

    def update_target(self, target_depth_m: float | None) -> None:
        """Update top detected anomaly target depth readout."""
        if target_depth_m is not None:
            text = f"TGT: {target_depth_m:.2f} m"
            style = (
                "color: #00e676; background-color: #022c22; border: 1px solid #10b981; "
                "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 900;"
            )
        else:
            text = "TGT: NONE"
            style = (
                "color: #94a3b8; background-color: #1e293b; border: 1px solid #334155; "
                "border-radius: 4px; padding: 4px 8px; font-family: monospace; font-size: 13px; font-weight: 700;"
            )
        if self.target_label.text() != text:
            self.target_label.setText(text)
            self.target_label.setStyleSheet(style)

    def set_field_view_active(self, active: bool) -> None:
        """Style Field View toggle button according to current state."""
        if active:
            self.field_view_button.setText("FIELD VIEW [F11]: ON")
            self.field_view_button.setStyleSheet(
                "QPushButton { color: #0f172a; background-color: #38bdf8; border: 1px solid #7dd3fc; "
                "border-radius: 4px; padding: 4px 10px; font-family: monospace; font-size: 12px; font-weight: 800; }"
                "QPushButton:hover { background-color: #7dd3fc; }"
            )
        else:
            self.field_view_button.setText("FIELD VIEW [F11]: OFF")
            self.field_view_button.setStyleSheet(
                "QPushButton { color: #e2e8f0; background-color: #1e293b; border: 1px solid #475569; "
                "border-radius: 4px; padding: 4px 10px; font-family: monospace; font-size: 12px; font-weight: 700; }"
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
                background-color: rgba(10, 15, 29, 224);
                color: {color};
                border: 2px solid {color};
                border-radius: 12px;
                padding: 14px 28px;
                font-family: monospace, "Segoe UI", sans-serif;
                font-size: 24px;
                font-weight: 900;
                letter-spacing: 2px;
            }}
            """
        )
        self.adjustSize()
        parent = self.parentWidget()
        if parent is not None:
            x = max(10, (parent.width() - self.width()) // 2)
            y = max(10, (parent.height() - self.height()) // 2 - 20)
            self.move(x, y)
        self.show()
        self.raise_()
        self._hide_timer.start(duration_ms)


def create_tactical_splash() -> QSplashScreen:
    """Build a dark tactical startup splash screen for field operator boot."""
    width, height = 680, 340
    pixmap = QPixmap(width, height)
    pixmap.fill(QColor("#0a0f1d"))

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Outer tactical border
    painter.setPen(QPen(QColor("#38bdf8"), 2))
    painter.drawRoundedRect(6, 6, width - 12, height - 12, 10, 10)

    # Subtle inner accent line
    painter.setPen(QPen(QColor("#1e293b"), 1))
    painter.drawLine(36, 130, width - 36, 130)

    # Main title
    painter.setPen(QColor("#38bdf8"))
    painter.setFont(QFont("monospace", 24, QFont.Weight.Black))
    painter.drawText(36, 75, "RADAR SYSTEM // SFCW")

    # Subtitle
    painter.setPen(QColor("#94a3b8"))
    painter.setFont(QFont("monospace", 12, QFont.Weight.Bold))
    painter.drawText(36, 108, "PORTABLE GEORADAR CONSOLE  |  1 - 6 GHz  |  LIBREVNA NATIVE")

    # Hardware readiness badge
    painter.setPen(QColor("#00e676"))
    painter.setFont(QFont("monospace", 11, QFont.Weight.Bold))
    painter.drawText(36, 175, "[OK]  HARDWARE INTERFACE: LIBREVNA USB")
    painter.drawText(36, 205, "[OK]  GPIO FIELD CONTROLS: 4-BUTTON + LONG-PRESS")
    painter.drawText(36, 235, "[..]  LOADING C++ PROCESSING PIPELINE & UI...")

    painter.end()

    splash = QSplashScreen(pixmap, Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint)
    splash.setEnabled(False)
    return splash
