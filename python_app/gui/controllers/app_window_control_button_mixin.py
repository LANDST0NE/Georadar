"""Mixin wiring 4 physical GPIO control buttons to runtime actions on Raspberry Pi 5.

Both GUI and headless launches construct AppWindow, so attaching the watcher
here makes the physical buttons behave identically in both modes.
Supports 4 physical push-buttons (active-low with internal pull-up and individual GND pins):
- Button 1 (START / STOP toggle): BCM 5  (Pin 29) + GND (Pin 30) -> toggles run/stop state
- Button 2 (REFERENCE):           BCM 13 (Pin 33) + GND (Pin 34) -> captures tmp reference
- Button 3 (DEPTH +):             BCM 21 (Pin 40) + GND (Pin 39) -> increases depth by 0.5 m
- Button 4 (DEPTH -):             BCM 20 (Pin 38) + GND (Pin 25) -> decreases depth by 0.5 m

All actions and widget updates execute strictly on the Qt GUI main thread.
"""

from __future__ import annotations

from python_app.gui.control_button import GpioButtonsWatcher, log_gpio_event


class AppWindowControlButtonMixin:
    """Start and stop a background GPIO buttons watcher bound to runtime actions."""

    def _init_control_button_state(self) -> None:
        """Initialize the watcher handle before the watcher is started."""
        self._control_button_watcher: GpioButtonsWatcher | None = None
        # Re-entrancy guard: ignore presses that arrive while a capture is in progress.
        self._control_button_busy = False

    def _start_control_button_watcher(self) -> None:
        """Initialize and start the 4 physical GPIO buttons watcher."""
        try:
            watcher = GpioButtonsWatcher(parent=self)
            watcher.toggle_start_stop_pressed.connect(self._on_gpio_toggle_start_stop)
            watcher.reference_pressed.connect(self._on_gpio_reference)
            watcher.depth_up_pressed.connect(self._on_gpio_depth_up)
            watcher.depth_down_pressed.connect(self._on_gpio_depth_down)
            watcher.failed.connect(self._on_control_button_failed)
            watcher.start()
        except Exception as exc:  # noqa: BLE001
            self._log_exception("Failed to start GPIO buttons watcher", exc, level="WARN")
            return

        self._control_button_watcher = watcher
        self._log(
            "GPIO 4-button watcher initialized: "
            f"START/STOP=GPIO{watcher.PIN_START_STOP}, REF=GPIO{watcher.PIN_REFERENCE}, "
            f"DEPTH+=GPIO{watcher.PIN_DEPTH_UP}, DEPTH-=GPIO{watcher.PIN_DEPTH_DOWN}"
        )

    def _on_gpio_toggle_start_stop(self) -> None:
        """Toggle pipeline run/stop state from physical button strictly on Qt main thread."""
        is_running = hasattr(self, "_supervisor") and self._supervisor.is_running()
        if is_running:
            log_gpio_event("[GPIO] Кнопка 1 [СТАРТ/СТОП]: Остановка сбора данных")
            self._log("GPIO [СТАРТ/СТОП]: Остановка сбора данных.")
            self._stop_run()
            if hasattr(self, "_show_osd"):
                self._show_osd("■ SCANNING STOPPED", color="#ff5252")
        else:
            log_gpio_event("[GPIO] Кнопка 1 [СТАРТ/СТОП]: Запуск сбора данных")
            self._log("GPIO [СТАРТ/СТОП]: Запуск сбора данных.")
            self._start_run()
            if hasattr(self, "_show_osd"):
                self._show_osd("● SCANNING STARTED", color="#00e676")
        if hasattr(self, "_update_field_hud"):
            self._update_field_hud()

    def _on_gpio_reference(self) -> None:
        """Capture tmp reference from physical button strictly on Qt main thread."""
        log_gpio_event("[GPIO] Кнопка 2 [РЕФЕРЕНС]: Захват временного эталона (tmp reference)")
        self._log("GPIO [РЕФЕРЕНС]: Захват временного эталона (tmp reference).")
        self._capture_tmp_reference()
        if hasattr(self, "_show_osd"):
            self._show_osd("★ REFERENCE CAPTURED", color="#40c4ff")
        if hasattr(self, "_update_field_hud"):
            self._update_field_hud()

    def _on_gpio_depth_up(self) -> None:
        """Increase depth by 0.5 m strictly on Qt main thread."""
        new_depth = self._adjust_depth(0.5)
        log_gpio_event(f"[GPIO] Кнопка 3 [ГЛУБИНА +]: Новая глубина {new_depth:.2f} м")
        self._log(f"GPIO [ГЛУБИНА +]: Увеличение глубины до {new_depth:.2f} м.")
        if hasattr(self, "_show_osd"):
            self._show_osd(f"▲ DEPTH: {new_depth:.1f} m", color="#ffd740")
        if hasattr(self, "_update_field_hud"):
            self._update_field_hud()

    def _on_gpio_depth_down(self) -> None:
        """Decrease depth by 0.5 m strictly on Qt main thread."""
        new_depth = self._adjust_depth(-0.5)
        log_gpio_event(f"[GPIO] Кнопка 4 [ГЛУБИНА -]: Новая глубина {new_depth:.2f} м")
        self._log(f"GPIO [ГЛУБИНА -]: Уменьшение глубины до {new_depth:.2f} м.")
        if hasattr(self, "_show_osd"):
            self._show_osd(f"▼ DEPTH: {new_depth:.1f} m", color="#ffd740")
        if hasattr(self, "_update_field_hud"):
            self._update_field_hud()

    def _adjust_depth(self, delta_m: float) -> float:
        """Synchronously adjust sounding and visual depth by delta_m in [1.0, 50.0] meters."""
        current_depth = 14.0
        if hasattr(self, "_gpr_max_depth_m"):
            current_depth = float(self._gpr_max_depth_m.value())
        elif hasattr(self, "_bscan_max_depth_m"):
            current_depth = float(self._bscan_max_depth_m.value())

        new_depth = max(1.0, min(50.0, round(current_depth + delta_m, 2)))

        # Synchronously update algorithm depth, visible plot depth, and B-scan depth
        if hasattr(self, "_gpr_max_depth_m"):
            self._gpr_max_depth_m.setValue(new_depth)
        if hasattr(self, "_gpr_visible_z_max_m"):
            self._gpr_visible_z_max_m.setValue(new_depth)
        if hasattr(self, "_bscan_max_depth_m"):
            self._bscan_max_depth_m.setValue(new_depth)
        if hasattr(self, "_legacy_gpr_max_depth_m"):
            self._legacy_gpr_max_depth_m.setValue(new_depth)
        if hasattr(self, "_legacy_gpr_visible_z_max_m"):
            self._legacy_gpr_visible_z_max_m.setValue(new_depth)

        return new_depth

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
        for sig in (
            watcher.toggle_start_stop_pressed,
            watcher.reference_pressed,
            watcher.depth_up_pressed,
            watcher.depth_down_pressed,
            watcher.failed,
        ):
            try:
                sig.disconnect()
            except (TypeError, RuntimeError):
                pass
