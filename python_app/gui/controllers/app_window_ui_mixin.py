"""UI construction mixin for the main radar control window.

Layout is intentionally split into two independent plot surfaces:
- single `PlotWidget` for B-scan heatmap rendering;
- single `PlotWidget` for GPR accumulator/annotation rendering;
- stacked magnitude/phase `PlotWidget`s for pass-through traces.

`_set_plot_mode()` switches between these surfaces via `QStackedWidget`.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
import pyqtgraph as pg

from python_app.gui.controllers.sections import (
    build_data_actions_buttons_group,
    build_data_storage_group,
    build_primary_actions_group,
    build_preprocess_summary_group,
    build_processing_group,
    build_radar_group,
    build_switch_group,
)
from python_app.gui.field_hud import FieldHudBar, OsdBanner
from python_app.logging_setup import LOG_LEVELS


class _ViewportWidthScrollArea(QScrollArea):
    """ScrollArea that locks its inner widget width to the viewport width."""

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        widget = self.widget()
        if widget is not None:
            widget.setFixedWidth(max(100, self.viewport().width()))


class AppWindowUiMixin:
    """Build and wire all static widgets used by :class:`AppWindow`.

    This mixin only creates UI objects and connects lightweight UI signals.
    Runtime logic (pipeline start/stop, polling, drawing, snapshot saving)
    is implemented in other mixins.
    """

    def _build_ui(self) -> None:
        """Build compact fullscreen main-window layout for 800x480 / 1024x600."""
        self.setWindowTitle("Radar System Control")
        self.setMinimumSize(0, 0)
        root = QWidget(self)
        root.setMinimumWidth(0)
        root.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setCentralWidget(root)

        root_vbox = QVBoxLayout(root)
        root_vbox.setContentsMargins(4, 4, 4, 4)
        root_vbox.setSpacing(4)

        self._field_hud_bar = FieldHudBar(root)
        self._field_hud_bar.field_view_button.clicked.connect(lambda: self._toggle_field_view())
        self._field_hud_bar.ref_label.clicked.connect(lambda: self._toggle_reference_from_hud())
        root_vbox.addWidget(self._field_hud_bar, stretch=0)

        main_content = QWidget(root)
        main_content.setMinimumWidth(0)
        main_content.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        layout = QHBoxLayout(main_content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._build_plot_area(layout, main_content)
        self._build_settings_toggle(layout)
        self._build_settings_panel(layout, main_content)

        root_vbox.addWidget(main_content, stretch=1)

        self._osd_banner = OsdBanner(self._plot_stack)
        self._field_view_shortcut = QShortcut(QKeySequence(Qt.Key.Key_F11), self)
        self._field_view_shortcut.activated.connect(lambda: self._toggle_field_view())

        # Start in Field View (clean fullscreen B-Scan + Live A-Scan + HUD) by default
        self._toggle_field_view(field_mode=True)

    def _build_plot_area(self, root_layout: QHBoxLayout, root: QWidget) -> None:
        """Build left plot area with Split-Screen B-Scan + Live A-Scan."""
        self._plot_stack = QStackedWidget(root)
        self._plot_stack.setMinimumWidth(0)
        self._plot_stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._build_bscan_plot_page()
        self._build_trace_plot_page()

        # Default view on startup is Split-Screen B-Scan + Live A-Scan
        self._plot_stack.setCurrentWidget(self._bscan_split_container)
        root_layout.addWidget(self._plot_stack, stretch=1)

    @staticmethod
    def _create_plot_widget(*, background: str) -> pg.PlotWidget:
        """Create PlotWidget with pyqtgraph context menu disabled for PyQt6 compatibility."""
        return pg.PlotWidget(background=background, enableMenu=False)

    def _build_bscan_plot_page(self) -> None:
        """Create Split-Screen B-Scan (70%) + Live A-Scan (30%) page."""
        self._bscan_split_container = QWidget()
        self._bscan_split_container.setMinimumWidth(0)
        self._bscan_split_container.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

        split_layout = QHBoxLayout(self._bscan_split_container)
        split_layout.setContentsMargins(0, 0, 0, 0)
        split_layout.setSpacing(4)

        self._bscan_plot = self._create_plot_widget(background="#0f141c")
        self._bscan_plot.setMinimumWidth(0)
        self._bscan_plot.showGrid(x=True, y=True, alpha=0.2)
        self._configure_bscan_plot_axes()
        split_layout.addWidget(self._bscan_plot, stretch=7)

        self._bscan_ascan_plot = self._create_plot_widget(background="#0f141c")
        self._bscan_ascan_plot.setMinimumWidth(0)
        self._bscan_ascan_plot.showGrid(x=True, y=True, alpha=0.2)
        self._configure_bscan_ascan_axes()
        split_layout.addWidget(self._bscan_ascan_plot, stretch=3)

        self._plot_stack.addWidget(self._bscan_split_container)

    def _build_trace_plot_page(self) -> None:
        """Create pass-through page with magnitude and phase plots."""
        # Pass-through surface: container with two synchronized line plots.
        # Upper plot shows magnitude, lower plot shows phase.
        self._trace_plots_container = QWidget()
        trace_layout = QVBoxLayout(self._trace_plots_container)
        trace_layout.setContentsMargins(0, 0, 0, 0)
        trace_layout.setSpacing(6)

        self._trace_magnitude_plot = self._create_plot_widget(background="#0f141c")
        self._trace_magnitude_plot.showGrid(x=True, y=True, alpha=0.2)
        self._trace_magnitude_plot.setLabel("left", "Magnitude", units="dB")
        self._trace_magnitude_plot.getPlotItem().showAxis("bottom", show=False)
        self._trace_magnitude_plot.getPlotItem().setDownsampling(mode="peak")
        self._trace_magnitude_plot.getPlotItem().setClipToView(True)
        trace_layout.addWidget(self._trace_magnitude_plot, stretch=1)

        self._trace_phase_plot = self._create_plot_widget(background="#0f141c")
        self._trace_phase_plot.showGrid(x=True, y=True, alpha=0.2)
        self._trace_phase_plot.setLabel("left", "Phase", units="deg")
        self._trace_phase_plot.setLabel("bottom", "Frequency", units="Hz")
        self._trace_phase_plot.getPlotItem().setDownsampling(mode="peak")
        self._trace_phase_plot.getPlotItem().setClipToView(True)
        trace_layout.addWidget(self._trace_phase_plot, stretch=1)

        # Legends are created lazily only when trace mode draws line series.
        self._trace_magnitude_legend = None
        self._trace_phase_legend = None
        self._trace_magnitude_legend_combo_keys = set()
        self._trace_phase_legend_combo_keys = set()
        self._trace_magnitude_curves = {}
        self._trace_phase_curves = {}
        # Cap rendered points per trace (magnitude and phase alike): beyond ~1
        # point/pixel there is no visual gain, and decimation keeps pass-through
        # responsive with many combos on screen.
        self._trace_render_max_points = 800

        self._plot_stack.addWidget(self._trace_plots_container)

    def _build_gpr_plot_page(self) -> None:
        """Create split-screen GPR page (2D radargram + synchronized Live A-Scan)."""
        self._gpr_split_container = QWidget()
        split_layout = QHBoxLayout(self._gpr_split_container)
        split_layout.setContentsMargins(0, 0, 0, 0)
        split_layout.setSpacing(6)

        self._gpr_plot = self._create_plot_widget(background="#0f141c")
        self._gpr_plot.showGrid(x=True, y=True, alpha=0.2)
        self._configure_gpr_plot_axes()
        split_layout.addWidget(self._gpr_plot, stretch=3)

        self._gpr_ascan_plot = self._create_plot_widget(background="#0f141c")
        self._gpr_ascan_plot.showGrid(x=True, y=True, alpha=0.2)
        self._configure_gpr_ascan_axes()
        split_layout.addWidget(self._gpr_ascan_plot, stretch=1)

        self._plot_stack.addWidget(self._gpr_split_container)

    def _build_settings_toggle(self, root_layout: QHBoxLayout) -> None:
        """Create narrow button used to collapse or show settings panel."""
        self._settings_toggle_button = QPushButton("<")
        self._settings_toggle_button.setObjectName("settingsToggleButton")
        self._settings_toggle_button.setFixedWidth(26)
        self._settings_toggle_button.clicked.connect(lambda: self._toggle_settings_panel())
        root_layout.addWidget(self._settings_toggle_button, stretch=0)

    def _build_settings_panel(self, root_layout: QHBoxLayout, root: QWidget) -> None:
        """Build compact 280px 3-tab right panel (Control | Params | Logs) for 800x480."""
        self._settings_panel = QWidget(root)
        self._settings_panel.setFixedWidth(280)
        self._settings_panel.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Ignored)
        right_layout = QVBoxLayout(self._settings_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(4)

        # Build log early so `_show_error()` can append text even during
        # subsequent group construction if something fails.
        self._log_panel = self._build_log_panel()

        self._settings_tabs = QTabWidget(self._settings_panel)
        self._settings_tabs.setDocumentMode(True)
        self._settings_tabs.setMinimumWidth(0)
        self._settings_tabs.setStyleSheet(
            "QTabBar::tab { min-height: 28px; padding: 3px 8px; }"
        )

        # Tab 1: Control (Actions + Data Actions buttons + Status/History)
        control_tab = QWidget(self._settings_tabs)
        control_tab.setMinimumWidth(0)
        control_layout = QVBoxLayout(control_tab)
        control_layout.setContentsMargins(4, 6, 4, 4)
        control_layout.setSpacing(6)
        control_layout.addWidget(build_primary_actions_group(self))
        control_layout.addWidget(build_data_actions_buttons_group(self))

        self._status_label = QLabel("Status: idle", control_tab)
        self._status_label.setObjectName("statusLabel")
        self._status_label.setMinimumWidth(0)
        control_layout.addWidget(self._status_label)

        self._history_label = QLabel("History: raw=0, pre=0, res=0", control_tab)
        self._history_label.setObjectName("hintLabel")
        self._history_label.setMinimumWidth(0)
        self._history_label.setWordWrap(True)
        control_layout.addWidget(self._history_label)
        control_layout.addStretch(1)

        # Tab 2: Params (Single-column scroll area with horizontal scroll disabled)
        params_scroll = self._build_settings_scroll()

        # Tab 3: Logs (Full-height runtime log)
        logs_tab = self._log_panel

        self._settings_tabs.addTab(control_tab, "Control")
        self._settings_tabs.addTab(params_scroll, "Params")
        self._settings_tabs.addTab(logs_tab, "Logs")

        right_layout.addWidget(self._settings_tabs, stretch=1)
        root_layout.addWidget(self._settings_panel, stretch=0)

    def _build_log_panel(self) -> QWidget:
        """Build runtime log block with compact header and widget-width line wrapping."""
        self._log_toggle_button = QPushButton(self._settings_panel)
        self._log_toggle_button.setObjectName("sectionToggleButton")
        self._log_toggle_button.setMinimumHeight(28)
        self._log_toggle_button.setStyleSheet("padding: 3px 6px;")
        self._log_toggle_button.clicked.connect(lambda: self._toggle_log_panel())

        # Log-level selector: live verbosity control, persisted to run_config.
        self._log_level_label = QLabel("Level", self._settings_panel)
        self._log_level_label.setObjectName("hintLabel")
        self._log_level_combo = QComboBox(self._settings_panel)
        self._log_level_combo.setObjectName("logLevelCombo")
        self._log_level_combo.setMinimumWidth(0)
        self._log_level_combo.addItems([name.capitalize() for name in LOG_LEVELS])
        self._log_level_combo.setToolTip("Logging verbosity — applied live and saved to run_config")
        current_level = self._defaults_config.logging.level.capitalize()
        current_index = self._log_level_combo.findText(current_level)
        if current_index >= 0:
            self._log_level_combo.setCurrentIndex(current_index)
        # Connect AFTER seeding the value so reflecting the config does not save it back.
        self._log_level_combo.currentTextChanged.connect(self._on_log_level_selected)

        self._log_box = QTextEdit(self._settings_panel)
        self._log_box.setObjectName("runtimeLogBox")
        self._log_box.setReadOnly(True)
        self._log_box.setUndoRedoEnabled(False)
        self._log_box.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self._log_box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._log_box.setMinimumHeight(170)
        self._log_box.document().setMaximumBlockCount(1200)

        panel = QWidget(self._settings_panel)
        panel.setMinimumWidth(0)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(4, 6, 4, 4)
        panel_layout.setSpacing(6)

        header_row = QWidget(panel)
        header_layout = QHBoxLayout(header_row)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(6)
        header_layout.addWidget(self._log_level_label)
        header_layout.addWidget(self._log_level_combo, stretch=1)
        header_layout.addWidget(self._log_toggle_button)

        panel_layout.addWidget(header_row)
        panel_layout.addWidget(self._log_box)

        self._toggle_log_panel(visible=True)
        return panel

    def _build_settings_scroll(self) -> QScrollArea:
        """Build single-column scroll area strictly locked to viewport width."""
        controls = QWidget(self._settings_panel)
        controls.setMinimumWidth(0)
        controls.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        controls_layout = QVBoxLayout(controls)
        controls_layout.setContentsMargins(4, 4, 4, 4)
        controls_layout.setSpacing(6)
        for group in self._build_control_groups():
            group.setMinimumWidth(0)
            controls_layout.addWidget(group)
        controls_layout.addStretch(1)

        scroll = _ViewportWidthScrollArea(self._settings_panel)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(controls)
        return scroll

    def _build_control_groups(self) -> list[QGroupBox]:
        """Create all settings groups in top-to-bottom order for Params tab."""
        return [
            build_processing_group(self),
            build_data_storage_group(self),
            build_switch_group(self),
            build_preprocess_summary_group(self),
            build_radar_group(self),
        ]

    def _toggle_settings_panel(self, *, visible: bool | None = None) -> None:
        """Toggle settings panel visibility or force a specific state.

        When `visible` is `None`, state is toggled.
        When `visible` is set, panel visibility is forced to that value.
        """
        if visible is None:
            visible = not self._settings_panel.isVisible()
        self._settings_panel.setVisible(visible)
        if visible:
            self._settings_toggle_button.setText(">")
            self._settings_toggle_button.setToolTip("Hide settings panel")
        else:
            self._settings_toggle_button.setText("<")
            self._settings_toggle_button.setToolTip("Show settings panel")
        if hasattr(self, "_field_hud_bar"):
            self._field_hud_bar.set_field_view_active(not visible)

    def _toggle_field_view(self, *, field_mode: bool | None = None) -> None:
        """Toggle clean Field View (hides engineering settings panel and toggle button)."""
        if field_mode is None:
            field_mode = self._settings_panel.isVisible()
        self._toggle_settings_panel(visible=not field_mode)
        if hasattr(self, "_settings_toggle_button"):
            self._settings_toggle_button.setVisible(not field_mode)

    def _show_osd(self, text: str, *, color: str = "#00e676", duration_ms: int = 1200) -> None:
        """Show floating semi-transparent OSD notification over the plot area."""
        if self._is_truthy_env("RADAR_SYSTEM_HEADLESS"):
            return
        banner = getattr(self, "_osd_banner", None)
        if banner is not None:
            banner.show_message(text, color=color, duration_ms=duration_ms)

    def _toggle_reference_from_hud(self) -> None:
        """Toggle S21 reference when clicking the REF badge in the top HUD."""
        ref_sets = getattr(self, "_selected_preprocess_sets", None)
        if isinstance(ref_sets, dict) and ref_sets.get("s21_reference"):
            ref_sets["s21_reference"] = ""
            if hasattr(self, "_refresh_preprocess_summary_labels"):
                self._refresh_preprocess_summary_labels()
            if hasattr(self, "_reset_runtime_history"):
                self._reset_runtime_history()
            if hasattr(self, "_supervisor") and self._supervisor.is_processor_running():
                self._write_live_processing_config(history_command="clear_all", bump_history_seq=True)
            self._log("S21 Reference disabled (REF: OFF).")
            self._update_field_hud()
            self._show_osd("REF: OFF", color="#94a3b8")
        else:
            self._capture_tmp_reference()

    def _update_field_hud(self) -> None:
        """Refresh Field HUD telemetry badges from current AppWindow state."""
        hud = getattr(self, "_field_hud_bar", None)
        if hud is None:
            return
        is_running = hasattr(self, "_supervisor") and self._supervisor.is_running()
        fps_hz = float(getattr(self, "_hud_fps_hz", 0.0)) if is_running else 0.0
        hud.update_status(running=is_running, fps_hz=fps_hz)

        depth_m = 3.0
        if hasattr(self, "_bscan_max_depth_m"):
            depth_m = float(self._bscan_max_depth_m.value())
        hud.update_depth(depth_m)

        ref_sets = getattr(self, "_selected_preprocess_sets", {})
        ref_active = bool(isinstance(ref_sets, dict) and ref_sets.get("s21_reference"))
        hud.update_reference(active=ref_active)

        peak_m = getattr(self, "_last_peak_depth_m", None)
        hud.update_peak(peak_m)

    def _toggle_log_panel(self, *, visible: bool | None = None) -> None:
        """Toggle runtime log body visibility or force a specific state."""
        if visible is None:
            visible = not self._log_box.isVisible()

        self._log_box.setVisible(visible)
        if visible:
            self._log_toggle_button.setText("Collapse")
            self._log_toggle_button.setToolTip("Hide runtime log entries")
        else:
            self._log_toggle_button.setText("Expand")
            self._log_toggle_button.setToolTip("Show runtime log entries")

    def _set_plot_mode(self, mode: str) -> None:
        """Switch visible plot page (B-Scan + Live A-Scan is primary)."""
        if mode == "pass_through":
            self._plot_stack.setCurrentWidget(self._trace_plots_container)
            return
        self._plot_stack.setCurrentWidget(self._bscan_split_container)

    @staticmethod
    def _set_combo_current_text(combo: QComboBox, value: str) -> None:
        """Select combo item by text, appending it when missing."""
        index = combo.findText(value)
        if index >= 0:
            combo.setCurrentIndex(index)
            return
        combo.addItem(value)
        combo.setCurrentIndex(combo.count() - 1)
