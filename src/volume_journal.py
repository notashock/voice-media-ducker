"""Crash-safe record of the original (pre-duck) volume of each media session.

While media is ducked, the original volumes only live in memory. If the service
is killed (Task Manager, Task Scheduler stop, power loss), the `finally` block
never runs and apps stay stuck at the ducked level. Windows also remembers
per-app volume, so the stuck level survives an app restart.

This journal writes the original volumes to a small JSON file whenever a new
session is ducked and deletes the file once volumes are back to normal. On the
next start, a leftover file means the last run did not exit cleanly, and its
contents are used to put the volumes back.
"""

import json
import logging
import os
import tempfile
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)


def split_session_key(key: str) -> Tuple[str, str, str]:
    """Split a "device:pid:process" session key into its three parts.

    Device names can contain ':' so the split is done from the right.
    """
    parts = key.rsplit(":", 2)
    if len(parts) != 3:
        return key, "", ""
    return parts[0], parts[1], parts[2]


class VolumeJournal:
    """Persists {session_key: original_volume} to disk with atomic writes."""

    def __init__(self, path: Optional[str]):
        self.path = path
        self._last_written: Optional[Dict[str, float]] = None

    @property
    def enabled(self) -> bool:
        return bool(self.path)

    def save(self, volumes: Dict[str, float]) -> None:
        """Write the volumes if they changed since the last write."""
        if not self.enabled:
            return
        snapshot = {k: float(v) for k, v in volumes.items()}
        if snapshot == self._last_written:
            return
        if not snapshot:
            self.clear()
            return
        try:
            directory = os.path.dirname(os.path.abspath(self.path))
            os.makedirs(directory, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".journal-", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(snapshot, f)
            os.replace(tmp_path, self.path)
            self._last_written = snapshot
        except OSError as e:
            logger.warning("Could not write volume journal %s: %s", self.path, e)

    def load(self) -> Dict[str, float]:
        """Read the journal. Returns an empty dict if missing or unreadable."""
        if not self.enabled or not os.path.exists(self.path):
            return {}
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {str(k): float(v) for k, v in data.items() if 0.0 <= float(v) <= 1.0}
        except (OSError, ValueError, AttributeError, TypeError) as e:
            logger.warning("Ignoring unreadable volume journal %s: %s", self.path, e)
            return {}

    def clear(self) -> None:
        """Delete the journal (volumes are back to normal)."""
        if not self.enabled or self._last_written == {}:
            return
        self._last_written = {}
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.warning("Could not delete volume journal %s: %s", self.path, e)


def plan_recovery(
    journal: Dict[str, float],
    current: Dict[str, float],
) -> Dict[str, float]:
    """Decide which live sessions need their volume put back.

    Args:
        journal: {session_key: original_volume} left over from a crashed run.
        current: {session_key: current_volume} for sessions that exist now.

    Returns:
        {session_key: volume_to_set} for sessions that are still below their
        recorded original. A session is matched by its exact key first, and
        otherwise by device + process name, because the app may have restarted
        with a new PID while Windows kept its ducked volume.
    """
    by_device_and_name: Dict[Tuple[str, str], float] = {}
    for key, vol in journal.items():
        dev, _pid, name = split_session_key(key)
        if name:
            by_device_and_name[(dev, name.lower())] = vol

    plan: Dict[str, float] = {}
    for key, cur_vol in current.items():
        original = journal.get(key)
        if original is None:
            dev, _pid, name = split_session_key(key)
            original = by_device_and_name.get((dev, name.lower()))
        if original is None:
            continue
        if cur_vol < original - 0.005:
            plan[key] = original
    return plan
