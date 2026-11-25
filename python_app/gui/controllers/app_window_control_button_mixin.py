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
            watcher.save_snapshot_held.connect(self._on_gpio_save_snapshot_held)
            watcher.cycle_palette_held.connect(self._on_gpio_cycle_palette_held)
            watcher.toggle_mode_held.connect(self._on_gpio_toggle_mode_held)
            watcher.toggle_field_view_held.connect(self._on_gpio_toggle_field_view_held)
            watcher.failed.connect(self._on_control_button_failed)
            watcher.start()
        except Exception as exc:  # noqa: BLE001
            self._log_exception("Failed to start GPIO buttons watcher", exc, level="WARN")
            return

        self._control_button_watcher = watcher
        self._log(
            "GPIO 4-button watcher initialized (short + hold 0.8s): "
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

    def _on_gpio_save_snapshot_held(self) -> None:
        """Long-press Button 1: save current runtime snapshot."""
        has_data = bool(
            getattr(self, "_raw_history", None)
            or getattr(self, "_pre_history", None)
            or getattr(self, "_result_history", None)
        )
        if not has_data:
            log_gpio_event("[GPIO] Удержание Кнопка 1 [СНАПШОТ]: Нет данных для сохранения")
            if hasattr(self, "_show_osd"):
                self._show_osd("⚠ NO DATA TO SAVE", color="#ffb300")
            return
        log_gpio_event("[GPIO] Удержание Кнопка 1 [СНАПШОТ]: Сохранение снапшота")
        self._log("GPIO [LONG-PRESS 1]: Сохранение снапшота.")
        self._save_snapshot()
        if hasattr(self, "_show_osd"):
            self._show_osd("💾 SNAPSHOT SAVED", color="#38bdf8")

    def _on_gpio_cycle_palette_held(self) -> None:
        """Long-press Button 2: cycle GPR heatmap color palette."""
        if hasattr(self, "_cycle_gpr_palette"):
            palette_name = self._cycle_gpr_palette()
            log_gpio_event(f"[GPIO] Удержание Кнопка 2 [ПАЛИТРА]: {palette_name}")
            self._log(f"GPIO [LONG-PRESS 2]: Палитра -> {palette_name}.")
            if hasattr(self, "_show_osd"):
                self._show_osd(f"🎨 PALETTE: {palette_name}", color="#c084fc")

    def _on_gpio_toggle_mode_held(self) -> None:
        """Long-press Button 3: toggle processing mode between GPR and B-Scan."""
        if hasattr(self, "_processing_mode"):
            current = self._processing_mode.currentText()
            target = "bscan" if current != "bscan" else "gpr"
            idx = self._processing_mode.findText(target)
            if idx >= 0:
                self._processing_mode.setCurrentIndex(idx)
                log_gpio_event(f"[GPIO] Удержание Кнопка 3 [РЕЖИМ]: Переключено на {target.upper()}")
                self._log(f"GPIO [LONG-PRESS 3]: Режим -> {target.upper()}.")
                if hasattr(self, "_show_osd"):
                    self._show_osd(f"📡 MODE: {target.upper()}", color="#38bdf8")

    def _on_gpio_toggle_field_view_held(self) -> None:
        """Long-press Button 4: toggle Field View (clean screen vs engineering panel)."""
        if hasattr(self, "_toggle_field_view"):
            self._toggle_field_view()
            field_on = not self._settings_panel.isVisible()
            state_str = "ON" if field_on else "OFF"
            log_gpio_event(f"[GPIO] Удержание Кнопка 4 [FIELD VIEW]: {state_str}")
            self._log(f"GPIO [LONG-PRESS 4]: Field View -> {state_str}.")
            if hasattr(self, "_show_osd"):
                self._show_osd(f"🖥 FIELD VIEW: {state_str}", color="#94a3b8")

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
            watcher.save_snapshot_held,
            watcher.cycle_palette_held,
            watcher.toggle_mode_held,
            watcher.toggle_field_view_held,
            watcher.failed,
        ):
            try:
                sig.disconnect()
            except (TypeError, RuntimeError):
                pass
