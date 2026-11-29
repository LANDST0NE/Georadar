"""Builder for snapshot and storage actions section (split into buttons + storage params)."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
)


def _compact_btn(label: str, *, tooltip: str = "") -> QPushButton:
    """Create compact 2-column button with descender-safe height."""
    btn = QPushButton(label)
    btn.setMinimumWidth(0)
    btn.setMinimumHeight(30)
    btn.setStyleSheet("padding: 4px 6px;")
    btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    if tooltip:
        btn.setToolTip(tooltip)
    return btn


def build_data_actions_buttons_group(owner) -> QGroupBox:
    """Create compact 2-column data action buttons for the Control tab."""
    group = QGroupBox("Data Actions")
    group.setMinimumWidth(0)
    button_grid = QGridLayout(group)
    button_grid.setContentsMargins(6, 8, 6, 6)
    button_grid.setHorizontalSpacing(6)
    button_grid.setVerticalSpacing(6)

    save_button = _compact_btn("Save Data", tooltip="Save Dataset")
    save_button.clicked.connect(owner._save_snapshot)

    save_vna_json_button = _compact_btn(
        "Save JSON",
        tooltip="Export one S21 VNA-history JSON per combo from the preprocessed stage (S11 is not included).",
    )
    save_vna_json_button.clicked.connect(owner._save_vna_history_json)

    remove_last_button = _compact_btn("Del Last", tooltip="Remove Last Measurement")
    remove_last_button.clicked.connect(owner._remove_last_runtime_history)

    capture_tmp_reference_button = _compact_btn("Capture Ref", tooltip="Capture Tmp Reference")
    capture_tmp_reference_button.clicked.connect(owner._capture_tmp_reference)

    record_button = _compact_btn(
        "Start + Record",
        tooltip="Start the run (if stopped) and save the next N measurements to the path/name in Params.",
    )
    record_button.clicked.connect(owner._start_run_with_recording)

    button_grid.addWidget(save_button, 0, 0)
    button_grid.addWidget(save_vna_json_button, 0, 1)
    button_grid.addWidget(remove_last_button, 1, 0)
    button_grid.addWidget(capture_tmp_reference_button, 1, 1)
    button_grid.addWidget(record_button, 2, 0, 1, 2)
    button_grid.setColumnStretch(0, 1)
    button_grid.setColumnStretch(1, 1)
    return group


def build_data_storage_group(owner) -> QGroupBox:
    """Create compact storage path/name/count fields for the Params tab."""
    group = QGroupBox("Storage")
    group.setMinimumWidth(0)
    form = QFormLayout(group)
    form.setContentsMargins(6, 6, 6, 6)
    form.setHorizontalSpacing(6)
    form.setVerticalSpacing(5)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

    data_defaults = owner._gui_defaults.data_actions

    owner._save_count = QSpinBox()
    owner._save_count.setMinimumWidth(0)
    owner._save_count.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    owner._save_count.setMinimum(1)
    owner._save_count.setMaximum(10_000)
    owner._save_count.setValue(int(data_defaults.save_count))

    owner._record_count = QSpinBox()
    owner._record_count.setMinimumWidth(0)
    owner._record_count.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    owner._record_count.setMinimum(1)
    owner._record_count.setMaximum(1_000_000)
    owner._record_count.setValue(int(data_defaults.record_count))

    owner._save_path_input = QLineEdit(str(data_defaults.save_path))
    owner._save_path_input.setMinimumWidth(0)
    owner._save_path_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    browse_button = QPushButton("...")
    browse_button.setFixedWidth(26)
    browse_button.setMinimumHeight(26)
    browse_button.setToolTip("Browse save directory")
    browse_button.clicked.connect(owner._browse_save_path)
    path_row = QHBoxLayout()
    path_row.setContentsMargins(0, 0, 0, 0)
    path_row.setSpacing(4)
    path_row.addWidget(owner._save_path_input, stretch=1)
    path_row.addWidget(browse_button)

    owner._save_name_input = QLineEdit(str(data_defaults.save_name))
    owner._save_name_input.setMinimumWidth(0)
    owner._save_name_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    form.addRow("Save N", owner._save_count)
    form.addRow("Rec N", owner._record_count)
    form.addRow("Path", path_row)
    form.addRow("Name", owner._save_name_input)
    return group


def build_data_actions_group(owner) -> QGroupBox:
    """Backward-compatible combined data actions section."""
    group = QGroupBox("Data Actions")
    layout = QVBoxLayout(group)
    layout.setSpacing(6)
    layout.addWidget(build_data_actions_buttons_group(owner))
    layout.addWidget(build_data_storage_group(owner))
    return group
