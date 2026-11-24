"""Physical GPIO buttons watcher for Raspberry Pi 5 using gpiozero.

Watches 3 tactile buttons connected to GND (active-low, internal pull-up):
- START:     GPIO 26 (BCM 26, Physical Pin 37)
- STOP:      GPIO 20 (BCM 20, Physical Pin 38)
- REFERENCE: GPIO 21 (BCM 21, Physical Pin 40)
- GND:       Physical Pin 39 (adjacent common ground)

Button presses emit Qt signals to execute actions on the GUI main thread,
and log messages to console and autostart.log.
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
    """Monitor physical push-buttons on Raspberry Pi 5 using gpiozero."""

    start_pressed = pyqtSignal()
    stop_pressed = pyqtSignal()
    reference_pressed = pyqtSignal()
    failed = pyqtSignal(str)

    # Pin assignment (BCM numbers)
    PIN_START = 26       # BCM 26 -> Physical Pin 37
    PIN_STOP = 20        # BCM 20 -> Physical Pin 38
    PIN_REFERENCE = 21   # BCM 21 -> Physical Pin 40

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._buttons: list[Any] = []
        self._is_active = False

    def start(self) -> None:
        """Initialize gpiozero buttons with pull_up=True and bounce_time=0.2."""
        if self._is_active:
            return

        try:
            from gpiozero import Button
        except (ImportError, Exception) as exc:
            msg = f"gpiozero is not available ({exc}). Physical buttons disabled."
            logger.warning(msg)
            return

        try:
            btn_start = Button(self.PIN_START, pull_up=True, bounce_time=0.2)
            btn_stop = Button(self.PIN_STOP, pull_up=True, bounce_time=0.2)
            btn_ref = Button(self.PIN_REFERENCE, pull_up=True, bounce_time=0.2)

            def _on_start() -> None:
                log_gpio_event("[GPIO] Нажата кнопка СТАРТ")
                self.start_pressed.emit()

            def _on_stop() -> None:
                log_gpio_event("[GPIO] Нажата кнопка СТОП")
                self.stop_pressed.emit()

            def _on_ref() -> None:
                log_gpio_event("[GPIO] Нажата кнопка РЕФЕРЕНС")
                self.reference_pressed.emit()

            btn_start.when_pressed = _on_start
            btn_stop.when_pressed = _on_stop
            btn_ref.when_pressed = _on_ref

            self._buttons = [btn_start, btn_stop, btn_ref]
            self._is_active = True
            log_gpio_event(
                "[GPIO] Сервис физических кнопок успешно запущен (СТАРТ=GPIO26, СТОП=GPIO20, РЕФЕРЕНС=GPIO21)"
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
