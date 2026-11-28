"""Live-processing bindings and runtime reactions for the main window."""

from __future__ import annotations

from PyQt6.QtCore import QSignalBlocker
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
)

from python_app.gui.runtime.constraints import validate_processing_mode_constraints
from python_app.orchestration.live_processing_config import ProcessingLiveConfig

_GPR_MODES = ("gpr", "legacy_gpr")


def _is_legacy_gpr(window) -> bool:
    return window._processing_mode.currentText() == "legacy_gpr"


def _attr(name: str):
    """Widget getter for a field backed by a single fixed widget."""
    return lambda window: getattr(window, name)


def _dual(gpr_attr: str, legacy_attr: str):
    """Widget getter for a gpr_* field with separate gpr / legacy_gpr widgets."""
    return lambda window: getattr(window, legacy_attr if _is_legacy_gpr(window) else gpr_attr)


# The ONE authoritative field <-> widget map (inverse of `_live_processing_config`),
# plus each field's display group and the processor mode(s) it applies to. Everything
# else the web form needs — input type, combobox options, numeric ranges, the current
# value, the enabled state — is read live FROM these widgets by `_build_web_settings_schema`,
# so the web hardcodes none of it and always mirrors the desktop. `modes=None` => all modes.
# Entries: (field, group, modes, widget_getter).
_WEB_LIVE_SCHEMA = [
    ("processor_mode", "Processor", None, _attr("_processing_mode")),
    ("pass_through_fixed_y_enabled", "Pass-through", ("pass_through",), _attr("_pass_through_fixed_y_enabled")),
    ("pass_through_y_min_db", "Pass-through", ("pass_through",), _attr("_pass_through_y_min_db")),
    ("pass_through_y_max_db", "Pass-through", ("pass_through",), _attr("_pass_through_y_max_db")),
    ("bscan_axis", "B-scan", ("bscan",), _attr("_bscan_axis")),
    ("bscan_cut_m", "B-scan", ("bscan",), _attr("_bscan_cut_m")),
    ("bscan_max_depth_m", "B-scan", ("bscan",), _attr("_bscan_max_depth_m")),
    ("bscan_gain", "B-scan", ("bscan",), _attr("_bscan_gain")),
    ("bscan_start_freq_mhz", "B-scan", ("bscan",), _attr("_bscan_start_freq_mhz")),
    ("bscan_stop_freq_mhz", "B-scan", ("bscan",), _attr("_bscan_stop_freq_mhz")),
    ("legacy_gpr_mode", "Mode", ("legacy_gpr",), _attr("_legacy_gpr_config_mode")),
    ("gpr_input_positions", "Geometry & depth", _GPR_MODES, _dual("_gpr_input_positions_input", "_legacy_gpr_input_positions_input")),
    ("gpr_output_positions", "Geometry & depth", _GPR_MODES, _dual("_gpr_output_positions_input", "_legacy_gpr_output_positions_input")),
    ("gpr_min_depth_m", "Geometry & depth", _GPR_MODES, _dual("_gpr_min_depth_m", "_legacy_gpr_min_depth_m")),
    ("gpr_max_depth_m", "Geometry & depth", _GPR_MODES, _dual("_gpr_max_depth_m", "_legacy_gpr_max_depth_m")),
    ("gpr_start_freq_mhz", "Geometry & depth", _GPR_MODES, _dual("_gpr_start_freq_mhz", "_legacy_gpr_start_freq_mhz")),
    ("gpr_stop_freq_mhz", "Geometry & depth", _GPR_MODES, _dual("_gpr_stop_freq_mhz", "_legacy_gpr_stop_freq_mhz")),
    ("gpr_imaging_plane_y_m", "Geometry & depth", ("gpr",), _attr("_gpr_imaging_plane_y_m")),
    ("gpr_range_comp_power", "Imaging", ("gpr",), _attr("_gpr_range_comp_power")),
    ("gpr_score_mode", "Imaging", ("gpr",), _attr("_gpr_score_mode")),
    ("gpr_background_subtract_enabled", "Imaging", _GPR_MODES, _dual("_gpr_background_subtract_enabled", "_legacy_gpr_background_subtract_enabled")),
    ("gpr_background_mean_count", "Imaging", _GPR_MODES, _dual("_gpr_background_mean_count", "_legacy_gpr_background_mean_count")),
    ("gpr_remove_sidelobe_objects_enabled", "Imaging", ("gpr",), _attr("_gpr_remove_sidelobe_objects_enabled")),
    ("gpr_object_min_frac", "Detection", ("gpr",), _attr("_gpr_object_min_frac")),
    ("gpr_max_detected_objects_to_draw", "Detection", ("gpr",), _attr("_gpr_max_detected_objects_to_draw")),
    ("gpr_draw_top_m_objects", "Detection", ("gpr",), _attr("_gpr_draw_top_m_objects")),
    ("gpr_object_approach_min_frames", "Detection", ("gpr",), _attr("_gpr_object_approach_min_frames")),
    ("gpr_comp_power", "Detection", ("legacy_gpr",), _attr("_legacy_gpr_comp_power")),
    ("gpr_snr_thresh", "Detection", ("legacy_gpr",), _attr("_legacy_gpr_snr_thresh")),
    ("gpr_snr_comp_max", "Detection", ("legacy_gpr",), _attr("_legacy_gpr_snr_comp_max")),
    ("legacy_gpr_min_visible_pair_count", "Detection", ("legacy_gpr",), _attr("_legacy_gpr_min_visible_pair_count")),
    ("gpr_visible_x_min_m", "Visible window", _GPR_MODES, _dual("_gpr_visible_x_min_m", "_legacy_gpr_visible_x_min_m")),
    ("gpr_visible_x_max_m", "Visible window", _GPR_MODES, _dual("_gpr_visible_x_max_m", "_legacy_gpr_visible_x_max_m")),
    ("gpr_visible_z_min_m", "Visible window", _GPR_MODES, _dual("_gpr_visible_z_min_m", "_legacy_gpr_visible_z_min_m")),
    ("gpr_visible_z_max_m", "Visible window", _GPR_MODES, _dual("_gpr_visible_z_max_m", "_legacy_gpr_visible_z_max_m")),
    ("gpr_motion_mode", "Motion", ("gpr",), _attr("_gpr_motion_mode")),
    ("gpr_look_angle_deg", "Motion", _GPR_MODES, _dual("_gpr_look_angle_deg", "_legacy_gpr_look_angle_deg")),
    ("gpr_direction_sign", "Motion", ("gpr",), _attr("_gpr_direction_sign")),
    ("gpr_apply_freq_phase_correction", "Motion", ("legacy_gpr",), _attr("_legacy_gpr_apply_freq_phase_correction")),
    ("gpr_reference_mode", "Motion", ("legacy_gpr",), _attr("_legacy_gpr_reference_mode")),
    ("ignore_socket_speed", "Motion", _GPR_MODES, _dual("_gpr_ignore_socket_speed_enabled", "_legacy_gpr_ignore_socket_speed_enabled")),
    ("gpr_speed_m_s", "Motion", _GPR_MODES, _dual("_gpr_speed_m_s", "_legacy_gpr_speed_m_s")),
]
_WEB_LIVE_GETTERS = {field: getter for field, _group, _modes, getter in _WEB_LIVE_SCHEMA}

# ProcessingLiveConfig fields that are NOT backed by a settings widget and are set
# directly in `_live_processing_config`: the fixed acquisition channels, the runtime
# command fields, and a constant default. Together with the schema's fields these must
# cover every config field (guarded by a unit test), so the desktop config and the web
# form can never drift apart.
_NON_WIDGET_LIVE_FIELDS = frozenset({
    "pass_through_channel",
    "bscan_channel",
    "reprocess_current_result",
    "history_command",
    "history_command_seq",
})

# Display toggles: GUI-only rendering choices (kept in the GUI profile, not the live
# config). They apply immediately through the same redraw as a live edit but write
# nothing to processing_live.json.
_WEB_DISPLAY_SCHEMA = [
    ("render_mode", "Display", _GPR_MODES, _dual("_gpr_render_mode", "_legacy_gpr_render_mode")),
    ("subtract_mean_ascan", "Display", ("bscan",), _attr("_bscan_subtract_mean_ascan")),
    ("combo_filter", "Display", ("pass_through",), _attr("_pass_through_combo_filter_input")),
]

# Stable run_config fields (GPR medium and antenna geometry). They live in run_config and
# take effect only when the pipeline (re)starts — not hot-reloaded — so the web marks them
# "applies on Start" and editing them just updates the widget for the next start.
_WEB_STABLE_SCHEMA = [
    # Coherent BP fixes the medium to eps_r = 1 (Horns_motion_3libre.py), so relative
    # permittivity is a legacy-GPR-only knob; BP ignores it.
    ("relative_permittivity", "Geometry & medium", ("legacy_gpr",), _attr("_gpr_relative_permittivity")),
    ("tx_geometry", "Geometry & medium", _GPR_MODES, _attr("_gpr_tx_geometry_input")),
    ("rx_geometry", "Geometry & medium", _GPR_MODES, _attr("_gpr_rx_geometry_input")),
]

# Every field the web form renders and may write back, across all three categories.
_WEB_FORM_GETTERS = {
    field: getter
    for source in (_WEB_LIVE_SCHEMA, _WEB_DISPLAY_SCHEMA, _WEB_STABLE_SCHEMA)
    for field, _group, _modes, getter in source
}


def web_apply_field_names() -> frozenset[str]:
    """Return the field names a web client may apply (form fields plus runtime commands)."""
    return frozenset(_WEB_FORM_GETTERS) | {"history_command"}


def _web_field_schema(field: str, group: str, widget) -> dict | None:
    """Describe one widget for the web form (type, options/range, value, enabled)."""
    base = {"name": field, "group": group, "enabled": bool(widget.isEnabled())}
    if isinstance(widget, QComboBox):
        return {**base, "kind": "select", "value": widget.currentText(),
                "options": [widget.itemText(i) for i in range(widget.count())]}
    if isinstance(widget, QCheckBox):
        return {**base, "kind": "bool", "value": bool(widget.isChecked())}
    if isinstance(widget, QSpinBox):
        return {**base, "kind": "int", "value": int(widget.value()),
                "min": int(widget.minimum()), "max": int(widget.maximum()), "step": int(widget.singleStep())}
    if isinstance(widget, QDoubleSpinBox):
        return {**base, "kind": "float", "value": float(widget.value()),
                "min": float(widget.minimum()), "max": float(widget.maximum()),
                "step": float(widget.singleStep()), "decimals": int(widget.decimals())}
    if isinstance(widget, QPlainTextEdit):
        return {**base, "kind": "textarea", "value": widget.toPlainText()}
    if isinstance(widget, QLineEdit):
        return {**base, "kind": "text", "value": widget.text()}
    return None


def _read_live_widget_value(widget):
    """Return a widget's current value for the live config, by widget type.

    Shares the same type dispatch as the web schema/setter, so the desktop config
    build and the browser form read every widget identically.
    """
    if isinstance(widget, QComboBox):
        return widget.currentText()
    if isinstance(widget, QCheckBox):
        return bool(widget.isChecked())
    if isinstance(widget, QSpinBox):
        return int(widget.value())
    if isinstance(widget, QDoubleSpinBox):
        return float(widget.value())
    if isinstance(widget, QLineEdit):
        return widget.text()
    raise TypeError(f"Unsupported live-settings widget: {type(widget).__name__}")


def _build_web_settings_schema(window) -> list[dict]:
    """Build the settings schema for the active mode straight from the Qt widgets.

    Covers all three widget categories — live settings, GUI display toggles, and stable
    run_config fields — so the web form shows exactly what the desktop processing panel
    does. Stable fields are tagged ``applies_on_start`` (they take effect on the next run).
    """
    mode = window._processing_mode.currentText()
    schema: list[dict] = []
    for source, extra in (
        (_WEB_LIVE_SCHEMA, {}),
        (_WEB_DISPLAY_SCHEMA, {}),
        (_WEB_STABLE_SCHEMA, {"applies_on_start": True}),
    ):
        for field, group, modes, getter in source:
            if modes is not None and mode not in modes:
                continue
            entry = _web_field_schema(field, group, getter(window))
            if entry is not None:
                schema.append({**entry, **extra})
    return schema


def _set_web_live_field(window, field: str, value) -> None:
    """Write one web value into the desktop widget that feeds ``field`` (any category)."""
    getter = _WEB_FORM_GETTERS.get(field)
    if getter is None:
        return
    widget = getter(window)
    if isinstance(widget, QComboBox):
        window._set_combo_current_text(widget, str(value))
    elif isinstance(widget, QCheckBox):
        widget.setChecked(bool(value))
    elif isinstance(widget, QSpinBox):
        widget.setValue(int(float(value)))
    elif isinstance(widget, QDoubleSpinBox):
        widget.setValue(float(value))
    elif isinstance(widget, QPlainTextEdit):
        widget.setPlainText(str(value))
    elif isinstance(widget, QLineEdit):
        widget.setText(",".join(str(int(v)) for v in value) if isinstance(value, list) else str(value))


class AppWindowLiveProcessingMixin:
    """Handle live processing updates, redraws, and locator republishing."""

    @staticmethod
    def _is_gpr_processing_mode(mode: str) -> bool:
        """Return whether a mode uses GPR result payloads and plot surface."""
        return mode in {"gpr", "legacy_gpr"}

    def _validate_processing_mode_selection(self, mode: str) -> None:
        """Validate requested processing mode against current stable/live GUI state."""
        validate_processing_mode_constraints(
            mode,
            self._build_config(),
            self._live_processing_config(),
        )

    def _live_processing_config(
        self,
        *,
        history_command: str = "none",
        reprocess_current_result: bool = True,
    ) -> ProcessingLiveConfig:
        """Build the live processing config from the current processing widgets.

        Widget-backed fields are read through the single ``_WEB_LIVE_SCHEMA`` map — the
        same source the embedded web form uses — so the desktop config and the browser
        form can never expose different settings. The few fields that need
        post-processing (position lists, the ordered pass-through Y range, the
        normalized visible window) or are not widget-backed (the fixed acquisition
        channels, the history command, the reprocess flag) are applied explicitly here.
        """
        self._sync_bscan_frequency_limits_with_radar()
        self._sync_gpr_frequency_limits_with_radar()

        values = {
            field: _read_live_widget_value(getter(self))
            for field, _group, _modes, getter in _WEB_LIVE_SCHEMA
        }

        # Switch-position CSV text -> integer lists.
        values["gpr_input_positions"] = self._parse_csv_int_list(values["gpr_input_positions"])
        values["gpr_output_positions"] = self._parse_csv_int_list(values["gpr_output_positions"])
        # Order-normalize the pass-through Y range so a reversed entry still works.
        y_min_db, y_max_db = values["pass_through_y_min_db"], values["pass_through_y_max_db"]
        values["pass_through_y_min_db"] = min(y_min_db, y_max_db)
        values["pass_through_y_max_db"] = max(y_min_db, y_max_db)
        # Visible window: ordered with a non-zero span, for the active mode's widgets.
        (
            values["gpr_visible_x_min_m"],
            values["gpr_visible_x_max_m"],
            values["gpr_visible_z_min_m"],
            values["gpr_visible_z_max_m"],
        ) = self._gpr_visible_bounds()

        return ProcessingLiveConfig(
            pass_through_channel="s21",
            bscan_channel="s21",
            reprocess_current_result=bool(reprocess_current_result),
            history_command=str(history_command),
            history_command_seq=int(self._history_command_seq),
            **values,
        )

    def _write_live_processing_config(
        self,
        *,
        history_command: str = "none",
        bump_history_seq: bool = False,
        reprocess_current_result: bool = True,
    ) -> None:
        """Persist current live processing config to runtime JSON file."""
        if bump_history_seq:
            self._history_command_seq += 1
        self._live_config_writer.write(
            self._live_processing_config(
                history_command=history_command,
                reprocess_current_result=reprocess_current_result,
            )
        )

    def _apply_web_live_settings(self, fields: dict) -> None:
        """Apply web-requested live settings through the SAME path as a desktop edit.

        Writes the values into the desktop widgets, then runs the single
        ``_on_processing_live_settings_changed`` handler — one writer, one redraw —
        so the browser and the desktop never desync and ``processing_live.json`` has
        exactly one author. The per-widget change signals are neutralized by a
        suppression flag so the final handler runs once instead of dozens of times.

        A destructive history command is not a settings edit: it routes to the very
        same handler the desktop's "Clear History" / "Remove Last" button uses, so the
        browser drains the ring readers, empties the runtime histories, clears the
        render caches and the processor's replay state, and redraws — rather than only
        nudging the processor while the on-screen history stays put.
        """
        try:
            history_command = str(fields.get("history_command", "none"))
            if history_command == "clear_all":
                self._clear_all_runtime_history()
                return
            if history_command == "remove_last":
                self._remove_last_runtime_history()
                return

            settings = {
                name: value
                for name, value in fields.items()
                if name not in {"history_command", "history_command_seq"}
            }
            # Log only field names (not values) so remote edits are traceable
            # without recording arbitrary client-supplied payloads.
            self._log_debug(f"Applying web live settings: fields={sorted(settings)}.")
            self._suppress_live_settings_handler = True
            try:
                # processor_mode first: dual-sourced gpr_* fields route to the gpr or
                # legacy_gpr widget based on the active mode.
                if "processor_mode" in settings:
                    _set_web_live_field(self, "processor_mode", settings.pop("processor_mode"))
                for name, value in settings.items():
                    _set_web_live_field(self, name, value)
            finally:
                self._suppress_live_settings_handler = False
            self._on_processing_live_settings_changed()
        except Exception as exc:  # noqa: BLE001
            self._show_exception("Failed to apply web live settings", exc)

    def _web_settings_schema(self) -> list[dict]:
        """Return the live-settings schema for the active mode (read from widgets)."""
        return _build_web_settings_schema(self)

    def _on_processing_live_settings_changed(self, *_args) -> None:
        """Handle live-processing setting changes and trigger redraw when needed."""
        # Web-apply sets many widgets at once; their individual change signals are
        # suppressed so this writer+redraw runs exactly once at the end.
        if getattr(self, "_suppress_live_settings_handler", False):
            return
        try:
            current_mode = self._processing_mode.currentText()
            if self._is_gpr_processing_mode(current_mode):
                self._drain_results_until_quiet(timeout_s=0.05, poll_s=0.005)

            self._write_live_processing_config()
            if current_mode == "bscan":
                self._drain_results_until_quiet(timeout_s=0.25, poll_s=0.01)
                self._sync_bscan_history_from_results()
                self._draw_bscan_heatmap_from_history()
                if hasattr(self, "_apply_bscan_depth_range"):
                    self._apply_bscan_depth_range()
                if hasattr(self, "_bscan_max_depth_m"):
                    new_depth = float(self._bscan_max_depth_m.value())
                    prev_depth = getattr(self, "_last_osd_bscan_depth", None)
                    self._last_osd_bscan_depth = new_depth
                    if (
                        getattr(self, "_ui_bootstrapped", False)
                        and prev_depth is not None
                        and abs(new_depth - prev_depth) > 1e-6
                    ):
                        arrow = "▲" if new_depth > prev_depth else "▼"
                        if hasattr(self, "_show_osd"):
                            self._show_osd(f"{arrow} DEPTH: {new_depth:.1f} m", color="#ffd740")
                        if hasattr(self, "_update_field_hud"):
                            self._update_field_hud()
            elif self._is_gpr_processing_mode(current_mode):
                latest = self._drain_results_until_quiet(timeout_s=0.8, poll_s=0.02)
                collection = latest
                if collection is None and self._result_history:
                    collection = self._result_history[-1]
                if collection is not None:
                    if not self._draw_results(collection):
                        self._clear_gpr_plot()
                else:
                    self._clear_gpr_plot()
            elif self._result_history:
                self._draw_results(self._result_history[-1])
            else:
                self._clear_trace_plots()
        except Exception as exc:  # noqa: BLE001
            self._show_exception("Failed to update live processing settings", exc)

    def _on_legacy_gpr_ignore_socket_speed_toggled(self, ignore_socket_speed: bool) -> None:
        """Reflect socket/manual speed authority in the GUI and live config."""
        try:
            self._legacy_gpr_speed_m_s.setEnabled(bool(ignore_socket_speed))
            self._write_live_processing_config()
        except Exception as exc:  # noqa: BLE001
            self._show_exception("Failed to update socket-speed mode", exc)

    def _on_gpr_visual_settings_changed(self, *_args) -> None:
        """Redraw current GPR result using updated GUI-only render settings."""
        if not self._is_gpr_processing_mode(self._processing_mode.currentText()):
            return
        try:
            if self._result_history and self._draw_results(self._result_history[-1]):
                return
            self._clear_gpr_plot()
        except Exception as exc:  # noqa: BLE001
            self._show_exception("Failed to update GPR render settings", exc)

    def _on_gpr_locator_threshold_changed(self, *_args) -> None:
        """Redraw GPR view; locator delivery lives in the C++ data_processor."""
        self._on_gpr_visual_settings_changed()
        if not self._is_gpr_processing_mode(self._processing_mode.currentText()):
            return
        try:
            self._write_live_processing_config()
        except Exception as exc:  # noqa: BLE001
            self._show_exception("Failed to update locator GPR threshold", exc)

    def _on_gpr_locator_window_changed(self, *_args) -> None:
        """Redraw GPR view; locator delivery lives in the C++ data_processor."""
        self._on_gpr_visual_settings_changed()
        if not self._is_gpr_processing_mode(self._processing_mode.currentText()):
            return
        try:
            self._write_live_processing_config()
        except Exception as exc:  # noqa: BLE001
            self._show_exception("Failed to update locator GPR window", exc)

    def _set_processing_mode_page(self, mode: str) -> None:
        """Show the parameter page for `mode` without changing runtime state."""
        mode_to_page = {
            "pass_through": 0,
            "bscan": 1,
            "gpr": 2,
            "legacy_gpr": 3,
        }
        self._processing_mode_pages.setCurrentIndex(mode_to_page.get(mode, 0))
        self._gpr_common_page.setVisible(self._is_gpr_processing_mode(mode))
        current_page = self._processing_mode_pages.currentWidget()
        if current_page is not None:
            self._processing_mode_pages.setFixedHeight(current_page.sizeHint().height())
        self._processing_mode_pages.updateGeometry()

    def _on_processing_mode_changed(self, mode: str) -> None:
        """Switch processing parameter page and refresh corresponding visualization."""
        previous_mode = getattr(self, "_active_processing_mode", "pass_through")
        if mode != previous_mode:
            try:
                self._validate_processing_mode_selection(mode)
            except Exception as exc:  # noqa: BLE001
                with QSignalBlocker(self._processing_mode):
                    self._set_combo_current_text(self._processing_mode, previous_mode)
                self._show_error(
                    f"Cannot switch processing mode to {mode}",
                    details=str(exc) or type(exc).__name__,
                )
                return

        self._active_processing_mode = mode
        self._set_plot_mode(mode)
        self._set_processing_mode_page(mode)
        self._on_processing_live_settings_changed()
        if mode == "pass_through":
            self._log(
                "Processing mode selected: pass_through "
                f"(show_magnitude={self._show_magnitude_checkbox.isChecked()}, "
                f"show_phase={self._show_phase_checkbox.isChecked()}, "
                f"combos={self._pass_through_combo_filter_input.text().strip() or '<all>'}, "
                f"fixed_y={self._pass_through_fixed_y_enabled.isChecked()}, "
                f"y_range={self._pass_through_y_min_db.value():g}..{self._pass_through_y_max_db.value():g} dB)"
            )
        elif mode == "bscan":
            self._log(
                "Processing mode selected: bscan "
                f"(axis={self._bscan_axis.currentText()}, "
                f"cut={self._bscan_cut_m.value():g} m, "
                f"max_depth={self._bscan_max_depth_m.value():g} m, "
                f"gain={self._bscan_gain.value():g}, "
                f"freq={self._bscan_start_freq_mhz.value():g}..{self._bscan_stop_freq_mhz.value():g} MHz, "
                f"subtract_mean_ascan={self._bscan_subtract_mean_ascan.isChecked()})"
            )
        elif mode == "gpr":
            self._log(
                "Processing mode selected: gpr "
                f"(inputs={self._gpr_input_positions_input.text().strip() or '<all>'}, "
                f"outputs={self._gpr_output_positions_input.text().strip() or '<all>'}, "
                f"depth={self._gpr_min_depth_m.value():g}..{self._gpr_max_depth_m.value():g} m, "
                f"freq={self._gpr_start_freq_mhz.value():g}..{self._gpr_stop_freq_mhz.value():g} MHz, "
                f"range_comp={self._gpr_range_comp_power.value():g}, "
                f"object_min_frac={self._gpr_object_min_frac.value():g}, "
                f"score_mode={self._gpr_score_mode.currentText()}, "
                f"background_subtract={self._gpr_background_subtract_enabled.isChecked()}, "
                f"mean_count={self._gpr_background_mean_count.value()}, "
                f"remove_sidelobes={self._gpr_remove_sidelobe_objects_enabled.isChecked()}, "
                f"imaging_plane_y={self._gpr_imaging_plane_y_m.value():g} m, "
                f"render_mode={self._gpr_render_mode.currentText()}, "
                f"max_draw={self._gpr_max_detected_objects_to_draw.value()}, "
                f"draw_top={self._gpr_draw_top_m_objects.value()})"
            )
        elif mode == "legacy_gpr":
            self._log(
                "Processing mode selected: legacy_gpr "
                f"(mode={self._legacy_gpr_config_mode.currentText()}, "
                f"inputs={self._legacy_gpr_input_positions_input.text().strip() or '<all>'}, "
                f"outputs={self._legacy_gpr_output_positions_input.text().strip() or '<all>'}, "
                f"depth={self._legacy_gpr_min_depth_m.value():g}..{self._legacy_gpr_max_depth_m.value():g} m, "
                f"freq={self._legacy_gpr_start_freq_mhz.value():g}..{self._legacy_gpr_stop_freq_mhz.value():g} MHz, "
                f"comp={self._legacy_gpr_comp_power.value():g}, "
                f"snr={self._legacy_gpr_snr_thresh.value():g}, "
                f"snr_comp_max={self._legacy_gpr_snr_comp_max.value():g}, "
                f"speed={self._legacy_gpr_speed_m_s.value():g} m/s, "
                f"look_angle={self._legacy_gpr_look_angle_deg.value():g} deg, "
                f"background_subtract={self._legacy_gpr_background_subtract_enabled.isChecked()}, "
                f"mean_count={self._legacy_gpr_background_mean_count.value()}, "
                f"render_mode={self._legacy_gpr_render_mode.currentText()}, "
                f"min_pairs={self._legacy_gpr_min_visible_pair_count.value()})"
            )

    def _clear_history_mode_caches(self) -> None:
        """Drop cached render state for pass-through, B-scan, and GPR views."""
        self._bscan_history_floor_collection_id = 0
        self._clear_bscan_plot_history()
        if hasattr(self, "_bscan_plot"):
            self._bscan_plot.clear()
            self._configure_bscan_plot_axes()
        self._clear_trace_plots()
        if hasattr(self, "_gpr_plot"):
            self._clear_gpr_plot()

    def _redraw_after_history_deletion(self) -> None:
        """Refresh plot immediately after destructive history deletion."""
        if self._processing_mode.currentText() == "bscan":
            if self._result_history:
                self._sync_bscan_history_from_results()
            if not self._draw_bscan_heatmap_from_history():
                self._bscan_plot.clear()
                self._configure_bscan_plot_axes()
            return
        if self._is_gpr_processing_mode(self._processing_mode.currentText()):
            if self._result_history and self._draw_results(self._result_history[-1]):
                return
            self._clear_gpr_plot()
            return
        if self._result_history:
            self._draw_results(self._result_history[-1])
            return
        self._bscan_plot.clear()
        self._configure_bscan_plot_axes()
        self._clear_trace_plots()
