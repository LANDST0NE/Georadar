"""Exception types for multi-device LibreVNA acquisition.

The distinction matters for recovery policy: a ``TransientCollectionError`` means
the devices are still healthy and the sweep merely produced an unusable cycle
(a dropped/incomplete datapoint, a no-progress timeout, or a cross-device cycle
misalignment). Such errors are cheaply recoverable by re-arming and re-collecting
— they must NOT trigger the heavy USB close()/reopen path, which is reserved for
genuine transport death.
"""

from __future__ import annotations


class TransientCollectionError(RuntimeError):
    """A recoverable single-cycle collection failure; retry without reopening USB."""
