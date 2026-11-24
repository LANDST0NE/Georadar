"""Collect complete synchronized sweep cycles from already-running devices."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import logging
import queue
import threading
import time

import numpy as np

from python_app.hardware_full.librevna_multi_device_driver.exceptions import (
    TransientCollectionError,
)
from python_app.hardware_full.librevna_multi_device_driver.models import (
    SweepConfiguration,
    SweepMeasurementResult,
    normalize_master_stimulus_ports,
)
from python_app.hardware_full.librevna_multi_device_driver.protocol import (
    PacketType,
    ParsedVnaDatapoint,
    find_receiver_value,
    parse_vna_datapoint_payload,
)
from python_app.hardware_full.librevna_multi_device_driver.transport import LibreVnaUsbBulkConnection

logger = logging.getLogger(__name__)

LIBREVNA_NATIVE_SWEEP_TIMEOUT_SECONDS = 1.5

# Hard upper bound on how long one full sweep cycle is allowed to take from
# the moment the collection thread enters its loop. Even a device that keeps
# streaming valid-looking datapoints will be abandoned once this deadline
# elapses, so the caller's recovery loop can re-open it instead of waiting
# forever. Kept comfortably above the worst real-world cycle (≈ points / IFBW).
_MAX_FULL_CYCLE_SECONDS = 8.0

# Maximum time we let collection threads linger after `stop_collection_requested`
# has been set. They are all daemon threads and self-poll the flag every
# ~0.2 s, so a 2 s grace period is generous. Past this point we stop joining
# and let the orphan thread die when the producer process exits.
_THREAD_JOIN_TIMEOUT_SECONDS = 2.0

# Floor for the cross-device cycle-0 alignment tolerance (see
# _CrossDeviceCycleSynchronizer). Keeps the tolerance sane for very fast sweeps
# where points/IF-bandwidth would otherwise estimate a sub-millisecond cycle.
_MIN_CYCLE_ALIGNMENT_TOLERANCE_SECONDS = 0.5e-3

# Below this magnitude a master reference value is treated as a corrupt incident
# signal rather than a real measurement: dividing by it would explode the
# S-parameter into noise. Mirrors the single-device C++ driver's reference guard.
_MIN_REFERENCE_MAGNITUDE = 1e-12

# A dropped USB frame leaves a single sweep point undelivered. Instead of
# abandoning the whole cycle and re-arming the hardware (a multi-second stall),
# we keep every delivered point and emit the few missing ones as zero. This caps
# that tolerance: once more than this fraction of a trace's points are
# unmeasurable, the loss is no longer a stray dropped frame but a genuine fault,
# so the cycle is rejected for proper recovery rather than returned as a
# mostly-zero trace.
_MAX_ZERO_FILLED_POINTS_FRACTION = 0.05


class _DeviceCollectionState:
    """Mutable per-device flag marking that this device's capture has finished.

    A device finishes when its final requested sweep cycle closes — either every
    point of that cycle was delivered, or the free-running hardware sweep wrapped
    back to point 0, proving the still-missing points are dropped frames that will
    never arrive. The collector thread polls this flag so a gap ends the cycle at
    the wrap instead of stalling until the no-progress timeout fires; the missing
    points are zero-filled when the S-parameters are computed.
    """

    __slots__ = ("last_cycle_closed",)

    def __init__(self) -> None:
        self.last_cycle_closed = False


class _CrossDeviceCycleSynchronizer:
    """Confirm every device thread anchors cycle 0 on the SAME physical sweep.

    The devices are hardware-trigger synchronized, so they emit ``point_index==0``
    at the same physical instant. After a host-side queue drain, however, a sweep
    wrap can slip between the per-device drains, leaving one collector anchored to
    physical sweep N and another to N+1. Their reference and measurement would then
    be divided across different sweeps, producing a whole-trace random-phase result
    (the reported "noise sweep").

    Each collector calls :meth:`confirm_aligned_cycle_zero` the moment it observes
    its first ``point_index==0``, passing the host monotonic time it saw that wrap,
    and the calls rendezvous at a :class:`threading.Barrier`. Because the wrap is
    physically simultaneous, aligned threads observe it within host-latency jitter
    of one another, while an off-by-one thread is ~one sweep period away. If the
    spread of anchor times exceeds ``alignment_tolerance_seconds`` the alignment is
    rejected, so the caller re-drains and re-collects instead of emitting noise.

    A single device (no slaves) trivially aligns. If a peer never reaches the
    barrier within ``rendezvous_timeout_seconds`` the barrier breaks and every
    waiting thread reports "not aligned", which the caller also treats as a
    transient failure to retry.
    """

    def __init__(
        self,
        *,
        device_count: int,
        alignment_tolerance_seconds: float,
        rendezvous_timeout_seconds: float,
    ) -> None:
        """Create a one-shot synchronizer for ``device_count`` collector threads."""
        self._barrier = threading.Barrier(max(1, int(device_count)))
        self._alignment_tolerance_seconds = float(alignment_tolerance_seconds)
        self._rendezvous_timeout_seconds = float(rendezvous_timeout_seconds)
        self._lock = threading.Lock()
        self._anchor_times: list[float] = []
        self._is_aligned = False

    def confirm_aligned_cycle_zero(self, anchor_monotonic_seconds: float) -> bool:
        """Block until every device reported cycle 0; return whether all agree.

        Returns ``True`` only when all devices anchored within the tolerance (same
        physical sweep). Returns ``False`` on misalignment or if the rendezvous
        times out / breaks.
        """
        with self._lock:
            self._anchor_times.append(anchor_monotonic_seconds)
        try:
            arrival_index = self._barrier.wait(timeout=self._rendezvous_timeout_seconds)
            # Exactly one thread computes the verdict; the second rendezvous
            # publishes it to every thread before any of them reads it.
            if arrival_index == 0:
                spread_seconds = max(self._anchor_times) - min(self._anchor_times)
                self._is_aligned = spread_seconds <= self._alignment_tolerance_seconds
            self._barrier.wait(timeout=self._rendezvous_timeout_seconds)
        except threading.BrokenBarrierError:
            return False
        return self._is_aligned


def _expected_sweep_cycle_seconds(point_count: int, stage_count: int, if_bandwidth_hz: float) -> float:
    """Return a conservative LOWER bound on one sweep cycle's wall-clock duration.

    Every frequency point is measured once per excitation stage (one stage per
    active master port), each taking at least one IF integration period
    (1 / IF-bandwidth). Real sweeps are longer because of per-point settling/LO
    overhead, so this underestimates — which is exactly what the cycle-alignment
    tolerance wants (a tolerance safely below a true one-sweep off-by-one).
    Measured anchor: 751 points x 2 stages at 50 kHz -> 30 ms here vs a real
    ~150 ms sweep.
    """
    return (int(point_count) * max(1, int(stage_count))) / max(1.0, float(if_bandwidth_hz))


def _is_transient_collection_error(error: BaseException) -> bool:
    """Return whether a collection error is recoverable without a USB reopen.

    Timeouts (no-progress / cycle / cycle-start guards) and explicit transient
    errors mean the devices are still alive and only this cycle was lost. A
    genuine transport failure (surfaced as a plain RuntimeError from the USB
    layer) is fatal and must fall through to the heavy recovery path.
    """
    return isinstance(error, (TransientCollectionError, TimeoutError))


def collect_complete_running_sweep_cycles(
    *,
    master_device_connection: LibreVnaUsbBulkConnection,
    slave_device_connections: Sequence[LibreVnaUsbBulkConnection],
    active_sweep_configuration: SweepConfiguration,
    cycle_count: int,
    master_stimulus_ports: Sequence[int],
    datapoint_timeout_seconds: float | None = None,
) -> SweepMeasurementResult:
    """Collect complete cycles from an already-running synchronized sweep."""
    cycle_count = int(cycle_count)
    if cycle_count < 1:
        raise ValueError("cycle_count must be >= 1")
    stimulus_ports = normalize_master_stimulus_ports(master_stimulus_ports)
    stage_by_master_port = {port: stage for stage, port in enumerate(stimulus_ports)}

    all_device_connections = [master_device_connection, *slave_device_connections]
    point_count = active_sweep_configuration.points
    # Seed the frequency axis with the configured linear sweep grid so a point the
    # master never delivers still carries its correct frequency instead of a 0 Hz
    # hole. Every delivered point overwrites its slot with the device-reported
    # frequency, which lands on this same grid.
    if point_count > 1:
        frequencies_hz = np.linspace(
            float(active_sweep_configuration.start_hz),
            float(active_sweep_configuration.stop_hz),
            point_count,
            dtype=np.float64,
        )
    else:
        frequencies_hz = np.array([float(active_sweep_configuration.start_hz)], dtype=np.float64)
    master_reference_measurements_by_port = {
        port: np.full((cycle_count, point_count), np.nan + 1j * np.nan, dtype=complex)
        for port in stimulus_ports
    }
    raw_receiver_measurements_by_s_parameter = {
        name: np.full((cycle_count, point_count), np.nan + 1j * np.nan, dtype=complex)
        for name in build_forward_s_parameter_names(len(slave_device_connections), stimulus_ports)
    }

    collection_errors: list[Exception] = []
    datapoint_counts_by_device_serial = {
        device_connection.serial_number: 0
        for device_connection in all_device_connections
    }
    rejected_datapoint_counts_by_device_serial = {
        device_connection.serial_number: 0
        for device_connection in all_device_connections
    }

    # In-band frequency gate. A misframed CRC-less datapoint that still parses
    # carries an essentially random 64-bit frequency, which almost never lands in
    # the swept band, so this rejects corrupt points cheaply. One frequency step of
    # margin keeps every legitimate point (which lies within [start, stop]).
    band_low_hz = float(min(active_sweep_configuration.start_hz, active_sweep_configuration.stop_hz))
    band_high_hz = float(max(active_sweep_configuration.start_hz, active_sweep_configuration.stop_hz))
    frequency_step_hz = (band_high_hz - band_low_hz) / (point_count - 1) if point_count > 1 else band_high_hz
    band_low_hz -= frequency_step_hz
    band_high_hz += frequency_step_hz
    stop_collection_requested = threading.Event()
    if datapoint_timeout_seconds is None:
        datapoint_timeout_seconds = LIBREVNA_NATIVE_SWEEP_TIMEOUT_SECONDS
    else:
        datapoint_timeout_seconds = max(0.5, float(datapoint_timeout_seconds))

    # Upper bound on how long we wait for the first cycle-start datapoint
    # (point_index==0). Without it, a device that keeps streaming non-zero
    # indices but never wraps (e.g. after a misconfigured sweep restart)
    # would refresh `last_datapoint_timestamp` on every incoming packet and
    # stall capture indefinitely.
    cycle_start_guard_seconds = max(2.0, datapoint_timeout_seconds * 4.0)

    # Cross-device cycle-0 alignment. The off-by-one race (master anchored to a
    # different physical sweep than a slave) shows up as anchor-time spreads on the
    # order of one sweep period, whereas aligned anchors differ only by host
    # latency jitter. The tolerance is half of a conservative LOWER bound on the
    # sweep period: every frequency point is measured once per excitation stage
    # (one stage per active master port), and the real period is strictly larger
    # still because point_count*stage_count/IF-bandwidth ignores per-point settling
    # overhead. That keeps the tolerance well below a true off-by-one yet well above
    # host jitter. (Measured anchor: 751 points x 2 stages at 50 kHz IF -> a real
    # ~150 ms sweep; this estimates 30 ms, tolerance 15 ms, so an off-by-one of
    # ~150 ms is flagged with ~10x margin and ~1 ms jitter clears it with ~7x.)
    # A spread above tolerance is rejected and retried, never silently emitted.
    stage_count = max(1, len(stimulus_ports))
    expected_cycle_seconds = _expected_sweep_cycle_seconds(
        point_count, stage_count, active_sweep_configuration.if_bandwidth
    )
    cycle_alignment_tolerance_seconds = max(
        _MIN_CYCLE_ALIGNMENT_TOLERANCE_SECONDS, 0.5 * expected_cycle_seconds
    )
    # Keep the rendezvous timeout below the collector join deadline: if a device
    # stops streaming, the threads waiting at the barrier then break and exit with
    # a transient error (cheap re-collect) instead of being orphaned into the
    # "failed to stop" path that forces a USB reopen. It still allows several sweep
    # periods for the slowest device to reach its first point 0 after a drain.
    cycle_rendezvous_timeout_seconds = min(
        0.9 * _THREAD_JOIN_TIMEOUT_SECONDS, max(1.0, 5.0 * expected_cycle_seconds)
    )
    cycle_synchronizer = _CrossDeviceCycleSynchronizer(
        device_count=len(all_device_connections),
        alignment_tolerance_seconds=cycle_alignment_tolerance_seconds,
        rendezvous_timeout_seconds=cycle_rendezvous_timeout_seconds,
    )
    cycle_misalignment_reported = threading.Event()

    def report_cycle_misalignment() -> None:
        """Record a transient misalignment once and stop all collector threads."""
        if not cycle_misalignment_reported.is_set():
            cycle_misalignment_reported.set()
            logger.warning(
                "Cross-device cycle-0 misalignment detected (tolerance %.3f ms); "
                "rejecting collection for retry",
                cycle_alignment_tolerance_seconds * 1e3,
            )
            collection_errors.append(
                TransientCollectionError(
                    "Cross-device cycle-0 misalignment: master reference and slave "
                    "measurement would span different sweeps"
                )
            )
        stop_collection_requested.set()

    def collect_datapoints_from_device(
        device_connection: LibreVnaUsbBulkConnection,
        handle_datapoint: Callable[[ParsedVnaDatapoint], bool],
        device_state: _DeviceCollectionState,
    ) -> None:
        """Read datapoints from one device until its cycle closes or a timeout fires.

        Runs on a worker thread. Each datapoint is offered to ``handle_datapoint``,
        which returns whether it was consumed; only consumed datapoints count toward
        progress and refresh the no-progress timeout. The loop ends when every
        requested point has arrived, when ``device_state.last_cycle_closed`` is set
        (the sweep wrapped past the final cycle, so any remaining points are dropped
        frames), or when a timeout/transport error is recorded — in which case
        ``stop_collection_requested`` is set so the other collector threads stop too.
        """
        datapoints_received = 0
        expected_datapoint_count = cycle_count * point_count
        loop_start_timestamp = time.monotonic()
        # Tracks the last time we actually accepted a datapoint into the cycle.
        # Crucially, *not* updated on rejected datapoints — a device that keeps
        # streaming valid-looking frames the handler ignores (e.g. waiting on
        # point_index=0, or after cycle_count has been reached) must still hit
        # the per-device timeout and trigger recovery instead of looping forever.
        last_consumed_timestamp = loop_start_timestamp
        has_consumed_any_datapoint = False

        while datapoints_received < expected_datapoint_count:
            if stop_collection_requested.is_set():
                return

            if device_state.last_cycle_closed:
                # The sweep wrapped past the final requested cycle: its window is
                # closed, so any points still missing are dropped frames, not points
                # in flight. Finish now and let them be zero-filled downstream
                # instead of waiting out the no-progress timeout.
                return

            now = time.monotonic()
            remaining_timeout_seconds = (last_consumed_timestamp + datapoint_timeout_seconds) - now
            if remaining_timeout_seconds <= 0:
                logger.warning(
                    "No usable datapoints from %s for %.1fs (received %d/%d); aborting collection",
                    device_connection.serial_number,
                    datapoint_timeout_seconds,
                    datapoints_received,
                    expected_datapoint_count,
                )
                collection_errors.append(
                    TimeoutError(
                        f"No usable datapoints from {device_connection.serial_number} for "
                        f"{datapoint_timeout_seconds:.1f} s "
                        f"(received {datapoints_received}/{expected_datapoint_count})"
                    )
                )
                stop_collection_requested.set()
                return

            if not has_consumed_any_datapoint and (now - loop_start_timestamp) > cycle_start_guard_seconds:
                logger.warning(
                    "Device %s streamed datapoints but never reached point_index=0 within %.1fs; "
                    "aborting collection",
                    device_connection.serial_number,
                    cycle_start_guard_seconds,
                )
                collection_errors.append(
                    TimeoutError(
                        f"Device {device_connection.serial_number} streamed datapoints but never "
                        f"reached point_index=0 within {cycle_start_guard_seconds:.1f} s "
                        f"(sweep cycle did not restart)"
                    )
                )
                stop_collection_requested.set()
                return

            # Hard wallclock deadline for the entire cycle. Even if every
            # datapoint refreshes `last_consumed_timestamp` and the per-packet
            # timeout never trips, we still bail out once the cycle has dragged
            # on for too long — this is the safety net the per-device timeout
            # cannot provide by itself.
            if (now - loop_start_timestamp) > _MAX_FULL_CYCLE_SECONDS:
                logger.warning(
                    "Device %s did not finish a sweep cycle within %.1fs (received %d/%d); "
                    "aborting collection",
                    device_connection.serial_number,
                    _MAX_FULL_CYCLE_SECONDS,
                    datapoints_received,
                    expected_datapoint_count,
                )
                collection_errors.append(
                    TimeoutError(
                        f"Device {device_connection.serial_number} did not finish a sweep cycle "
                        f"within {_MAX_FULL_CYCLE_SECONDS:.1f} s "
                        f"(received {datapoints_received}/{expected_datapoint_count})"
                    )
                )
                stop_collection_requested.set()
                return

            try:
                packet_type, payload = device_connection.receive_packet(
                    timeout_seconds=min(1.0, remaining_timeout_seconds)
                )
            except (queue.Empty, TimeoutError) as exc:
                if stop_collection_requested.is_set():
                    return
                if isinstance(exc, queue.Empty):
                    continue
                logger.warning(
                    "Timed out receiving datapoint from %s; aborting collection: %s",
                    device_connection.serial_number,
                    exc,
                )
                collection_errors.append(exc)
                stop_collection_requested.set()
                return
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Error receiving datapoint from %s; aborting collection",
                    device_connection.serial_number,
                    exc_info=exc,
                )
                collection_errors.append(exc)
                stop_collection_requested.set()
                return

            if packet_type != PacketType.VNA_DATAPOINT:
                continue

            parsed_datapoint = parse_vna_datapoint_payload(payload)
            if (
                parsed_datapoint is None
                or not (0 <= parsed_datapoint.point_index < point_count)
                or not (band_low_hz <= parsed_datapoint.frequency_hz <= band_high_hz)
            ):
                # Unparseable, out-of-range index, or out-of-band frequency: almost
                # certainly a corrupt/misframed point. Drop it without refreshing the
                # progress timer so a stream of garbage still trips the timeout.
                rejected_datapoint_counts_by_device_serial[device_connection.serial_number] += 1
                continue

            datapoint_was_consumed = handle_datapoint(parsed_datapoint)
            if datapoint_was_consumed:
                # Only refreshed on accepted datapoints so the no-progress
                # timeout above stays honest about real cycle progress.
                last_consumed_timestamp = time.monotonic()
                has_consumed_any_datapoint = True
                datapoint_counts_by_device_serial[device_connection.serial_number] += 1
                datapoints_received += 1

    def build_cycle_tracking_handler(
        cycle_aware_handler: Callable[[ParsedVnaDatapoint, int], None],
        device_state: _DeviceCollectionState,
    ) -> Callable[[ParsedVnaDatapoint], bool]:
        """Wrap a cycle-aware handler with cross-device cycle tracking.

        Returns a per-datapoint handler that anchors cycle 0 on the first
        ``point_index == 0`` seen, advances the cycle counter on each point-index
        wrap, drops datapoints past ``cycle_count``, and reports whether each
        datapoint was consumed.
        """
        # In steady state the controller leaves the hardware sweep FREE-RUNNING
        # between collections (the unchanged-config fast path only drains the host
        # queues), so the first datapoint each device emits after a drain is some
        # mid-sweep point, not a fresh point 0. Each thread therefore discards
        # until the next observed point_index==0 and anchors cycle 0 there. Because
        # the drain can let a wrap slip between devices, that first point 0 is only
        # accepted once `_CrossDeviceCycleSynchronizer` confirms every device saw
        # point 0 of the SAME physical sweep; a mismatch rejects the collection for
        # a transient retry. From the agreed anchor, each subsequent wrap advances
        # the cycle counter normally.
        cycle_tracking_state = {
            "current_cycle_index": 0,
            "synchronized": False,
        }

        def handle_datapoint(parsed_datapoint: ParsedVnaDatapoint) -> bool:
            """Track the cycle index for one datapoint and dispatch it to the handler.

            Returns ``True`` when the datapoint was consumed (within ``cycle_count``)
            and ``False`` when it was ignored (pre-sync straggler or past the last
            requested cycle).
            """
            current_point_index = parsed_datapoint.point_index

            if not cycle_tracking_state["synchronized"]:
                if current_point_index != 0:
                    return False
                # Candidate cycle 0. Commit it only once every device confirms it
                # observed point 0 of the SAME physical sweep; otherwise reject the
                # whole collection so the caller re-drains and re-collects rather
                # than pairing a reference and measurement from different sweeps.
                if not cycle_synchronizer.confirm_aligned_cycle_zero(time.monotonic()):
                    report_cycle_misalignment()
                    return False
                cycle_tracking_state["synchronized"] = True
                cycle_aware_handler(parsed_datapoint, 0)
                return True

            # A new sweep cycle begins exactly when the point index wraps to 0.
            # Keying on ==0 (rather than "the index decreased") means a corrupt
            # mid-cycle index that slipped past the in-band gate cannot fabricate a
            # spurious wrap and desynchronize the cycle counter.
            if current_point_index == 0:
                cycle_tracking_state["current_cycle_index"] += 1
            current_cycle_index = cycle_tracking_state["current_cycle_index"]
            if current_cycle_index >= cycle_count:
                # The sweep just wrapped past the final requested cycle, closing its
                # collection window. Any of its points we never received are now
                # confirmed dropped frames, not points still in flight, so flag the
                # device done and let the collector thread stop immediately. The
                # missing points are emitted as zero when the S-parameters are
                # computed; delivered points keep their real values.
                device_state.last_cycle_closed = True
                return False

            cycle_aware_handler(parsed_datapoint, current_cycle_index)
            return True

        return handle_datapoint

    def handle_master_datapoint(parsed_datapoint: ParsedVnaDatapoint, cycle_index: int) -> None:
        """Store the master device's frequency, reference, and reflection values.

        Records the sweep-point frequency and, per active master stimulus port, the
        reference receiver value and the matching reflection (S11/S22) into the
        cycle/point measurement buffers.
        """
        point_index = parsed_datapoint.point_index
        frequencies_hz[point_index] = parsed_datapoint.frequency_hz

        for master_stimulus_port, stage_index in stage_by_master_port.items():
            reference_receiver_value = find_receiver_value(
                parsed_datapoint.receiver_values_by_description_mask,
                stage_index=stage_index,
                is_reference_receiver=True,
                required_port_number=master_stimulus_port,
            )
            if reference_receiver_value is None:
                reference_receiver_value = find_receiver_value(
                    parsed_datapoint.receiver_values_by_description_mask,
                    stage_index=stage_index,
                    is_reference_receiver=True,
                )
            if reference_receiver_value is None:
                continue

            master_reference_measurements_by_port[master_stimulus_port][
                cycle_index,
                point_index,
            ] = reference_receiver_value

            receiver_port_number = master_stimulus_port
            s_parameter_name = master_reflection_s_parameter_name(master_stimulus_port)
            port_receiver_value = find_receiver_value(
                parsed_datapoint.receiver_values_by_description_mask,
                stage_index=stage_index,
                is_reference_receiver=False,
                required_port_number=receiver_port_number,
            )
            if port_receiver_value is not None:
                raw_receiver_measurements_by_s_parameter[s_parameter_name][
                    cycle_index,
                    point_index,
                ] = port_receiver_value

    def build_slave_datapoint_handler(
        slave_index: int, device_state: _DeviceCollectionState
    ) -> Callable[[ParsedVnaDatapoint], bool]:
        """Build a cycle-tracking datapoint handler for the given slave device.

        The slave's two receivers map to ports ``2*slave_index + 3`` and ``+ 4``,
        producing forward S-parameters (e.g. S3x/S4x) for each active master
        stimulus port.
        """
        receiver_base_port = 2 * slave_index + 3

        def handle_slave_datapoint(parsed_datapoint: ParsedVnaDatapoint, cycle_index: int) -> None:
            """Store this slave's forward receiver values into the measurement buffers."""
            point_index = parsed_datapoint.point_index
            for master_stimulus_port, stage_index in stage_by_master_port.items():
                first_s_parameter_name = f"S{receiver_base_port}{master_stimulus_port}"
                second_s_parameter_name = f"S{receiver_base_port + 1}{master_stimulus_port}"
                for receiver_port_number, s_parameter_name in (
                    (1, first_s_parameter_name),
                    (2, second_s_parameter_name),
                ):
                    port_receiver_value = find_receiver_value(
                        parsed_datapoint.receiver_values_by_description_mask,
                        stage_index=stage_index,
                        is_reference_receiver=False,
                        required_port_number=receiver_port_number,
                    )
                    if port_receiver_value is not None:
                        raw_receiver_measurements_by_s_parameter[s_parameter_name][
                            cycle_index,
                            point_index,
                        ] = port_receiver_value

        return build_cycle_tracking_handler(handle_slave_datapoint, device_state)

    master_device_state = _DeviceCollectionState()
    collection_threads = [
        threading.Thread(
            target=collect_datapoints_from_device,
            args=(
                master_device_connection,
                build_cycle_tracking_handler(handle_master_datapoint, master_device_state),
                master_device_state,
            ),
            daemon=True,
            name="collect-master",
        )
    ]
    for slave_index, slave_device_connection in enumerate(slave_device_connections):
        slave_device_state = _DeviceCollectionState()
        collection_threads.append(
            threading.Thread(
                target=collect_datapoints_from_device,
                args=(
                    slave_device_connection,
                    build_slave_datapoint_handler(slave_index, slave_device_state),
                    slave_device_state,
                ),
                daemon=True,
                name=f"collect-slave{slave_index}",
            )
        )

    logger.debug(
        "Collecting %d sweep cycle(s) of %d points from %d device(s) (datapoint_timeout=%.1fs)",
        cycle_count,
        point_count,
        len(all_device_connections),
        datapoint_timeout_seconds,
    )
    for collection_thread in collection_threads:
        collection_thread.start()

    # Bounded join. Threads self-poll `stop_collection_requested` at most every
    # ~0.2 s (the queue.get timeout inside `receive_packet`), so a 2 s grace
    # period is more than enough for a cooperative shutdown. Anything still
    # alive after that is treated as an orphan: we set the flag a second time,
    # record an error so callers go through recovery, and stop waiting. The
    # thread is a daemon and will die with the producer process.
    deadline = time.monotonic() + _THREAD_JOIN_TIMEOUT_SECONDS
    for collection_thread in collection_threads:
        remaining_seconds = deadline - time.monotonic()
        collection_thread.join(timeout=max(0.0, remaining_seconds))

    stalled_threads = [
        collection_thread for collection_thread in collection_threads if collection_thread.is_alive()
    ]
    if stalled_threads:
        logger.warning(
            "Collector thread(s) still alive after join; requesting stop again: %s",
            ", ".join(stalled_thread.name for stalled_thread in stalled_threads),
        )
        stop_collection_requested.set()
        # Give them one more short window in case they were just slow to react.
        secondary_deadline = time.monotonic() + 0.5
        for stalled_thread in stalled_threads:
            stalled_thread.join(timeout=max(0.0, secondary_deadline - time.monotonic()))
        still_stalled = [stalled_thread for stalled_thread in stalled_threads if stalled_thread.is_alive()]
        if still_stalled:
            logger.error(
                "Collector thread(s) failed to stop within the join deadline: %s",
                ", ".join(stalled_thread.name for stalled_thread in still_stalled),
            )
            collection_errors.append(
                RuntimeError(
                    "Sweep collector thread(s) failed to stop within the join deadline: "
                    + ", ".join(stalled_thread.name for stalled_thread in still_stalled)
                )
            )

    if collection_errors:
        first_error = collection_errors[0]
        # Timeouts / no-progress / misalignment leave the devices healthy: surface
        # them as transient so the caller re-arms and re-collects instead of doing a
        # full USB reopen. A genuine transport failure (e.g. USB death) is fatal.
        if _is_transient_collection_error(first_error):
            raise TransientCollectionError(
                f"Sweep collection failed transiently: {first_error}"
            ) from first_error
        raise RuntimeError(f"Sweep collection failed: {first_error}") from first_error

    if slave_device_connections and min(datapoint_counts_by_device_serial.values(), default=0) == 0:
        logger.error(
            "No datapoints from at least one device; hardware trigger sync did not start "
            "(per-device counts: %s)",
            datapoint_counts_by_device_serial,
        )
        raise TransientCollectionError(
            "No datapoints received from at least one device; hardware trigger sync did not start. "
            "Check Trigger Out/In loop and 10 MHz reference wiring."
        )

    if any(rejected_datapoint_counts_by_device_serial.values()):
        logger.debug(
            "Sweep cycle collection rejected corrupt datapoints (per-device: %s)",
            rejected_datapoint_counts_by_device_serial,
        )
    logger.debug("Sweep cycle collection complete (per-device counts: %s)", datapoint_counts_by_device_serial)
    return SweepMeasurementResult(
        frequencies_hz=frequencies_hz,
        s_parameters=calculate_last_cycle_s_parameters(
            raw_receiver_measurements_by_s_parameter,
            master_reference_measurements_by_port,
        ),
    )


def master_reflection_s_parameter_name(master_stimulus_port: int) -> str:
    """Return master reflection trace name for active output port."""
    if master_stimulus_port == 1:
        return "S11"
    return "S22"


def build_forward_s_parameter_names(slave_device_count: int, master_stimulus_ports: Sequence[int]) -> list[str]:
    """Return S-parameter names for the configured forward multi-device topology."""
    names: list[str] = []
    for master_stimulus_port in master_stimulus_ports:
        names.append(master_reflection_s_parameter_name(master_stimulus_port))
        for slave_index in range(slave_device_count):
            receiver_base_port = 2 * slave_index + 3
            names.extend(
                [
                    f"S{receiver_base_port}{master_stimulus_port}",
                    f"S{receiver_base_port + 1}{master_stimulus_port}",
                ]
            )
    return names


def calculate_last_cycle_s_parameters(
    raw_receiver_measurements_by_s_parameter: dict[str, np.ndarray],
    master_reference_measurements_by_port: dict[int, np.ndarray],
) -> dict[str, np.ndarray]:
    """Convert raw receiver captures from the final sweep cycle into S-parameters.

    Points whose value never arrived (a dropped USB frame, still ``NaN``) or whose
    incident reference is unusable (missing or a corrupt ~zero magnitude) cannot be
    normalized, so they are emitted as exactly ``0``. Every delivered point keeps
    its true normalized value, so no extra zeros are introduced. If more than
    ``_MAX_ZERO_FILLED_POINTS_FRACTION`` of a trace is unmeasurable the loss is a
    genuine fault rather than a stray dropped frame, and the cycle is rejected as
    transient so the caller recovers instead of returning a mostly-zero trace.
    """
    s_parameters: dict[str, np.ndarray] = {}
    zero_filled_points_by_trace: dict[str, int] = {}
    point_count = 0
    for s_parameter_name, raw_receiver_measurements in raw_receiver_measurements_by_s_parameter.items():
        master_stimulus_port = int(s_parameter_name[-1])
        master_reference_measurements = master_reference_measurements_by_port[master_stimulus_port]

        last_cycle_reference = master_reference_measurements[-1]
        last_cycle_measurement = raw_receiver_measurements[-1]
        point_count = last_cycle_measurement.size

        # Without a valid incident reference no trace at that point can be
        # normalized; without this trace's receiver value there is nothing to
        # normalize. Either way the point is unmeasurable and emitted as zero.
        reference_unusable_mask = np.isnan(last_cycle_reference) | (
            np.abs(last_cycle_reference) <= _MIN_REFERENCE_MAGNITUDE
        )
        measurement_missing_mask = np.isnan(last_cycle_measurement)
        zero_fill_mask = reference_unusable_mask | measurement_missing_mask

        zero_filled_count = int(zero_fill_mask.sum())
        if point_count and zero_filled_count > _MAX_ZERO_FILLED_POINTS_FRACTION * point_count:
            raise TransientCollectionError(
                f"Trace {s_parameter_name} is unmeasurable at {zero_filled_count}/{point_count} "
                f"points (missing reference/measurement); rejecting cycle for recovery"
            )

        # Substitute neutral operands so the division never produces NaN/inf, then
        # force the unmeasurable points to zero. Delivered points are untouched.
        safe_reference = np.where(reference_unusable_mask, 1.0 + 0j, last_cycle_reference)
        safe_measurement = np.where(measurement_missing_mask, 0.0 + 0j, last_cycle_measurement)
        s_parameter_values = safe_measurement / safe_reference
        s_parameter_values[zero_fill_mask] = 0.0

        if zero_filled_count:
            zero_filled_points_by_trace[s_parameter_name] = zero_filled_count
        s_parameters[s_parameter_name.lower()] = s_parameter_values

    if zero_filled_points_by_trace:
        # One concise line per affected cycle (a rare dropped-frame event), so the
        # gap-fill is visible at INFO without enabling DEBUG: this is the positive
        # signal that the cycle was kept instead of triggering a re-arm stall.
        logger.info(
            "Zero-filled dropped sweep point(s) to keep the cycle (out of %d points/trace): %s",
            point_count,
            zero_filled_points_by_trace,
        )
    return s_parameters
