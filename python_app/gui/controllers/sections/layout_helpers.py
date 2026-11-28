"""Shared layout helpers for section builders (compact single-column for 800x480)."""

from __future__ import annotations

from typing import TypeAlias

from PyQt6.QtWidgets import QFormLayout, QSizePolicy, QWidget


FormLabel: TypeAlias = str | QWidget
FormRow: TypeAlias = QWidget | tuple[FormLabel, QWidget]


def build_two_column_form_widget(
    parent: QWidget,
    rows: list[FormRow],
    *,
    split_index: int | None = None,  # noqa: ARG001 - kept for API compatibility
) -> QWidget:
    """Build a compact single-column form widget that fits 280px panels without horizontal scroll."""
    panel = QWidget(parent)
    panel.setMinimumWidth(0)
    form = _create_form_layout(panel)

    for row in rows:
        _add_form_row(form, row)
    return panel


def _create_form_layout(parent: QWidget) -> QFormLayout:
    """Create a compact growing form layout for one column."""
    form = QFormLayout(parent)
    form.setContentsMargins(0, 0, 0, 0)
    form.setHorizontalSpacing(6)
    form.setVerticalSpacing(4)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    return form


def _add_form_row(form: QFormLayout, row: FormRow) -> None:
    """Append one form row, ensuring widgets do not force wide horizontal bounds."""
    if isinstance(row, tuple):
        label, field = row
        field.setMinimumWidth(0)
        if field.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Fixed:
            field.setSizePolicy(QSizePolicy.Policy.Expanding, field.sizePolicy().verticalPolicy())
        form.addRow(label, field)
        return
    row.setMinimumWidth(0)
    form.addRow(row)
