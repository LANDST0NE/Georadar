"""Models used by synchronized multi-device LibreVNA acquisition."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np


def normalize_master_stimulus_ports(master_stimulus_ports: Sequence[int]) -> tuple[int, ...]:
    """Validate master stimulus ports and return them as a tuple of ints.

    Ports may only be 1 and/or 2, with no duplicates and at least one entry. This
    is the single source of truth shared by the protocol builder, the controller,
    and the cycle collector so the rule cannot drift between call sites.
    """
    stimulus_ports = tuple(int(port) for port in master_stimulus_ports)
    if not stimulus_ports:
        raise ValueError("master_stimulus_ports must not be empty")
    if len(stimulus_ports) > 2 or set(stimulus_ports) - {1, 2}:
        raise ValueError("master_stimulus_ports may contain only ports 1 and 2")
    if len(set(stimulus_ports)) != len(stimulus_ports):
        raise ValueError("master_stimulus_ports must not contain duplicates")
    return stimulus_ports


@dataclass(frozen=True, slots=True)
class SweepConfiguration:
    """User-facing configuration for one VNA sweep."""

    start_hz: int
    stop_hz: int
    points: int
    if_bandwidth: int
    power_dbm: float
    dwell_us: int = 0


@dataclass(slots=True)
class SweepMeasurementResult:
    """Measured synchronized sweep for one active master output port."""

    frequencies_hz: np.ndarray
    s_parameters: dict[str, np.ndarray]
