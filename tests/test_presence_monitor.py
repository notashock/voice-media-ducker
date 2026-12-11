"""Unit tests for the background media/call presence poller."""

import time
from unittest.mock import MagicMock

from src.presence_monitor import PresenceMonitor


def _managers(playing=False, paused=False, output=False, calls=()):
    audio = MagicMock()
    audio.get_active_call_apps.return_value = list(calls)
    audio.has_active_audio_output.return_value = output
    media = MagicMock()
    media.is_any_media_playing.return_value = playing
    media.has_paused_media.return_value = paused
    return audio, media


def test_poll_once_builds_snapshot():
    audio, media = _managers(playing=True, calls=["zoom.exe"])
    snap = PresenceMonitor(audio, media).poll_once()
    assert snap.media_playing and snap.media_active and snap.playback_started
    assert snap.active_calls == ["zoom.exe"]
    assert snap.updated_at > 0
    # GSMTC already said "playing", so the expensive meter scan is skipped
    audio.has_active_audio_output.assert_not_called()


def test_paused_by_us_counts_as_active_but_not_as_playback():
    audio, media = _managers(paused=True)
    snap = PresenceMonitor(audio, media).poll_once()
    assert snap.media_active is True
    assert snap.playback_started is False


def test_poll_survives_errors():
    audio, media = _managers()
    audio.get_active_call_apps.side_effect = RuntimeError("COM error")
    media.is_any_media_playing.side_effect = RuntimeError("WinRT error")
    snap = PresenceMonitor(audio, media).poll_once()
    assert snap.active_calls == [] and snap.media_active is False


def test_background_thread_updates_and_wait_returns():
    audio, media = _managers(output=True)
    mon = PresenceMonitor(audio, media, interval_sec=0.05)
    mon.start()
    try:
        snap = mon.wait_for_update(after=0.0, timeout=2.0)
        assert snap.updated_at > 0 and snap.audio_output is True
        later = mon.wait_for_update(after=snap.updated_at, timeout=2.0)
        assert later.updated_at > snap.updated_at
    finally:
        mon.stop()
