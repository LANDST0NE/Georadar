"""Record the next N runtime measurements to disk, in chunks, on a background thread.

The manual "Save Dataset" button persists what is *already* in history (capped at the
GUI history limit). This mixin adds the complementary "Start + Record" action: arm a
recording, then stream the measurements that arrive *after* arming — up to the
configured count — to disk without ever blocking acquisition.

Key properties:

* **Flat memory.** Measurements are flushed in chunks of :data:`_RECORDING_CHUNK_SIZE`
  and freed, and at most :data:`_RECORDING_QUEUE_CHUNKS` chunks are ever in flight, so
  RAM does not grow with the recording length.
* **Off the GUI thread.** A single background writer thread does all disk I/O; the GUI
  poll tick only hands it chunks. The writes never stall acquisition or the web UI. If
  the disk genuinely cannot keep up, the bounded queue applies brief backpressure
  rather than growing memory without limit.
* **Aligned at capture.** Each result is paired with its raw/preprocessed collection by
  ``collection_id`` as it arrives, so no cross-stage buffering is needed.
* **Only new sweeps.** Collections produced before the arm instant are ignored (gated
  on ``monotonic_ns``), so a pre-existing ring backlog is not recorded.
* **No double-arm.** Arming is refused while a recording is still in progress.

The on-disk layout is identical to "Save Dataset" (one streaming dataset directory).
"""

from __future__ import annotations

from contextlib import suppress
import logging
from pathlib import Path
import queue
import threading
import time

logger = logging.getLogger(__name__)

# Flush to disk every this many results, then drop them from memory.
_RECORDING_CHUNK_SIZE = 200
# Max chunks queued for the writer thread before the producer applies backpressure;
# bounds in-flight memory to roughly this many chunks of measurements.
_RECORDING_QUEUE_CHUNKS = 8
# Safety bound on raw/preprocessed collections still waiting for their result (normally
# a handful). If the processor stalls, the oldest are dropped so the maps stay bounded.
_RECORDING_MAX_PENDING = 512


class AppWindowRecordingMixin:
    """Stream the next N arriving measurements to a snapshot dataset on a worker thread."""

    def _init_recording_state(self) -> None:
        """Initialise the (idle) disk-recording state. Called once from ``__init__``."""
        self._recording_active = False
        self._recording_collecting = False
        self._recording_target = 0
        self._recording_since_ns = 0
        self._recording_enqueued = 0
        self._recording_writer = None
        self._recording_queue: queue.Queue | None = None
        self._recording_thread: threading.Thread | None = None
        self._recording_stop = threading.Event()
        self._recording_write_error: str | None = None
        self._recording_pending_raw: dict[int, object] = {}
        self._recording_pending_pre: dict[int, object] = {}
        self._recording_chunk_raw: list = []
        self._recording_chunk_pre: list = []
        self._recording_chunk_results: list = []

    # -- arming ---------------------------------------------------------------

    def _start_run_with_recording(self) -> None:
        """Arm a streamed recording of the next N measurements, starting the run if stopped.

        ``N`` comes from the record-count field; the destination is the shared save
        path/name. Refuses to start a second recording while one is in progress, and
        reports a name clash up front (before any data is collected).
        """
        if self._recording_active:
            self._show_error(
                "A recording is already in progress; wait for it to finish before starting another",
                details=f"progress={self._recording_collected_count()}/{self._recording_target}",
            )
            return

        target = int(self._record_count.value())

        destination = self._snapshot_destination_dir()
        if destination.exists():
            self._show_error(
                "Recording destination already exists; choose a new name or path",
                details=f"destination={destination}",
            )
            return

        try:
            writer = self._store.create_snapshot_stream(
                Path(self._save_path_input.text().strip()).expanduser(),
                self._save_name_input.text().strip(),
                name_prefix=self._radar_config_name_prefix(),
            )
            # Adjacent config profile, mirroring the manual save (fail if it clashes).
            self._write_gui_profile_to_path(
                self._snapshot_config_profile_path(writer.directory), allow_overwrite=False
            )
        except Exception as exc:  # noqa: BLE001
            self._show_exception("Failed to start disk recording", exc)
            return

        self._recording_writer = writer
        self._recording_target = target
        self._recording_since_ns = time.monotonic_ns()
        self._recording_enqueued = 0
        self._recording_write_error = None
        self._recording_pending_raw = {}
        self._recording_pending_pre = {}
        self._recording_chunk_raw = []
        self._recording_chunk_pre = []
        self._recording_chunk_results = []
        self._recording_queue = queue.Queue(maxsize=_RECORDING_QUEUE_CHUNKS)
        self._recording_stop = threading.Event()
        self._recording_thread = threading.Thread(
            target=self._recording_writer_loop,
            args=(writer, self._recording_queue, self._recording_stop),
            name="disk-recorder",
            daemon=True,
        )
        self._recording_thread.start()
        self._recording_active = True
        self._recording_collecting = True

        if not self._supervisor.is_running():
            self._start_run()

        self._log(f"Disk recording armed: streaming the next {target} measurement(s) to {writer.directory}")

    # -- background writer ----------------------------------------------------

    def _recording_writer_loop(
        self, writer, work_queue: queue.Queue, stop: threading.Event
    ) -> None:
        """Write queued chunks to disk until a sentinel, a stop request, or an error.

        Runs on a daemon thread; touches only the writer (file I/O) and logging — never
        Qt. A write failure is recorded for the GUI thread to surface and ends the loop.
        """
        while not stop.is_set():
            try:
                chunk = work_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if chunk is None:  # sentinel: target reached, all chunks drained
                return
            raw, preprocessed, results = chunk
            try:
                writer.append(raw, preprocessed, results)
            except Exception as exc:  # noqa: BLE001 - reported to the GUI thread
                logger.exception("Disk recording chunk write failed")
                self._recording_write_error = f"{type(exc).__name__}: {exc}"
                return

    # -- capture (called from the ring-read hooks on the poll tick) -----------

    def _record_collection(self, stage: str, collection) -> None:
        """Stream one arriving collection while recording; hand chunks to the writer thread.

        ``stage`` is ``"raw"``, ``"preprocessed"`` or ``"results"``. Raw/preprocessed
        collections are held by ``collection_id`` until their result arrives; the result
        pairs them and appends an aligned measurement to the current chunk.
        """
        if not self._recording_collecting:
            return

        produced_ns = int(getattr(collection, "monotonic_ns", 0) or 0)
        if produced_ns and produced_ns < self._recording_since_ns:
            return

        if stage == "raw":
            self._stash_pending(self._recording_pending_raw, collection)
        elif stage == "preprocessed":
            self._stash_pending(self._recording_pending_pre, collection)
        elif stage == "results":
            self._record_result(collection)

    @staticmethod
    def _stash_pending(pending: dict, collection) -> None:
        """Hold a raw/preprocessed collection by id until its result arrives (bounded)."""
        pending[int(collection.collection_id)] = collection
        while len(pending) > _RECORDING_MAX_PENDING:
            pending.pop(next(iter(pending)))  # drop oldest; its result never came

    def _record_result(self, result) -> None:
        """Pair a result with its raw/preprocessed, buffer it, and flush/finish as needed."""
        if self._recording_collected_count() >= self._recording_target:
            return  # already have the full target accepted

        collection_id = int(result.collection_id)
        raw = self._recording_pending_raw.pop(collection_id, None)
        preprocessed = self._recording_pending_pre.pop(collection_id, None)
        if raw is not None:
            self._recording_chunk_raw.append(raw)
        if preprocessed is not None:
            self._recording_chunk_pre.append(preprocessed)
        self._recording_chunk_results.append(result)

        if len(self._recording_chunk_results) >= _RECORDING_CHUNK_SIZE:
            if not self._flush_recording_chunk():
                return
        if self._recording_collected_count() >= self._recording_target:
            if not self._flush_recording_chunk():
                return
            self._stop_collecting()

    def _flush_recording_chunk(self) -> bool:
        """Hand the buffered chunk to the writer thread. Returns ``False`` if it aborted."""
        if not self._recording_chunk_results:
            return True
        if self._recording_write_error is not None or not self._recording_thread.is_alive():
            self._abort_recording_after_write_error()  # never block on a dead consumer
            return False
        chunk = (self._recording_chunk_raw, self._recording_chunk_pre, self._recording_chunk_results)
        self._recording_enqueued += len(self._recording_chunk_results)
        self._recording_chunk_raw = []
        self._recording_chunk_pre = []
        self._recording_chunk_results = []
        self._recording_queue.put(chunk)  # brief backpressure only if the disk lags
        return True

    def _stop_collecting(self) -> None:
        """Stop accepting measurements and tell the writer to drain and exit."""
        self._recording_collecting = False
        with suppress(Exception):
            self._recording_queue.put_nowait(None)  # sentinel after the last chunk

    # -- completion / teardown (GUI thread) -----------------------------------

    def _poll_recording_writer(self) -> None:
        """Finalize a recording once the writer thread has drained (or failed).

        Called every GUI poll tick. Cheap no-op while idle or still writing.
        """
        if not self._recording_active:
            return
        if self._recording_write_error is not None:
            self._abort_recording_after_write_error()
            return
        if not self._recording_collecting and not self._recording_thread.is_alive():
            directory = self._recording_writer.directory if self._recording_writer is not None else "?"
            written = self._recording_enqueued
            self._reset_recording_state()
            self._log(f"Disk recording complete: {written} measurement(s) written to {directory}")

    def _finalize_recording_on_stop(self) -> None:
        """Flush the partial chunk and finish the recording when the run is stopped.

        Pressing Stop mid-recording writes everything collected so far — including a
        not-yet-full chunk — to disk and ends the recording, so no buffered measurement
        is lost. The dataset then holds exactly what was seen before Stop. Called from
        ``_stop_run`` after its ring drains, so the last in-flight measurements are
        already captured. The writer is joined briefly (bounded, like the stop drains)
        so completion is deterministic without waiting on a later poll tick.
        """
        if not self._recording_active or not self._recording_collecting:
            return
        if not self._flush_recording_chunk():
            return  # writer already failed and was surfaced/reset
        self._stop_collecting()

        thread = self._recording_thread
        directory = self._recording_writer.directory if self._recording_writer is not None else "?"
        if thread is not None:
            thread.join(timeout=3.0)
        write_error = self._recording_write_error
        written = self._recording_enqueued
        self._reset_recording_state()
        if write_error is not None:
            self._show_error(
                "Disk recording stopped with a write error",
                details=f"dataset={directory}\nerror={write_error}",
            )
        else:
            self._log(f"Disk recording stopped: {written} measurement(s) written to {directory}")

    def _abort_recording_after_write_error(self) -> None:
        """Surface a writer-thread failure on the GUI thread and disarm."""
        message = self._recording_write_error or "unknown error"
        directory = self._recording_writer.directory if self._recording_writer is not None else "?"
        self._reset_recording_state()
        self._show_error(
            "Disk recording failed and was stopped",
            details=f"dataset={directory}\nerror={message}",
        )

    def _reset_recording_state(self) -> None:
        """Disarm recording, stop the writer thread, and release all buffers."""
        self._recording_stop.set()
        if self._recording_queue is not None:
            with suppress(Exception):
                self._recording_queue.put_nowait(None)
        self._recording_active = False
        self._recording_collecting = False
        self._recording_writer = None
        self._recording_queue = None
        self._recording_thread = None
        self._recording_write_error = None
        self._recording_enqueued = 0
        self._recording_pending_raw = {}
        self._recording_pending_pre = {}
        self._recording_chunk_raw = []
        self._recording_chunk_pre = []
        self._recording_chunk_results = []

    def _shutdown_recording(self) -> None:
        """Stop the writer thread on app teardown, briefly joining so it is not orphaned."""
        thread = self._recording_thread
        self._recording_stop.set()
        if self._recording_queue is not None:
            with suppress(Exception):
                self._recording_queue.put_nowait(None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._reset_recording_state()

    # -- status ---------------------------------------------------------------

    def _recording_collected_count(self) -> int:
        """Measurements accepted so far (handed to the writer + still buffered)."""
        return self._recording_enqueued + len(self._recording_chunk_results)

    def _recording_status(self) -> dict:
        """A compact snapshot of recording progress for the status feed / web UI."""
        return {
            "active": self._recording_active,
            "collected": self._recording_collected_count(),
            "target": self._recording_target,
        }
