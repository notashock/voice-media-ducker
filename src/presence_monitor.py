"""Background poller for media presence, active call apps and default devices.

Checking GSMTC sessions and enumerating Windows audio sessions can take
hundreds of milliseconds. Doing it inline in the audio loop stalled frame
processing every couple of seconds, so it now runs on its own thread and the
audio loop only reads the latest snapshot.
"""

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PresenceSnapshot:
    """Result of one poll. `updated_at` is time.monotonic() of the poll (0 = never)."""

    media_playing: bool = False
    paused_by_us: bool = False
    audio_output: bool = False
    active_calls: List[str] = field(default_factory=list)
    # (default speaker id, default mic id); changes when the user switches devices
    default_devices: Tuple[Optional[str], Optional[str]] = (None, None)
    updated_at: float = 0.0

    @property
    def media_active(self) -> bool:
        """Media is playing, making sound, or held paused by this service."""
        return self.media_playing or self.paused_by_us or self.audio_output

    @property
    def playback_started(self) -> bool:
        """Something is actually playing (used to wake from standby)."""
        return self.media_playing or self.audio_output


class PresenceMonitor:
    """Polls the audio and media managers on a daemon thread."""

    def __init__(self, audio_manager, media_controller, interval_sec: float = 2.0):
        self.audio_manager = audio_manager
        self.media_controller = media_controller
        self.interval_sec = max(0.1, float(interval_sec))
        self._snapshot = PresenceSnapshot()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._updated = threading.Condition(self._lock)
        self._thread = None

    def poll_once(self) -> PresenceSnapshot:
        """Run one poll synchronously and store the result."""
        try:
            calls = list(self.audio_manager.get_active_call_apps())
        except Exception as e:
            logger.debug("Call app poll failed: %s", e)
            calls = []

        media_playing = paused_by_us = audio_output = False
        try:
            media_playing = bool(self.media_controller.is_any_media_playing())
            paused_by_us = bool(self.media_controller.has_paused_media())
        except Exception as e:
            logger.debug("Media session poll failed: %s", e)
        # Only enumerate audio meters when GSMTC did not already answer the question
        if not media_playing:
            try:
                audio_output = bool(self.audio_manager.has_active_audio_output())
            except Exception as e:
                logger.debug("Audio output poll failed: %s", e)

        try:
            default_devices = tuple(self.audio_manager.get_default_device_ids())
        except Exception as e:
            logger.debug("Default device poll failed: %s", e)
            default_devices = (None, None)

        snapshot = PresenceSnapshot(
            media_playing=media_playing,
            paused_by_us=paused_by_us,
            audio_output=audio_output,
            active_calls=calls,
            default_devices=default_devices,
            updated_at=time.monotonic(),
        )
        with self._updated:
            self._snapshot = snapshot
            self._updated.notify_all()
        return snapshot

    @property
    def snapshot(self) -> PresenceSnapshot:
        with self._lock:
            return self._snapshot

    def wait_for_update(self, after: float, timeout: float) -> PresenceSnapshot:
        """Block until a poll newer than `after` finishes, or the timeout passes."""
        deadline = time.monotonic() + timeout
        with self._updated:
            while self._snapshot.updated_at <= after and not self._stop.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._updated.wait(remaining)
            return self._snapshot

    def _run(self):
        try:
            import comtypes  # Windows only; each thread needs its own COM init
            comtypes.CoInitialize()
        except Exception:
            comtypes = None
        try:
            while not self._stop.is_set():
                self.poll_once()
                self._stop.wait(self.interval_sec)
        finally:
            if comtypes is not None:
                try:
                    comtypes.CoUninitialize()
                except Exception:
                    pass

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="PresenceMonitor")
        self._thread.start()

    def stop(self, timeout: float = 2.0):
        self._stop.set()
        with self._updated:
            self._updated.notify_all()
        if self._thread:
            self._thread.join(timeout=timeout)
