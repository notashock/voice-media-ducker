"""Keeps audio capture alive across device changes and failures.

Before this, capture was opened once on the default devices. Switching to
headphones left the loopback on the old device, an unplugged mic produced
silence forever, and a failed restart after standby crashed the service.
"""

import logging
import time
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

DeviceIds = Tuple[Optional[str], Optional[str]]


class CaptureSupervisor:
    """Starts, watches and restarts a DualStreamCapture-like object.

    The capture object needs start(), stop(), `running` and is_stalled().
    """

    def __init__(
        self,
        capture,
        stall_sec: float = 2.0,
        min_backoff_sec: float = 1.0,
        max_backoff_sec: float = 30.0,
        check_interval_sec: float = 0.5,
        clock=time.monotonic,
    ):
        self.capture = capture
        self.stall_sec = stall_sec
        self.min_backoff_sec = min_backoff_sec
        self.max_backoff_sec = max_backoff_sec
        self.check_interval_sec = check_interval_sec
        self._clock = clock

        self.wanted = False
        self._backoff = min_backoff_sec
        self._next_attempt = 0.0
        self._last_check = 0.0
        self._devices_at_start: DeviceIds = (None, None)
        self._latest_devices: DeviceIds = (None, None)
        self.restart_count = 0

    @property
    def running(self) -> bool:
        return bool(self.capture.running)

    def request_start(self) -> bool:
        """Ask for capture to run; tries immediately. Returns True if running."""
        self.wanted = True
        self._next_attempt = 0.0
        return self.tick()

    def stop(self) -> None:
        """Stop capture and do not restart it (e.g. entering standby)."""
        self.wanted = False
        self.capture.stop()

    def update_devices(self, devices: DeviceIds) -> None:
        """Report the current default (speaker, mic) ids from the presence monitor."""
        self._latest_devices = tuple(devices)

    def _devices_changed(self) -> bool:
        latest = self._latest_devices
        if latest == (None, None) or self._devices_at_start == (None, None):
            return False
        return latest != self._devices_at_start

    def _try_start(self, now: float) -> bool:
        try:
            self.capture.start()
        except Exception as e:
            logger.warning("Audio capture failed to start (%s); retrying in %.0fs", e, self._backoff)
            self._next_attempt = now + self._backoff
            self._backoff = min(self._backoff * 2, self.max_backoff_sec)
            return False
        self._backoff = self.min_backoff_sec
        self._devices_at_start = self._latest_devices
        return True

    def _restart(self, now: float, reason: str) -> bool:
        logger.info("Restarting audio capture: %s", reason)
        self.restart_count += 1
        self.capture.stop()
        return self._try_start(now)

    def tick(self) -> bool:
        """Call often from the audio loop. Returns True if capture is running."""
        if not self.wanted:
            return False
        now = self._clock()

        if not self.capture.running:
            if now >= self._next_attempt:
                return self._try_start(now)
            return False

        if now - self._last_check >= self.check_interval_sec:
            self._last_check = now
            if self._devices_changed():
                return self._restart(now, "default audio device changed")
            if self.capture.is_stalled(self.stall_sec):
                return self._restart(now, f"no microphone audio for {self.stall_sec:.0f}s")
        return True
