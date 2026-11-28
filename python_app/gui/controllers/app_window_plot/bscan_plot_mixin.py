"""B-scan rendering and cache helpers."""

from __future__ import annotations

from collections import deque

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QFont
import numpy as np
import pyqtgraph as pg

from python_app.models.dataset_model import ResultCollection
from python_app.orchestration.live_processing_config import ProcessingLiveConfig


def _result_tail(
    *,
    result_history: list[ResultCollection],
    history_limit: int,
    floor_collection_id: int,
) -> list[ResultCollection]:
    """Return filtered and de-duplicated result-history tail for B-scan usage."""
    filtered = [
        collection
        for collection in result_history[-history_limit:]
        if int(collection.collection_id) > int(floor_collection_id)
    ]
    unique_reversed_tail: list[ResultCollection] = []
    seen_keys: set[tuple[int, int]] = set()
    for collection in reversed(filtered):
        key = (int(collection.collection_id), int(collection.monotonic_ns))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        unique_reversed_tail.append(collection)

    unique_reversed_tail.reverse()
    return unique_reversed_tail


def build_bscan_signature(
    live_config: ProcessingLiveConfig,
    *,
    subtract_mean_ascan_enabled: bool,
    result_history: list[ResultCollection],
    history_limit: int,
    floor_collection_id: int,
) -> tuple[object, ...]:
    """Build deterministic signature used to detect B-scan cache invalidation."""
    result_tail = _result_tail(
        result_history=result_history,
        history_limit=history_limit,
        floor_collection_id=floor_collection_id,
    )
    return (
        str(live_config.bscan_axis),
        str(live_config.bscan_channel),
        float(live_config.bscan_cut_m),
        float(live_config.bscan_max_depth_m),
        float(live_config.bscan_gain),
        float(live_config.bscan_start_freq_mhz),
        float(live_config.bscan_stop_freq_mhz),
        bool(subtract_mean_ascan_enabled),
        int(floor_collection_id),
        tuple((int(collection.collection_id), int(collection.monotonic_ns), len(collection.blocks)) for collection in result_tail),
    )


def apply_mean_ascan_subtraction(
    history: deque[np.ndarray],
    *,
    enabled: bool,
) -> np.ndarray:
    """Subtract mean A-scan across sweeps when enabled."""
    sweeps = np.vstack(history).astype(np.float32, copy=False)
    if not enabled:
        return sweeps
    mean_trace = np.mean(sweeps, axis=0, dtype=np.float32)
    return sweeps - mean_trace


def rebuild_bscan_history_from_results(
    result_history: list[ResultCollection],
    history_limit: int,
    floor_collection_id: int,
) -> tuple[dict[tuple[int, int], deque[np.ndarray]], dict[tuple[int, int], np.ndarray]]:
    """Rebuild B-scan history and depth axes from processed result payloads."""
    history_by_combo: dict[tuple[int, int], deque[np.ndarray]] = {}
    depth_axis_by_combo: dict[tuple[int, int], np.ndarray] = {}

    result_tail = _result_tail(
        result_history=result_history,
        history_limit=history_limit,
        floor_collection_id=floor_collection_id,
    )

    for collection in result_tail:
        for block in collection.blocks:
            key = (block.combo.input, block.combo.output)
            for payload in block.payloads:
                if payload.kind != 1 or payload.processing_name != "bscan":
                    continue
                if payload.frequency_hz.size == 0 or payload.trace.size == 0:
                    continue
                if payload.frequency_hz.size != payload.trace.size:
                    continue

                depth_axis = np.asarray(payload.frequency_hz, dtype=np.float32)
                amplitudes = np.asarray(np.real(payload.trace), dtype=np.float32)
                if depth_axis.size == 0 or amplitudes.size == 0:
                    continue

                history = history_by_combo.get(key)
                stored_axis = depth_axis_by_combo.get(key)
                if (
                    history is None
                    or stored_axis is None
                    or stored_axis.shape != depth_axis.shape
                    or not np.allclose(stored_axis, depth_axis, rtol=1e-4, atol=1e-6)
                ):
                    history = deque(maxlen=history_limit)
                    history_by_combo[key] = history
                    depth_axis_by_combo[key] = depth_axis.copy()

                history.append(amplitudes.copy())

    return history_by_combo, depth_axis_by_combo


def pick_bscan_display_key(
    history_by_combo: dict[tuple[int, int], deque[np.ndarray]],
    preferred_key: tuple[int, int] | None = None,
) -> tuple[int, int] | None:
    """Choose combo key to display when multiple histories are present."""
    if not history_by_combo:
        return None
    if preferred_key is not None and preferred_key in history_by_combo:
        return preferred_key
    return next(iter(history_by_combo.keys()))


def bscan_lookup_table(axis_mode: str) -> np.ndarray:
    """Build B-scan colormap table for selected axis mode."""
    if axis_mode == "abs":
        return build_lut(["#440154", "#31688e", "#35b779", "#fde725"])
    return build_lut(["#2166ac", "#67a9cf", "#f7f7f7", "#ef8a62", "#b2182b"])


def build_lut(stops: list[str], *, size: int = 256) -> np.ndarray:
    """Interpolate hex color stops into 8-bit RGB LUT array."""
    stop_positions = np.linspace(0.0, 1.0, num=len(stops), dtype=np.float32)
    sample_positions = np.linspace(0.0, 1.0, num=size, dtype=np.float32)
    stop_colors = np.asarray([pg.mkColor(value).getRgb()[:3] for value in stops], dtype=np.float32)

    lut = np.empty((size, 3), dtype=np.uint8)
    for channel in range(3):
        lut[:, channel] = np.interp(sample_positions, stop_positions, stop_colors[:, channel]).astype(np.uint8)
    return lut


def bscan_levels(sweeps: np.ndarray, axis_mode: str) -> tuple[float, float]:
    """Compute image levels for B-scan data based on axis mode."""
    min_value = float(np.min(sweeps))
    max_value = float(np.max(sweeps))
    if axis_mode == "abs":
        if max_value <= min_value:
            return min_value, min_value + 1e-6
        return min_value, max_value

    max_abs = max(abs(min_value), abs(max_value), 1e-6)
    return -max_abs, max_abs


class AppWindowBscanPlotMixin:
    """Renders B-scan heatmaps and maintains B-scan history caches."""

    def _draw_bscan_heatmap(self, _collection: ResultCollection) -> bool:
        """Draw B-scan image rebuilt from processed result history."""
        self._disable_phase_axis()
        self._sync_bscan_history_from_results()
        return self._draw_bscan_heatmap_from_history()

    def _configure_bscan_plot_axes(self) -> None:
        """Apply compact persistent B-scan plot axis labels and view settings for 800x480."""
        plot = self._bscan_plot
        plot_item = plot.getPlotItem()
        plot_item.showAxis("left", show=True)
        plot_item.showAxis("bottom", show=True)
        plot_item.setContentsMargins(2, 2, 4, 2)
        tick_font = QFont("sans-serif", 8)
        for axis_name in ("left", "bottom"):
            axis = plot_item.getAxis(axis_name)
            axis.setTickFont(tick_font)
            axis.setStyle(tickTextOffset=3)
        plot_item.getAxis("left").setWidth(36)
        plot_item.getAxis("bottom").setHeight(24)
        plot.setLabel("bottom", "Sweeps")
        plot.setLabel("left", "Range", units="m")
        view_box = plot.getViewBox()
        view_box.invertY(False)
        view_box.enableAutoRange(x=False, y=False)
        self._disable_bscan_plot_interaction(plot, view_box)

    def _configure_bscan_ascan_axes(self) -> None:
        """Configure compact Live A-Scan plot axes synchronized with B-Scan."""
        ascan = getattr(self, "_bscan_ascan_plot", None)
        if ascan is None:
            return
        plot_item = ascan.getPlotItem()
        plot_item.showAxis("left", show=True)
        plot_item.showAxis("bottom", show=True)
        plot_item.setContentsMargins(2, 2, 6, 2)
        plot_item.setClipToView(True)
        tick_font = QFont("sans-serif", 8)
        for axis_name in ("left", "bottom"):
            axis = plot_item.getAxis(axis_name)
            axis.setTickFont(tick_font)
            axis.setStyle(tickTextOffset=3)
        plot_item.getAxis("left").setWidth(32)
        plot_item.getAxis("bottom").setHeight(24)
        ascan.setLabel("bottom", "Amplitude")
        ascan.setLabel("left", "Range", units="m")
        ascan.setTitle("Live A-Scan", size="9pt")
        view_box = ascan.getViewBox()
        view_box.invertY(False)
        view_box.enableAutoRange(x=False, y=False)
        self._disable_bscan_plot_interaction(ascan, view_box)

    @staticmethod
    def _disable_bscan_plot_interaction(plot: pg.PlotWidget, view_box: pg.ViewBox) -> None:
        """Disable mouse pan/zoom on field B-Scan/A-Scan plots."""
        for target, method in ((plot, "setMouseEnabled"), (view_box, "setMouseEnabled")):
            fn = getattr(target, method, None)
            if fn is not None:
                fn(x=False, y=False)
        for target, method in ((plot, "setMenuEnabled"), (view_box, "setMenuEnabled")):
            fn = getattr(target, method, None)
            if fn is not None:
                fn(False)
        hide_btns = getattr(plot.getPlotItem(), "hideButtons", None)
        if hide_btns is not None:
            hide_btns()

    def _ensure_bscan_plot_items(self) -> None:
        """Create persistent B-Scan and Live A-Scan plot items once."""
        image_item = getattr(self, "_bscan_image_item", None)
        scene_fn = getattr(image_item, "scene", None)
        if image_item is None or (callable(scene_fn) and scene_fn() is None):
            self._configure_bscan_plot_axes()
            self._bscan_image_item = pg.ImageItem(axisOrder="row-major")
            self._bscan_image_item.setZValue(0)
            self._bscan_image_item.hide()
            self._bscan_plot.addItem(self._bscan_image_item)

            self._bscan_dead_zone = pg.LinearRegionItem(
                values=(0.0, 0.2),
                orientation="horizontal",
                movable=False,
                brush=pg.mkBrush(255, 82, 82, 28),
                pen=pg.mkPen(None),
            )
            self._bscan_dead_zone.setZValue(2)
            self._bscan_plot.addItem(self._bscan_dead_zone)

            self._bscan_peak_line = pg.InfiniteLine(
                pos=0.0,
                angle=0,
                movable=False,
                pen=pg.mkPen("#ff9100", width=1.5, style=Qt.PenStyle.DashLine),
                label="",
                labelOpts={"position": 0.88, "color": "#ff9100", "fill": (10, 15, 29, 210)},
            )
            self._bscan_peak_line.setZValue(20)
            self._bscan_peak_line.hide()
            self._bscan_plot.addItem(self._bscan_peak_line)

        ascan = getattr(self, "_bscan_ascan_plot", None)
        if ascan is not None and getattr(self, "_bscan_ascan_curve", None) is None:
            self._configure_bscan_ascan_axes()
            self._bscan_ascan_dead_zone = pg.LinearRegionItem(
                values=(0.0, 0.2),
                orientation="horizontal",
                movable=False,
                brush=pg.mkBrush(255, 82, 82, 28),
                pen=pg.mkPen(None),
            )
            self._bscan_ascan_dead_zone.setZValue(2)
            ascan.addItem(self._bscan_ascan_dead_zone)

            self._bscan_ascan_curve = pg.PlotDataItem(
                pen=pg.mkPen("#38bdf8", width=2.0),
                fillLevel=0.0,
                brush=pg.mkBrush(56, 189, 248, 50),
            )
            self._bscan_ascan_curve.setZValue(10)
            ascan.addItem(self._bscan_ascan_curve)

            self._bscan_ascan_peak_line = pg.InfiniteLine(
                pos=0.0,
                angle=0,
                movable=False,
                pen=pg.mkPen("#ff9100", width=1.5, style=Qt.PenStyle.DashLine),
            )
            self._bscan_ascan_peak_line.setZValue(20)
            self._bscan_ascan_peak_line.hide()
            ascan.addItem(self._bscan_ascan_peak_line)

            self._bscan_ascan_peak_dot = pg.ScatterPlotItem(
                size=9,
                brush=pg.mkBrush("#ff9100"),
                pen=pg.mkPen("#ffffff", width=1.2),
            )
            self._bscan_ascan_peak_dot.setZValue(25)
            self._bscan_ascan_peak_dot.hide()
            ascan.addItem(self._bscan_ascan_peak_dot)

    def _apply_bscan_depth_range(self, max_depth_m: float | None = None) -> None:
        """Apply Y-axis depth range [0.0, max_depth_m] to both B-Scan and Live A-Scan immediately."""
        if max_depth_m is None:
            max_depth_m = float(self._bscan_max_depth_m.value()) if hasattr(self, "_bscan_max_depth_m") else 3.0
        target_depth = max(0.5, min(20.0, float(max_depth_m)))
        if hasattr(self, "_bscan_plot"):
            self._bscan_plot.setYRange(0.0, target_depth, padding=0.0)
        ascan = getattr(self, "_bscan_ascan_plot", None)
        if ascan is not None:
            ascan.setYRange(0.0, target_depth, padding=0.0)

    def _hide_bscan_peak_and_ascan(self) -> None:
        """Hide B-Scan/A-Scan peak markers and clear Live A-Scan curve."""
        self._last_peak_depth_m = None
        for attr in ("_bscan_peak_line", "_bscan_ascan_peak_line"):
            item = getattr(self, attr, None)
            if item is not None:
                item.hide()
        dot = getattr(self, "_bscan_ascan_peak_dot", None)
        if dot is not None:
            dot.setData(x=[], y=[])
            dot.hide()
        curve = getattr(self, "_bscan_ascan_curve", None)
        if curve is not None:
            curve.setData(x=[], y=[])

    def _update_bscan_live_ascan(
        self,
        latest_trace: np.ndarray,
        depth_axis: np.ndarray,
        axis_mode: str,
        max_depth_m: float,
    ) -> None:
        """Update Live A-Scan curve and peak indicator below 0.2 m dead zone."""
        try:
            if latest_trace.size == 0 or depth_axis.size == 0 or latest_trace.size != depth_axis.size:
                self._hide_bscan_peak_and_ascan()
                return

            clean_trace = np.where(np.isfinite(latest_trace), latest_trace, 0.0)
            clean_depth = np.where(np.isfinite(depth_axis), depth_axis, 0.0)
            amp_for_peak = np.abs(clean_trace) if axis_mode in {"real", "phase"} else clean_trace

            curve = getattr(self, "_bscan_ascan_curve", None)
            ascan = getattr(self, "_bscan_ascan_plot", None)
            if curve is not None and ascan is not None:
                curve.setData(x=clean_trace, y=clean_depth)
                x_lo = float(np.min(clean_trace)) if axis_mode in {"real", "phase"} else 0.0
                x_hi = float(np.max(clean_trace))
                if axis_mode in {"real", "phase"}:
                    max_abs = max(abs(x_lo), abs(x_hi), 1e-3)
                    ascan.setXRange(-max_abs * 1.1, max_abs * 1.1, padding=0.0)
                else:
                    ascan.setXRange(0.0, max(x_hi * 1.1, 1e-3), padding=0.0)

            valid_mask = (clean_depth >= 0.2) & (clean_depth <= max_depth_m)
            if not np.any(valid_mask):
                self._last_peak_depth_m = None
                for attr in ("_bscan_peak_line", "_bscan_ascan_peak_line"):
                    item = getattr(self, attr, None)
                    if item is not None:
                        item.hide()
                dot = getattr(self, "_bscan_ascan_peak_dot", None)
                if dot is not None:
                    dot.hide()
                return

            valid_depths = clean_depth[valid_mask]
            valid_amps = amp_for_peak[valid_mask]
            peak_idx = int(np.argmax(valid_amps))
            peak_depth = float(valid_depths[peak_idx])
            peak_x = float(clean_trace[valid_mask][peak_idx])
            self._last_peak_depth_m = peak_depth

            bscan_line = getattr(self, "_bscan_peak_line", None)
            if bscan_line is not None:
                bscan_line.setValue(peak_depth)
                if hasattr(bscan_line, "label") and bscan_line.label is not None:
                    bscan_line.label.setFormat(f"▲ PEAK: {peak_depth:.2f}m")
                bscan_line.show()

            ascan_line = getattr(self, "_bscan_ascan_peak_line", None)
            if ascan_line is not None:
                ascan_line.setValue(peak_depth)
                ascan_line.show()

            dot = getattr(self, "_bscan_ascan_peak_dot", None)
            if dot is not None:
                dot.setData(x=[peak_x], y=[peak_depth])
                dot.show()
        except Exception:  # noqa: BLE001
            self._hide_bscan_peak_and_ascan()

    def _draw_bscan_heatmap_from_history(self) -> bool:
        """Render B-scan heatmap and synchronized Live A-Scan from cached history."""
        self._ensure_bscan_plot_items()
        target_depth = float(self._bscan_max_depth_m.value()) if hasattr(self, "_bscan_max_depth_m") else 3.0
        self._apply_bscan_depth_range(target_depth)

        display_key = self._pick_bscan_display_key()
        if display_key is None:
            return False

        history = self._bscan_history_by_combo.get(display_key)
        depth_axis = self._bscan_depth_axis_by_combo.get(display_key)
        if not history or depth_axis is None:
            return False

        sweeps = apply_mean_ascan_subtraction(
            history,
            enabled=bool(self._bscan_subtract_mean_ascan.isChecked()),
        )
        if sweeps.size == 0:
            return False

        depth_min = float(np.min(depth_axis))
        depth_max = float(np.max(depth_axis))
        depth_span = max(depth_max - depth_min, 1e-6)
        sweep_count = sweeps.shape[0]
        sweep_width = float(max(sweep_count, 1))
        x_min = 0.5
        x_max = x_min + sweep_width

        axis_mode = self._bscan_axis.currentText()
        image_item = self._bscan_image_item
        image_item.setImage(sweeps.T, autoLevels=False)
        image_item.setRect(QRectF(x_min, depth_min, sweep_width, depth_span))
        image_item.setLookupTable(self._bscan_lookup_table(axis_mode))
        image_item.setLevels(self._bscan_levels(sweeps, axis_mode))
        image_item.show()

        self._bscan_plot.setXRange(x_min, x_max, padding=0.02)
        self._apply_bscan_depth_range(target_depth)
        self._bscan_plot.setTitle(
            f"B-Scan in{display_key[0]}/out{display_key[1]} | sweeps={sweep_count}",
            size="9pt",
        )

        # Update synchronized Live A-Scan from the latest sweep
        self._update_bscan_live_ascan(sweeps[-1], depth_axis, axis_mode, target_depth)
        return True

    def _sync_bscan_history_from_results(self) -> None:
        """Rebuild B-scan history cache when live params or inputs changed."""
        self._advance_bscan_floor_to_cpp_window()
        signature = self._bscan_signature()
        if signature == self._bscan_render_signature:
            return
        self._rebuild_bscan_history_from_results()
        self._bscan_render_signature = signature

    def _bscan_signature(self) -> tuple[object, ...]:
        """Build state signature for B-scan history cache invalidation."""
        live_config = self._live_processing_config()
        result_history = list(self._result_history)
        return build_bscan_signature(
            live_config=live_config,
            subtract_mean_ascan_enabled=bool(self._bscan_subtract_mean_ascan.isChecked()),
            result_history=result_history,
            history_limit=self._bscan_history_limit,
            floor_collection_id=self._bscan_history_floor_collection_id,
        )

    def _rebuild_bscan_history_from_results(self) -> None:
        """Recompute B-scan history cache from results history buffer."""
        result_history = list(self._result_history)
        history_by_combo, depth_axis_by_combo = rebuild_bscan_history_from_results(
            result_history=result_history,
            history_limit=self._bscan_history_limit,
            floor_collection_id=self._bscan_history_floor_collection_id,
        )
        self._bscan_history_by_combo = history_by_combo
        self._bscan_depth_axis_by_combo = depth_axis_by_combo

    def _pick_bscan_display_key(self) -> tuple[int, int] | None:
        """Choose combo history key to render."""
        requested_key = self._requested_bscan_display_key()
        display_key = pick_bscan_display_key(
            self._bscan_history_by_combo,
            preferred_key=requested_key,
        )
        available_keys = sorted(self._bscan_history_by_combo.keys())
        if requested_key is not None and requested_key != display_key and available_keys:
            combo_signature = ",".join(f"{input_pos}:{output_pos}" for input_pos, output_pos in available_keys)
            details = "\n".join(
                f"- in{input_pos}/out{output_pos}"
                for input_pos, output_pos in available_keys
            )
            self._log_warning(
                f"B-scan display combo in{requested_key[0]}/out{requested_key[1]} is not available; "
                f"rendering in{display_key[0]}/out{display_key[1]} instead.",
                details=details,
                once_key=(
                    f"bscan_requested_combo_missing_{requested_key[0]}_{requested_key[1]}_"
                    f"{combo_signature}"
                ),
            )
            return display_key
        if display_key is not None and len(available_keys) > 1:
            if requested_key == display_key:
                return display_key
            combo_signature = ",".join(f"{input_pos}:{output_pos}" for input_pos, output_pos in available_keys)
            details = "\n".join(
                f"- in{input_pos}/out{output_pos}"
                for input_pos, output_pos in available_keys
            )
            self._log(
                f"B-scan auto-selected combo in{display_key[0]}/out{display_key[1]} because multiple combos are available.",
                once_key=f"bscan_auto_display_{combo_signature}",
            )
            self._log_warning(
                "B-scan has multiple combo histories but the UI currently renders only one at a time.",
                details=details,
                once_key=f"bscan_multi_combo_warning_{combo_signature}",
            )
        return display_key

    def _requested_bscan_display_key(self) -> tuple[int, int] | None:
        """Return the matrix-radar B-scan display combo requested by the GUI."""
        if not (
            hasattr(self, "_is_matrix_radar_model_selected")
            and self._is_matrix_radar_model_selected()
            and hasattr(self, "_single_combo_input")
            and hasattr(self, "_single_combo_output")
        ):
            return None

        input_text = self._single_combo_input.text().strip()
        output_text = self._single_combo_output.text().strip()
        if not input_text or not output_text:
            return None

        try:
            return int(input_text), int(output_text)
        except ValueError:
            return None

    def _bscan_lookup_table(self, axis_mode: str) -> np.ndarray:
        """Return lookup table for current B-scan axis mode."""
        return bscan_lookup_table(axis_mode)

    @staticmethod
    def _build_lut(stops: list[str], *, size: int = 256) -> np.ndarray:
        """Backward-compatible wrapper around LUT builder."""
        return build_lut(stops, size=size)

    @staticmethod
    def _bscan_levels(sweeps: np.ndarray, axis_mode: str) -> tuple[float, float]:
        """Return display levels for B-scan image."""
        return bscan_levels(sweeps, axis_mode)

    def _clear_bscan_plot_history(self) -> None:
        """Drop cached B-scan history and invalidate cache signature."""
        self._bscan_history_by_combo.clear()
        self._bscan_depth_axis_by_combo.clear()
        self._bscan_render_signature = None
        image_item = getattr(self, "_bscan_image_item", None)
        if image_item is not None:
            image_item.hide()
        self._hide_bscan_peak_and_ascan()

    def _advance_bscan_floor_to_cpp_window(self) -> None:
        """Clamp B-scan source history to C++ available replay window."""
        if not self._result_history:
            return

        cpp_window_limit = min(
            int(self._defaults_config.rings.preprocessed.capacity),
            int(self._defaults_config.rings.results.capacity),
        )
        cpp_window_limit = max(1, cpp_window_limit)
        latest_collection_id = int(self._result_history[-1].collection_id)
        current_floor = int(self._bscan_history_floor_collection_id)

        # Collection ids restart from 1 on new C++ run; release floor only while
        # acquisition is running, so manual "remove last" behavior in stopped mode
        # remains deterministic.
        if latest_collection_id < current_floor and self._supervisor.is_running():
            self._bscan_history_floor_collection_id = 0
            current_floor = 0

        floor_candidate = max(0, latest_collection_id - cpp_window_limit)
        if floor_candidate > current_floor:
            self._bscan_history_floor_collection_id = floor_candidate

    def _ensure_phase_view_box(self) -> pg.ViewBox:
        """Create or return secondary right-axis ViewBox for phase curves."""
        plot_item = self._bscan_plot.getPlotItem()
        phase_view_box = self._phase_viewbox
        if phase_view_box is None:
            phase_view_box = pg.ViewBox()
            self._phase_viewbox = phase_view_box
            plot_item.scene().addItem(phase_view_box)
            plot_item.getAxis("right").linkToView(phase_view_box)
            phase_view_box.setXLink(plot_item.vb)
            plot_item.vb.sigResized.connect(self._update_phase_view_box_geometry)
        self._update_phase_view_box_geometry()
        return phase_view_box

    def _update_phase_view_box_geometry(self) -> None:
        """Keep right-axis ViewBox geometry in sync with main plot ViewBox."""
        phase_view_box = self._phase_viewbox
        if phase_view_box is None:
            return
        plot_item = self._bscan_plot.getPlotItem()
        phase_view_box.setGeometry(plot_item.vb.sceneBoundingRect())
        phase_view_box.linkedViewChanged(plot_item.vb, phase_view_box.XAxis)

    def _clear_phase_overlay(self) -> None:
        """Remove all phase curves from secondary ViewBox."""
        self._trace_phase_plot.clear()

    def _disable_phase_axis(self) -> None:
        """Hide right axis and clear phase overlay when phase is not rendered."""
        self._clear_phase_overlay()
