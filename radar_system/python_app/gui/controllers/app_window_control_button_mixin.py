"""Mixin wiring a physical GPIO control button to a runtime action.

Both GUI and headless launches construct :class:`AppWindow`, so attaching the
watcher here makes the button behave identically in both modes. The button
reuses the existing "Capture Tmp Reference" flow (stop the pipeline, capture a
fresh tmp reference, then restart the pipeline if it had been running), so no
acquisition logic is duplicated for the hardware trigger.
"""

from __future__ import annotations

from python_app.gui.control_button import ControlButtonWatcher
from python_app.models.run_config_schema import ControlButtonModel


class AppWindowControlButtonMixin:
    """Start and stop a background GPIO button watcher bound to a runtime action."""

    def _init_control_button_state(self) -> None:
        """Initialize the watcher handle before the watcher is started."""
        self._control_button_watcher: ControlButtonWatcher | None = None
        # Re-entrancy guard: ignore presses that arrive while a capture is in progress.
        self._control_button_busy = False

    def _start_control_button_watcher(self) -> None:
        """Open the configured GPIO button line and begin watching for presses.

        Any failure is logged and swallowed: the same build runs on developer
        machines and non-Pi hosts where the GPIO chip is absent, and a missing
        button must never abort startup.
        """
        config = getattr(self._defaults_config, "control_button", None)
        if config is None or not config.enabled:
            return
        if config.pin < 0 or not config.gpio_chip:
            self._log_warning(
                "Control button enabled but gpio_chip/pin are unset; watcher not started."
            )
            return
        if config.action != ControlButtonModel.ACTION_CAPTURE_TMP_REFERENCE:
            self._log_warning(
                f"Control button action '{config.action}' is not supported; watcher not started."
            )
            return

        try:
            watcher = ControlButtonWatcher(
                chip=config.gpio_chip,
                pin=config.pin,
                active_low=config.active_low,
                bias=config.bias,
                debounce_ms=config.debounce_ms,
                parent=self,
            )
            watcher.pressed.connect(self._on_control_button_pressed)
            watcher.failed.connect(self._on_control_button_failed)
            watcher.start()
        except Exception as exc:  # noqa: BLE001
            self._log_exception("Failed to start GPIO control button watcher", exc, level="WARN")
            return

        self._control_button_watcher = watcher
        self._log(
            "GPIO control button watcher started: "
            f"chip={config.gpio_chip}, pin={config.pin}, active_low={config.active_low}, "
            f"debounce_ms={config.debounce_ms}, action={config.action}"
        )

    def _on_control_button_pressed(self) -> None:
        """Run the configured action for a physical press on the Qt main thread.

        Delivered as a queued signal from the watcher thread, so this executes
        on the GUI thread exactly like a click on "Capture Tmp Reference".
        """
        # The shared re-entrancy guard lives in _capture_tmp_reference, so this GPIO
        # trigger and the GUI "Capture Tmp Reference" button are protected by one
        # mechanism (a press during an in-progress capture is ignored there).
        self._log("GPIO control button pressed: capturing tmp reference.")
        self._capture_tmp_reference()

    def _on_control_button_failed(self, message: str) -> None:
        """Log an unrecoverable watcher error reported from the background thread."""
        self._log_warning("GPIO control button watcher stopped", details=message)

    def _stop_control_button_watcher(self) -> None:
        """Stop the watcher and release its GPIO line during shutdown."""
        watcher = getattr(self, "_control_button_watcher", None)
        if watcher is None:
            return
        # Disconnect first so a press queued before teardown cannot run a slot afterwards.
        self._disconnect_control_button_signals(watcher)
        try:
            watcher.stop()
        except Exception as exc:  # noqa: BLE001
            self._log_warning("Error stopping GPIO control button watcher", details=str(exc))
        finally:
            # Disconnect again in case stop() re-emitted, then drop and schedule deletion.
            self._disconnect_control_button_signals(watcher)
            self._control_button_watcher = None
            watcher.deleteLater()

    @staticmethod
    def _disconnect_control_button_signals(watcher: ControlButtonWatcher) -> None:
        """Detach the watcher's signals from their slots, tolerating already-disconnected."""
        for signal in (watcher.pressed, watcher.failed):
            try:
                signal.disconnect()
            except (TypeError, RuntimeError):
                # No connections left (or the C++ object is already gone): nothing to do.
                pass
