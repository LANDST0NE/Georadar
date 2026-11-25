"""Tactical Field HUD bar and floating OSD banner for 7-10 inch operator displays."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget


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
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(12)

        self.title_label = QLabel("RADAR // FIELD OPS", self)
        self.title_label.setStyleSheet(
            "color: #64b5f6; font-family: monospace; font-size: 14px; font-weight: 800; letter-spacing: 1px;"
        )
        layout.addWidget(self.title_label)

        self.status_label = QLabel("■ STANDBY", self)
        layout.addWidget(self.status_label)

        self.depth_label = QLabel("DEPTH: 14.0 m", self)
        self.depth_label.setStyleSheet(
            "color: #ffd740; background-color: #1c1917; border: 1px solid #854d0e; "
            "border-radius: 4px; padding: 4px 10px; font-family: monospace; font-size: 16px; font-weight: 900;"
        )
        layout.addWidget(self.depth_label)

        self.ref_label = QLabel("REF: NONE", self)
        layout.addWidget(self.ref_label)

        self.peak_label = QLabel("PEAK: -- m", self)
        self.peak_label.setStyleSheet(
            "color: #ff9100; background-color: #1f140a; border: 1px solid #9a3412; "
            "border-radius: 4px; padding: 4px 10px; font-family: monospace; font-size: 14px; font-weight: 800;"
        )
        layout.addWidget(self.peak_label)

        layout.addStretch(1)

        self.field_view_button = QPushButton("FIELD VIEW [F11]", self)
        self.field_view_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.field_view_button.setFixedHeight(32)
        layout.addWidget(self.field_view_button)

        self.update_status(running=False, fps_hz=0.0)
        self.update_reference(active=False)
        self.set_field_view_active(True)

    def update_status(self, *, running: bool, fps_hz: float) -> None:
        """Update SCANNING / STANDBY badge and refresh rate."""
        if running:
            rate_text = f" [{fps_hz:.1f} Hz]" if fps_hz > 0.0 else ""
            text = f"● SCANNING{rate_text}"
            style = (
                "color: #00e676; background-color: #002915; border: 1px solid #00e676; "
                "border-radius: 4px; padding: 4px 10px; font-family: monospace; font-size: 14px; font-weight: 900;"
            )
        else:
            text = "■ STANDBY"
            style = (
                "color: #ffb300; background-color: #291e00; border: 1px solid #ffb300; "
                "border-radius: 4px; padding: 4px 10px; font-family: monospace; font-size: 14px; font-weight: 900;"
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
                "border-radius: 4px; padding: 4px 10px; font-family: monospace; font-size: 14px; font-weight: 800;"
            )
        else:
            text = "REF: NONE"
            style = (
                "color: #94a3b8; background-color: #1e293b; border: 1px solid #334155; "
                "border-radius: 4px; padding: 4px 10px; font-family: monospace; font-size: 14px; font-weight: 700;"
            )
        if self.ref_label.text() != text:
            self.ref_label.setText(text)
            self.ref_label.setStyleSheet(style)

    def update_peak(self, peak_depth_m: float | None) -> None:
        """Update strongest reflection peak depth readout."""
        text = f"PEAK: {peak_depth_m:.2f} m" if peak_depth_m is not None else "PEAK: -- m"
        if self.peak_label.text() != text:
            self.peak_label.setText(text)

    def set_field_view_active(self, active: bool) -> None:
        """Style Field View toggle button according to current state."""
        if active:
            self.field_view_button.setText("FIELD VIEW [F11]: ON")
            self.field_view_button.setStyleSheet(
                "QPushButton { color: #0f172a; background-color: #38bdf8; border: 1px solid #7dd3fc; "
                "border-radius: 4px; padding: 4px 12px; font-family: monospace; font-size: 13px; font-weight: 800; }"
                "QPushButton:hover { background-color: #7dd3fc; }"
            )
        else:
            self.field_view_button.setText("FIELD VIEW [F11]: OFF")
            self.field_view_button.setStyleSheet(
                "QPushButton { color: #e2e8f0; background-color: #1e293b; border: 1px solid #475569; "
                "border-radius: 4px; padding: 4px 12px; font-family: monospace; font-size: 13px; font-weight: 700; }"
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
