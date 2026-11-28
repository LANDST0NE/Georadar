"""Composable UI section builders used by AppWindow UI mixin."""

from python_app.gui.controllers.sections.data_actions_section import (
    build_data_actions_buttons_group,
    build_data_actions_group,
    build_data_storage_group,
)
from python_app.gui.controllers.sections.primary_actions_section import build_primary_actions_group
from python_app.gui.controllers.sections.preprocess_summary_section import build_preprocess_summary_group
from python_app.gui.controllers.sections.processing_section import build_processing_group
from python_app.gui.controllers.sections.radar_section import build_radar_group
from python_app.gui.controllers.sections.switch_section import build_switch_group

__all__ = [
    "build_data_actions_buttons_group",
    "build_data_actions_group",
    "build_data_storage_group",
    "build_primary_actions_group",
    "build_preprocess_summary_group",
    "build_processing_group",
    "build_radar_group",
    "build_switch_group",
]
