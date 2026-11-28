"""Physical GPIO buttons watcher for Raspberry Pi 5 using gpiozero.

Watches 3 tactile buttons connected to dedicated GND pins (active-low, internal pull-up):
- Button 1: BCM 5  (Physical Pin 29) + GND (Physical Pin 30)
  * Short (< 0.8s): Start / Stop scanning
  * Long  (>= 0.8s): Capture Reference
- Button 2: BCM 13 (Physical Pin 33) + GND (Physical Pin 34)
  * Short (< 0.8s): Depth +0.5 m
  * Long  (>= 0.8s): Save Snapshot
- Button 3: BCM 21 (Physical Pin 40) + GND (Physical Pin 39)
  * Short (< 0.8s): Depth -0.5 m
  * Long  (>= 0.8s): Toggle Field View

(GPIO 20 is disabled and unused.)

Button events emit Qt signals to execute actions strictly on the GUI main thread.
All events are logged to the console and /home/callisto/Documents/radar_system/autostart.log.
"""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, pyqtSignal

logger = logging.getLogger(__name__)

AUTOSTART_LOG_PATH = Path("/home/callisto/Documents/radar_system/autostart.log")


def log_gpio_event(message: str) -> None:
    """Print to console and append to autostart.log with timestamp."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    formatted = f"[{timestamp}] {message}"
    print(formatted, flush=True)
    try:
        if AUTOSTART_LOG_PATH.parent.exists():
            with open(AUTOSTART_LOG_PATH, "a", encoding="utf-8") as handle:
                handle.write(formatted + "\n")
    except Exception:
        pass


class GpioButtonsWatcher(QObject):
    """Monitor 3 physical push-buttons on Raspberry Pi 5 using gpiozero."""

    # Short-press signals
    toggle_start_stop_pressed = pyqtSignal()
    depth_up_pressed = pyqtSignal()
    depth_down_pressed = pyqtSignal()

    # Long-press signals (hold_time = 0.8 s)
    reference_held = pyqtSignal()
    save_snapshot_held = pyqtSignal()
    toggle_field_view_held = pyqtSignal()

    failed = pyqtSignal(str)

    # Pin assignment (BCM numbers — 3 buttons only, GPIO 20 unused):
    PIN_BTN1 = 5   # BCM 5  -> Pin 29 (GND Pin 30): Short=Start/Stop, Long=Reference
    PIN_BTN2 = 13  # BCM 13 -> Pin 33 (GND Pin 34): Short=Depth+,     Long=Save Snapshot
    PIN_BTN3 = 21  # BCM 21 -> Pin 40 (GND Pin 39): Short=Depth-,     Long=Field View

    # Debounce time: 30 ms (0.03 s)
    BOUNCE_TIME_S = 0.03
    # Long-press threshold: 800 ms (0.8 s)
    HOLD_TIME_S = 0.8

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._buttons: list[Any] = []
        self._is_active = False

    @staticmethod
    def _bind_short_and_long(button: Any, short_signal: Any, held_signal: Any) -> None:
        """Bind short-press on release (only if not held) and long-press on hold."""
        state = {"was_held": False}

        def _on_pressed() -> None:
            state["was_held"] = False

        def _on_held() -> None:
            state["was_held"] = True
            held_signal.emit()

        def _on_released() -> None:
            if not state["was_held"]:
                short_signal.emit()

        button.when_pressed = _on_pressed
        button.when_held = _on_held
        button.when_released = _on_released

    def start(self) -> None:
        """Initialize 3 gpiozero buttons with pull_up=True, bounce_time=0.03, hold_time=0.8."""
        if self._is_active:
            return

        try:
            from gpiozero import Button
        except (ImportError, Exception) as exc:
            msg = f"gpiozero is not available ({exc}). Physical GPIO buttons disabled."
            logger.warning(msg)
            return

        try:
            btn1 = Button(self.PIN_BTN1, pull_up=True, bounce_time=self.BOUNCE_TIME_S, hold_time=self.HOLD_TIME_S)
            btn2 = Button(self.PIN_BTN2, pull_up=True, bounce_time=self.BOUNCE_TIME_S, hold_time=self.HOLD_TIME_S)
            btn3 = Button(self.PIN_BTN3, pull_up=True, bounce_time=self.BOUNCE_TIME_S, hold_time=self.HOLD_TIME_S)

            self._bind_short_and_long(btn1, self.toggle_start_stop_pressed, self.reference_held)
            self._bind_short_and_long(btn2, self.depth_up_pressed, self.save_snapshot_held)
            self._bind_short_and_long(btn3, self.depth_down_pressed, self.toggle_field_view_held)

            self._buttons = [btn1, btn2, btn3]
            self._is_active = True
            log_gpio_event(
                "[GPIO] Сервис 3 физических кнопок запущен (Short + Long-Press 0.8s): "
                f"BTN1=GPIO{self.PIN_BTN1}, BTN2=GPIO{self.PIN_BTN2}, BTN3=GPIO{self.PIN_BTN3} "
                f"(bounce={int(self.BOUNCE_TIME_S * 1000)} мс)"
            )
        except Exception as exc:
            self._is_active = False
            msg = f"Failed to initialize gpiozero buttons: {exc}"
            logger.warning(msg)
            self.failed.emit(msg)
            self.stop()

    def stop(self) -> None:
        """Release GPIO button pins."""
        self._is_active = False
        for btn in self._buttons:
            try:
                btn.close()
            except Exception:
                pass
        self._buttons.clear()


# Backward-compatible alias
ControlButtonWatcher = GpioButtonsWatcher
