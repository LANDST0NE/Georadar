"""Kamil ADC reference-channel acquisition.

Layered into small, single-responsibility modules:

* :mod:`~python_app.hardware_full.kamil_adc.protocol` — TTY wire format → aligned
  :class:`RawSweep` (pure, incremental parser).
* :mod:`~python_app.hardware_full.kamil_adc.processing` — reference-phase
  frequency axis, amplitude normalization, crop + resample to a fixed grid (pure).
* :mod:`~python_app.hardware_full.kamil_adc.tty_reader` — background thread that
  drains the TTY and publishes the latest sweep.
* :mod:`~python_app.hardware_full.kamil_adc.service` — collector process lifecycle
  and ``acquire() -> SweepResult``.
* :mod:`~python_app.hardware_full.kamil_adc.laser` — pre-acquisition laser setup.
"""

from python_app.hardware_full.kamil_adc.laser import apply_kamil_adc_laser_control
from python_app.hardware_full.kamil_adc.processing import (
    KamilAdcProcessingParams,
    KamilAdcSweepProcessor,
)
from python_app.hardware_full.kamil_adc.protocol import (
    KamilAdcStreamParser,
    RawSweep,
)
from python_app.hardware_full.kamil_adc.service import KamilAdcService
from python_app.hardware_full.kamil_adc.tty_reader import KamilAdcTtyReader

__all__ = [
    "KamilAdcProcessingParams",
    "KamilAdcService",
    "KamilAdcStreamParser",
    "KamilAdcSweepProcessor",
    "KamilAdcTtyReader",
    "RawSweep",
    "apply_kamil_adc_laser_control",
]
