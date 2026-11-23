"""Tests for the streaming disk-recording mixin.

The recorder pairs each result with its raw/preprocessed collection by id, buffers a
small chunk, and flushes it to a stream writer — so memory stays flat regardless of how
many measurements are recorded. These tests pin that behaviour (chunking, finish-at-N,
arm guards, only-new gating) against light stubs of the AppWindow collaborators — no Qt,
hardware, or disk needed.
"""

from __future__ import annotations

from pathlib import Path
import unittest
from unittest import mock

from python_app.gui.controllers import app_window_recording_mixin as rec
from python_app.gui.controllers.app_window_recording_mixin import AppWindowRecordingMixin


class _Collection:
    def __init__(self, collection_id: int, monotonic_ns: int = 0) -> None:
        self.collection_id = collection_id
        self.monotonic_ns = monotonic_ns


class _Spin:
    def __init__(self, value: int) -> None:
        self._value = value

    def value(self) -> int:
        return self._value


class _Text:
    def __init__(self, value: str) -> None:
        self._value = value

    def text(self) -> str:
        return self._value


class _Supervisor:
    def __init__(self, running: bool) -> None:
        self._running = running

    def is_running(self) -> bool:
        return self._running


class _FakePath:
    def __init__(self, exists: bool) -> None:
        self._exists = exists

    def exists(self) -> bool:
        return self._exists

    def __str__(self) -> str:
        return "/tmp/dataset"


class _FakeWriter:
    def __init__(self) -> None:
        self.directory = Path("/tmp/dataset")
        self.appends: list[tuple[int, int, int]] = []
        self.result_count = 0

    def append(self, raw, preprocessed, results) -> None:
        self.appends.append((len(raw), len(preprocessed), len(results)))
        self.result_count += len(results)


class _FakeStore:
    def __init__(self, *, exists: bool = False) -> None:
        self._exists = exists
        self.created: list[tuple] = []
        self.writer: _FakeWriter | None = None

    def create_snapshot_stream(self, root, name, *, name_prefix=""):
        if self._exists:
            raise FileExistsError(f"Snapshot directory already exists: {root}/{name}")
        self.created.append((root, name, name_prefix))
        self.writer = _FakeWriter()
        return self.writer


class _Harness(AppWindowRecordingMixin):
    def __init__(self, *, count, running, dest_exists=False, store_exists=False) -> None:
        self._init_recording_state()
        self._record_count = _Spin(count)
        self._supervisor = _Supervisor(running)
        self._store = _FakeStore(exists=store_exists)
        self._save_path_input = _Text("/tmp")
        self._save_name_input = _Text("run")
        self._dest_exists = dest_exists
        self.started = False
        self.errors: list[str] = []
        self.exceptions: list[tuple] = []
        self.logs: list[str] = []
        self.profiles: list[tuple] = []

    def _snapshot_destination_dir(self):
        return _FakePath(self._dest_exists)

    def _radar_config_name_prefix(self) -> str:
        return "pref"

    def _snapshot_config_profile_path(self, directory):
        return Path(directory) / "config_profile.json"

    def _write_gui_profile_to_path(self, path, allow_overwrite) -> None:
        self.profiles.append((path, allow_overwrite))

    def _start_run(self) -> None:
        self.started = True

    def _show_error(self, message, *, details=None) -> None:
        self.errors.append(message)

    def _show_exception(self, context, exc) -> None:
        self.exceptions.append((context, exc))

    def _log(self, message) -> None:
        self.logs.append(message)

    # convenience for tests: stamp collections just after the arm instant so the
    # "only record sweeps produced after arming" gate accepts them.
    def feed(self, collection_id: int, *, ns: int | None = None) -> None:
        if ns is None:
            ns = self._recording_since_ns + 1
        self._record_collection("raw", _Collection(collection_id, ns))
        self._record_collection("preprocessed", _Collection(collection_id, ns))
        self._record_collection("results", _Collection(collection_id, ns))


class _RecordingTestBase(unittest.TestCase):
    def _make(self, **kwargs) -> _Harness:
        harness = _Harness(**kwargs)
        self.addCleanup(harness._shutdown_recording)  # never leak the writer thread
        return harness

    def _drain_and_finalize(self, harness: _Harness) -> None:
        """Wait for the writer thread to flush all chunks, then finalize on the GUI side."""
        thread = harness._recording_thread
        self.assertIsNotNone(thread)
        thread.join(timeout=2.0)
        self.assertFalse(thread.is_alive(), "writer thread did not drain")
        harness._poll_recording_writer()


class RecordingArmTest(_RecordingTestBase):
    def test_arm_starts_a_stopped_run_and_opens_a_stream(self) -> None:
        h = self._make(count=3, running=False)
        h._start_run_with_recording()
        self.assertTrue(h.started)
        self.assertTrue(h._recording_active)
        self.assertEqual(h._recording_target, 3)
        self.assertEqual(len(h._store.created), 1)  # one stream opened
        self.assertEqual(h.profiles[0][1], False)  # config profile written, no overwrite

    def test_arm_does_not_restart_a_running_pipeline(self) -> None:
        h = self._make(count=3, running=True)
        h._start_run_with_recording()
        self.assertFalse(h.started)
        self.assertTrue(h._recording_active)

    def test_arm_refuses_when_destination_exists(self) -> None:
        h = self._make(count=3, running=True, dest_exists=True)
        h._start_run_with_recording()
        self.assertFalse(h._recording_active)
        self.assertEqual(len(h._store.created), 0)
        self.assertEqual(len(h.errors), 1)

    def test_second_arm_while_recording_is_refused(self) -> None:
        h = self._make(count=5, running=True)
        h._start_run_with_recording()
        h._start_run_with_recording()  # already in progress
        self.assertEqual(len(h._store.created), 1)  # no second stream
        self.assertEqual(len(h.errors), 1)
        self.assertTrue(h._recording_active)


class RecordingStreamTest(_RecordingTestBase):
    def test_ignores_collections_from_before_arming(self) -> None:
        h = self._make(count=2, running=True)
        h._start_run_with_recording()
        arm = h._recording_since_ns
        h._record_collection("results", _Collection(1, monotonic_ns=arm - 1))
        self.assertEqual(h._recording_status()["collected"], 0)
        self.assertIsNotNone(h._store.writer)
        self.assertEqual(h._store.writer.result_count, 0)

    def test_streams_one_chunk_and_finishes_at_target(self) -> None:
        h = self._make(count=3, running=True)
        h._start_run_with_recording()
        writer = h._store.writer
        for cid in (1, 2, 3):
            h.feed(cid)
        self._drain_and_finalize(h)
        self.assertEqual(writer.appends, [(3, 3, 3)])  # one flush at target
        self.assertEqual(writer.result_count, 3)
        self.assertFalse(h._recording_active)  # disarmed after the writer drained

    def test_flushes_in_chunks_so_memory_stays_flat(self) -> None:
        with mock.patch.object(rec, "_RECORDING_CHUNK_SIZE", 2):
            h = self._make(count=5, running=True)
            h._start_run_with_recording()
            writer = h._store.writer
            for cid in range(1, 6):
                h.feed(cid)
            self._drain_and_finalize(h)
            # 2 + 2 + 1: flushed at the chunk boundaries and the final remainder.
            self.assertEqual(writer.appends, [(2, 2, 2), (2, 2, 2), (1, 1, 1)])
            self.assertEqual(writer.result_count, 5)
            self.assertFalse(h._recording_active)

    def test_does_not_record_beyond_target(self) -> None:
        h = self._make(count=2, running=True)
        h._start_run_with_recording()
        writer = h._store.writer
        for cid in (1, 2, 3, 4):  # 4 results, target 2
            h.feed(cid)
        self._drain_and_finalize(h)
        self.assertEqual(writer.result_count, 2)

    def test_records_results_with_missing_raw_or_pre(self) -> None:
        h = self._make(count=1, running=True)
        h._start_run_with_recording()
        writer = h._store.writer
        # result with no matching raw/pre buffered (e.g. a dropped raw frame)
        h._record_collection("results", _Collection(9, monotonic_ns=h._recording_since_ns + 1))
        self._drain_and_finalize(h)
        self.assertEqual(writer.appends, [(0, 0, 1)])
        self.assertEqual(writer.result_count, 1)

    def test_stop_flushes_the_partial_chunk(self) -> None:
        # Stop pressed before a chunk fills (and before the target): the buffered
        # measurements must be written, not lost.
        h = self._make(count=1000, running=True)  # target large -> never reached here
        h._start_run_with_recording()
        writer = h._store.writer
        for cid in (1, 2, 3):  # 3 < chunk size and < target -> buffered, not yet flushed
            h.feed(cid)
        self.assertEqual(writer.appends, [])  # nothing flushed yet
        h._finalize_recording_on_stop()  # Stop pressed
        self.assertEqual(writer.appends, [(3, 3, 3)])  # partial chunk written
        self.assertEqual(writer.result_count, 3)
        self.assertFalse(h._recording_active)  # recording ended

    def test_stop_when_idle_is_a_noop(self) -> None:
        h = self._make(count=5, running=True)
        h._finalize_recording_on_stop()  # nothing armed
        self.assertEqual(len(h._store.created), 0)
        self.assertFalse(h._recording_active)

    def test_pending_maps_are_bounded(self) -> None:
        with mock.patch.object(rec, "_RECORDING_MAX_PENDING", 4):
            h = self._make(count=1000, running=True)
            h._start_run_with_recording()
            for cid in range(50):  # raws whose results never arrive
                h._record_collection("raw", _Collection(cid, monotonic_ns=h._recording_since_ns + 1))
            self.assertLessEqual(len(h._recording_pending_raw), 4)


if __name__ == "__main__":
    unittest.main()
