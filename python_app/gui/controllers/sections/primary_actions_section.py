"""Builder for pinned primary action controls (2-column compact for 800x480)."""

from __future__ import annotations

from PyQt6.QtWidgets import QGridLayout, QGroupBox, QPushButton, QSizePolicy


def _expanding_button(label: str, *, tooltip: str = "") -> QPushButton:
    """Create horizontally expanding compact action button with descender-safe height."""
    button = QPushButton(label)
    button.setMinimumWidth(0)
    button.setMinimumHeight(30)
    button.setStyleSheet("padding: 4px 6px;")
    button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    if tooltip:
        button.setToolTip(tooltip)
    return button


def build_primary_actions_group(owner) -> QGroupBox:
    """Create 2-column action block combining pipeline and hardware actions."""
    group = QGroupBox("Actions")
    group.setMinimumWidth(0)
    layout = QGridLayout(group)
    layout.setContentsMargins(6, 8, 6, 6)
    layout.setHorizontalSpacing(6)
    layout.setVerticalSpacing(6)

    start_button = _expanding_button("Start", tooltip="Start continuous scanning")
    start_button.clicked.connect(owner._start_run)
    layout.addWidget(start_button, 0, 0)

    stop_button = _expanding_button("Stop", tooltip="Stop scanning")
    stop_button.clicked.connect(owner._stop_run)
    layout.addWidget(stop_button, 0, 1)

    single_button = _expanding_button("Single", tooltip="Single Capture")
    single_button.clicked.connect(owner._start_single_capture)
    layout.addWidget(single_button, 1, 0)

    apply_radar_button = _expanding_button("Apply Radar", tooltip="Apply radar settings")
    apply_radar_button.clicked.connect(owner._apply_radar_settings)
    layout.addWidget(apply_radar_button, 1, 1)

    load_config_button = _expanding_button("Load Cfg", tooltip="Load Config")
    load_config_button.clicked.connect(owner._load_config_from_dialog)
    layout.addWidget(load_config_button, 2, 0)

    save_config_button = _expanding_button("Save Cfg", tooltip="Save Config")
    save_config_button.clicked.connect(owner._save_current_config)
    layout.addWidget(save_config_button, 2, 1)

    preprocess_button = _expanding_button("Preprocess", tooltip="Open Preprocessing panel")
    preprocess_button.clicked.connect(owner._open_preprocess_panel)
    layout.addWidget(preprocess_button, 3, 0)

    clear_history_button = _expanding_button("Clear Hist", tooltip="Clear Runtime History")
    clear_history_button.clicked.connect(owner._clear_all_runtime_history)
    layout.addWidget(clear_history_button, 3, 1)

    layout.setColumnStretch(0, 1)
    layout.setColumnStretch(1, 1)
    return group
