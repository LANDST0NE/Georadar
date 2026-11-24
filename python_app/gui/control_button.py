"""Physical GPIO buttons watcher for Raspberry Pi 5 using gpiozero.

Watches 4 tactile buttons connected to dedicated GND pins (active-low, internal pull-up):
- Button 1 (START / STOP toggle): BCM 5  (Physical Pin 29) + GND (Physical Pin 30)
- Button 2 (REFERENCE):           BCM 13 (Physical Pin 33) + GND (Physical Pin 34)
- Button 3 (DEPTH +):             BCM 21 (Physical Pin 40) + GND (Physical Pin 39)
- Button 4 (DEPTH -):             BCM 20 (Physical Pin 38) + GND (Physical Pin 25)

Button presses emit Qt signals to execute actions strictly on the GUI main thread.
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
    """Monitor 4 physical push-buttons on Raspberry Pi 5 using gpiozero."""

    toggle_start_stop_pressed = pyqtSignal()
    reference_pressed = pyqtSignal()
    depth_up_pressed = pyqtSignal()
    depth_down_pressed = pyqtSignal()
    failed = pyqtSignal(str)

    # Pin assignment (BCM numbers):
    PIN_START_STOP = 5   # BCM 5  -> Pin 29 (GND Pin 30)
    PIN_REFERENCE = 13   # BCM 13 -> Pin 33 (GND Pin 34)
    PIN_DEPTH_UP = 21    # BCM 21 -> Pin 40 (GND Pin 39)
    PIN_DEPTH_DOWN = 20  # BCM 20 -> Pin 38 (GND Pin 25)

    # Debounce time: 30 ms (0.03 s) for fast response without contact chatter
    BOUNCE_TIME_S = 0.03

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._buttons: list[Any] = []
        self._is_active = False

    def start(self) -> None:
        """Initialize gpiozero buttons with pull_up=True and bounce_time=0.03."""
        if self._is_active:
            return

        try:
            from gpiozero import Button
        except (ImportError, Exception) as exc:
            msg = f"gpiozero is not available ({exc}). Physical GPIO buttons disabled."
            logger.warning(msg)
            return

        try:
            btn_start_stop = Button(self.PIN_START_STOP, pull_up=True, bounce_time=self.BOUNCE_TIME_S)
            btn_ref = Button(self.PIN_REFERENCE, pull_up=True, bounce_time=self.BOUNCE_TIME_S)
            btn_depth_up = Button(self.PIN_DEPTH_UP, pull_up=True, bounce_time=self.BOUNCE_TIME_S)
            btn_depth_down = Button(self.PIN_DEPTH_DOWN, pull_up=True, bounce_time=self.BOUNCE_TIME_S)

            btn_start_stop.when_pressed = self.toggle_start_stop_pressed.emit
            btn_ref.when_pressed = self.reference_pressed.emit
            btn_depth_up.when_pressed = self.depth_up_pressed.emit
            btn_depth_down.when_pressed = self.depth_down_pressed.emit

            self._buttons = [btn_start_stop, btn_ref, btn_depth_up, btn_depth_down]
            self._is_active = True
            log_gpio_event(
                "[GPIO] Сервис 4 физических кнопок успешно запущен: "
                "СТАРТ/СТОП=GPIO5, РЕФЕРЕНС=GPIO13, ГЛУБИНА+=GPIO21, ГЛУБИНА-=GPIO20 "
                f"(задержка дребезга {int(self.BOUNCE_TIME_S * 1000)} мс)"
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
