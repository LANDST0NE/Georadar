"""Mixin wiring physical GPIO control buttons to runtime actions on Raspberry Pi 5.

Both GUI and headless launches construct AppWindow, so attaching the watcher
here makes the physical buttons behave identically in both modes.
Supports 3 physical push-buttons (active-low with internal pull-up):
- START: calls self._start_run()
- STOP: calls self._stop_run()
- REFERENCE: calls self._capture_tmp_reference()
"""

from __future__ import annotations

from python_app.gui.control_button import GpioButtonsWatcher


class AppWindowControlButtonMixin:
    """Start and stop a background GPIO buttons watcher bound to runtime actions."""

    def _init_control_button_state(self) -> None:
        """Initialize the watcher handle before the watcher is started."""
        self._control_button_watcher: GpioButtonsWatcher | None = None
        # Re-entrancy guard: ignore presses that arrive while a capture is in progress.
        self._control_button_busy = False

    def _start_control_button_watcher(self) -> None:
        """Initialize and start the physical GPIO buttons watcher."""
        try:
            watcher = GpioButtonsWatcher(parent=self)
            watcher.start_pressed.connect(self._on_gpio_start_pressed)
            watcher.stop_pressed.connect(self._on_gpio_stop_pressed)
            watcher.reference_pressed.connect(self._on_gpio_reference_pressed)
            watcher.failed.connect(self._on_control_button_failed)
            watcher.start()
        except Exception as exc:  # noqa: BLE001
            self._log_exception("Failed to start GPIO buttons watcher", exc, level="WARN")
            return

        self._control_button_watcher = watcher
        self._log(
            "GPIO buttons watcher initialized: "
            f"START=GPIO{watcher.PIN_START}, STOP=GPIO{watcher.PIN_STOP}, REF=GPIO{watcher.PIN_REFERENCE}"
        )

    def _on_gpio_start_pressed(self) -> None:
        """Handle physical START button press on the Qt main thread."""
        if hasattr(self, "_supervisor") and self._supervisor.is_running():
            self._log("GPIO [СТАРТ]: Сбор данных уже активен, повторный запуск пропущен.")
            return
        self._log("GPIO [СТАРТ]: Запуск сбора данных.")
        self._start_run()

    def _on_gpio_stop_pressed(self) -> None:
        """Handle physical STOP button press on the Qt main thread."""
        if hasattr(self, "_supervisor") and not self._supervisor.is_running():
            self._log("GPIO [СТОП]: Сбор данных уже остановлен, действие пропущено.")
            return
        self._log("GPIO [СТОП]: Остановка сбора данных.")
        self._stop_run()

    def _on_gpio_reference_pressed(self) -> None:
        """Handle physical REFERENCE button press on the Qt main thread."""
        self._log("GPIO [РЕФЕРЕНС]: Захват временного эталона (tmp reference).")
        self._capture_tmp_reference()

    def _on_control_button_failed(self, message: str) -> None:
        """Log an unrecoverable watcher error reported from the background thread."""
        self._log_warning("GPIO buttons watcher error", details=message)

    def _stop_control_button_watcher(self) -> None:
        """Stop the watcher and release GPIO pins during shutdown."""
        watcher = getattr(self, "_control_button_watcher", None)
        if watcher is None:
            return
        self._disconnect_control_button_signals(watcher)
        try:
            watcher.stop()
        except Exception as exc:  # noqa: BLE001
            self._log_warning("Error stopping GPIO buttons watcher", details=str(exc))
        finally:
            self._disconnect_control_button_signals(watcher)
            self._control_button_watcher = None
            watcher.deleteLater()

    @staticmethod
    def _disconnect_control_button_signals(watcher: GpioButtonsWatcher) -> None:
        """Detach the watcher's signals from their slots."""
        for sig in (watcher.start_pressed, watcher.stop_pressed, watcher.reference_pressed, watcher.failed):
            try:
                sig.disconnect()
            except (TypeError, RuntimeError):
                pass
