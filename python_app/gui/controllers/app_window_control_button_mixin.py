"""Mixin wiring 3 physical GPIO control buttons to runtime actions on Raspberry Pi 5.

Supports 3 physical push-buttons (active-low with internal pull-up and dedicated GND pins):
- Button 1 (GPIO 5, Pin 29 + GND Pin 30):
  * Short (< 0.8s): Start / Stop scanning
  * Long  (>= 0.8s): Capture Reference
- Button 2 (GPIO 13, Pin 33 + GND Pin 34):
  * Short (< 0.8s): Depth +0.5 m
  * Long  (>= 0.8s): Save Snapshot
- Button 3 (GPIO 21, Pin 40 + GND Pin 39):
  * Short (< 0.8s): Depth -0.5 m
  * Long  (>= 0.8s): Toggle Field View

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
        """Initialize and start the 3 physical GPIO buttons watcher."""
        try:
            watcher = GpioButtonsWatcher(parent=self)
            watcher.toggle_start_stop_pressed.connect(self._on_gpio_toggle_start_stop)
            watcher.reference_held.connect(self._on_gpio_reference_held)
            watcher.depth_up_pressed.connect(self._on_gpio_depth_up)
            watcher.save_snapshot_held.connect(self._on_gpio_save_snapshot_held)
            watcher.depth_down_pressed.connect(self._on_gpio_depth_down)
            watcher.toggle_field_view_held.connect(self._on_gpio_toggle_field_view_held)
            watcher.failed.connect(self._on_control_button_failed)
            watcher.start()
        except Exception as exc:  # noqa: BLE001
            self._log_exception("Failed to start GPIO buttons watcher", exc, level="WARN")
            return

        self._control_button_watcher = watcher
        self._log(
            "GPIO 3-button watcher initialized (short + hold 0.8s): "
            f"BTN1=GPIO{watcher.PIN_BTN1}, BTN2=GPIO{watcher.PIN_BTN2}, BTN3=GPIO{watcher.PIN_BTN3}"
        )

    def _on_gpio_toggle_start_stop(self) -> None:
        """Short-press Button 1: toggle pipeline run/stop state strictly on Qt main thread."""
        is_running = hasattr(self, "_supervisor") and self._supervisor.is_running()
        if is_running:
            log_gpio_event("[GPIO] Кнопка 1 [СТАРТ/СТОП]: Остановка сканирования")
            self._log("GPIO [СТАРТ/СТОП]: Остановка сканирования.")
            self._stop_run()
            if hasattr(self, "_show_osd"):
                self._show_osd("■ STOPPED", color="#ff5252")
        else:
            log_gpio_event("[GPIO] Кнопка 1 [СТАРТ/СТОП]: Запуск сканирования")
            self._log("GPIO [СТАРТ/СТОП]: Запуск сканирования.")
            self._start_run()
            if hasattr(self, "_show_osd"):
                self._show_osd("● SCANNING", color="#00e676")
        if hasattr(self, "_update_field_hud"):
            self._update_field_hud()

    def _on_gpio_reference_held(self) -> None:
        """Long-press Button 1: capture tmp reference strictly on Qt main thread."""
        log_gpio_event("[GPIO] Удержание Кнопка 1 [РЕФЕРЕНС]: Захват временного эталона")
        self._log("GPIO [LONG-PRESS 1]: Захват временного эталона (tmp reference).")
        self._capture_tmp_reference()
        if hasattr(self, "_show_osd"):
            self._show_osd("★ REFERENCE CAPTURED", color="#40c4ff")
        if hasattr(self, "_update_field_hud"):
            self._update_field_hud()

    def _on_gpio_depth_up(self) -> None:
        """Short-press Button 2: increase B-Scan + A-Scan depth by 0.5 m."""
        new_depth = self._adjust_depth(0.5)
        log_gpio_event(f"[GPIO] Кнопка 2 [ГЛУБИНА +]: Новая глубина {new_depth:.1f} м")
        self._log(f"GPIO [ГЛУБИНА +]: Новая глубина {new_depth:.1f} м.")
        if hasattr(self, "_show_osd"):
            self._show_osd(f"▲ DEPTH: {new_depth:.1f} m", color="#ffd740")
        if hasattr(self, "_update_field_hud"):
            self._update_field_hud()

    def _on_gpio_save_snapshot_held(self) -> None:
        """Long-press Button 2: save runtime snapshot with unique timestamp name."""
        has_data = bool(
            getattr(self, "_raw_history", None)
            or getattr(self, "_pre_history", None)
            or getattr(self, "_result_history", None)
        )
        if not has_data:
            log_gpio_event("[GPIO] Удержание Кнопка 2 [СНАПШОТ]: Нет данных для сохранения")
            if hasattr(self, "_show_osd"):
                self._show_osd("⚠ NO DATA TO SAVE", color="#ffb300")
            return
        saved_name = self._save_snapshot()
        if saved_name:
            log_gpio_event(f"[GPIO] Удержание Кнопка 2 [СНАПШОТ]: Сохранено -> {saved_name}")
            self._log(f"GPIO [LONG-PRESS 2]: Снапшот сохранён -> {saved_name}.")
            if hasattr(self, "_show_osd"):
                self._show_osd(f"💾 SAVED: {saved_name}", color="#38bdf8")

    def _on_gpio_depth_down(self) -> None:
        """Short-press Button 3: decrease B-Scan + A-Scan depth by 0.5 m."""
        new_depth = self._adjust_depth(-0.5)
        log_gpio_event(f"[GPIO] Кнопка 3 [ГЛУБИНА -]: Новая глубина {new_depth:.1f} м")
        self._log(f"GPIO [ГЛУБИНА -]: Новая глубина {new_depth:.1f} м.")
        if hasattr(self, "_show_osd"):
            self._show_osd(f"▼ DEPTH: {new_depth:.1f} m", color="#ffd740")
        if hasattr(self, "_update_field_hud"):
            self._update_field_hud()

    def _on_gpio_toggle_field_view_held(self) -> None:
        """Long-press Button 3: toggle Field View (show/hide right settings panel)."""
        if hasattr(self, "_toggle_field_view"):
            self._toggle_field_view()
            field_on = not self._settings_panel.isVisible()
            state_str = "ON" if field_on else "OFF"
            log_gpio_event(f"[GPIO] Удержание Кнопка 3 [FIELD VIEW]: {state_str}")
            self._log(f"GPIO [LONG-PRESS 3]: Field View -> {state_str}.")
            if hasattr(self, "_show_osd"):
                self._show_osd(f"🖥 FIELD VIEW: {state_str}", color="#94a3b8")

    def _adjust_depth(self, delta_m: float) -> float:
        """Synchronously adjust B-Scan and Live A-Scan depth in [0.5, 20.0] meters."""
        current_depth = 3.0
        if hasattr(self, "_bscan_max_depth_m"):
            current_depth = float(self._bscan_max_depth_m.value())

        new_depth = max(0.5, min(20.0, round(current_depth + delta_m, 1)))

        if hasattr(self, "_bscan_max_depth_m"):
            self._bscan_max_depth_m.setValue(new_depth)
        if hasattr(self, "_apply_bscan_depth_range"):
            self._apply_bscan_depth_range(new_depth)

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
            watcher.reference_held,
            watcher.depth_up_pressed,
            watcher.save_snapshot_held,
            watcher.depth_down_pressed,
            watcher.toggle_field_view_held,
            watcher.failed,
        ):
            try:
                sig.disconnect()
            except (TypeError, RuntimeError):
                pass
