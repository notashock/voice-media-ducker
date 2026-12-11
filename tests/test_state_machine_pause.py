"""Unit tests for debouncing and media pause/resume in VoiceDuckerStateMachine."""

from unittest.mock import MagicMock
import pytest

from src.state_machine import DuckState, VoiceDuckerStateMachine


def test_debounce_filters_transient_noise():
    mock_audio = MagicMock()
    mock_media = MagicMock()

    sm = VoiceDuckerStateMachine(
        mock_audio,
        media_controller=mock_media,
        debounce_frames=3,
        pause_after_speech_ms=4000,
    )

    # Frame 1: speech detected (transient click) -> stays IDLE
    state = sm.process_speech_event(is_speech=True, timestamp=1.0)
    assert state == DuckState.IDLE
    mock_audio.set_duck_target.assert_not_called()

    # Frame 2: noise stopped -> reset
    state = sm.process_speech_event(is_speech=False, timestamp=1.03)
    assert state == DuckState.IDLE
    assert sm.consecutive_speech_frames == 0

    # Now 3 consecutive frames of real speech:
    sm.process_speech_event(is_speech=True, timestamp=2.0)
    sm.process_speech_event(is_speech=True, timestamp=2.03)
    state = sm.process_speech_event(is_speech=True, timestamp=2.06)

    assert state == DuckState.DUCKED
    mock_audio.set_duck_target.assert_called_once_with(True)


def test_extended_speech_triggers_media_pause():
    mock_audio = MagicMock()
    mock_media = MagicMock()
    mock_media.pause_active_media.return_value = True

    sm = VoiceDuckerStateMachine(
        mock_audio,
        media_controller=mock_media,
        debounce_frames=1,
        pause_after_speech_ms=4000,
        silence_exit_ms=3000,
    )

    # Speech begins at t=10.0s
    state = sm.process_speech_event(is_speech=True, timestamp=10.0)
    assert state == DuckState.DUCKED
    mock_media.pause_active_media.assert_not_called()

    # Speech continues at t=12.0s (2s elapsed < 4s threshold)
    state = sm.process_speech_event(is_speech=True, timestamp=12.0)
    assert state == DuckState.DUCKED
    mock_media.pause_active_media.assert_not_called()

    # Speech continues at t=14.1s (4.1s elapsed >= 4s threshold) -> PAUSED!
    state = sm.process_speech_event(is_speech=True, timestamp=14.1)
    assert state == DuckState.PAUSED
    assert sm.media_was_paused is True
    mock_media.pause_active_media.assert_called_once()


def test_silence_after_pause_resumes_media_then_ramps_volume():
    mock_audio = MagicMock()
    mock_media = MagicMock()
    mock_media.pause_active_media.return_value = True

    sm = VoiceDuckerStateMachine(
        mock_audio,
        media_controller=mock_media,
        debounce_frames=1,
        min_conversation_hold_ms=3000,
        pause_after_speech_ms=4000,
        silence_exit_ms=3000,
    )

    # Speech from t=10.0 to t=15.0 (5s speech -> paused)
    sm.process_speech_event(is_speech=True, timestamp=10.0)
    sm.process_speech_event(is_speech=True, timestamp=15.0)
    assert sm.current_state == DuckState.PAUSED
    assert sm.media_was_paused is True

    # Speech stops at t=15.1 -> enters HOLD
    state = sm.process_speech_event(is_speech=False, timestamp=15.1)
    assert state == DuckState.HOLD
    mock_media.resume_paused_media.assert_not_called()

    # Silence persists past exit duration (t=18.2s, 3.1s silence)
    state = sm.process_speech_event(is_speech=False, timestamp=18.2)
    assert state == DuckState.IDLE
    assert sm.media_was_paused is False
    # Media resumed first
    mock_media.resume_paused_media.assert_called_once()
    # Volume ramped back to 100%
    mock_audio.set_duck_target.assert_called_with(False)


def test_pause_attempted_only_once_when_nothing_to_pause():
    """With no pausable session, pause must not be retried on every speech frame."""
    mock_audio = MagicMock()
    mock_media = MagicMock()
    mock_media.pause_active_media.return_value = False

    sm = VoiceDuckerStateMachine(
        mock_audio,
        media_controller=mock_media,
        debounce_frames=1,
        pause_after_speech_ms=4000,
        silence_exit_ms=3000,
    )

    t = 0.0
    while t < 8.0:  # 8 seconds of continuous speech at ~32 ms frames
        state = sm.process_speech_event(is_speech=True, timestamp=t)
        t += 0.032

    assert state == DuckState.DUCKED
    assert mock_media.pause_active_media.call_count == 1


def test_pause_attempt_rearms_for_next_conversation():
    mock_audio = MagicMock()
    mock_media = MagicMock()
    mock_media.pause_active_media.return_value = False

    sm = VoiceDuckerStateMachine(
        mock_audio,
        media_controller=mock_media,
        debounce_frames=1,
        min_conversation_hold_ms=0,
        pause_after_speech_ms=1000,
        silence_exit_ms=500,
    )

    for t in (0.0, 1.0, 1.5):
        sm.process_speech_event(is_speech=True, timestamp=t)
    sm.process_speech_event(is_speech=False, timestamp=1.6)
    assert sm.process_speech_event(is_speech=False, timestamp=2.2) == DuckState.IDLE

    for t in (5.0, 6.0):
        sm.process_speech_event(is_speech=True, timestamp=t)
    assert mock_media.pause_active_media.call_count == 2


def test_resume_after_silence_used_only_when_media_was_paused():
    mock_audio = MagicMock()
    mock_media = MagicMock()
    mock_media.pause_active_media.return_value = True

    sm = VoiceDuckerStateMachine(
        mock_audio,
        media_controller=mock_media,
        debounce_frames=1,
        min_conversation_hold_ms=0,
        pause_after_speech_ms=1000,
        silence_exit_ms=1000,
        resume_after_silence_ms=5000,
    )
    sm.process_speech_event(is_speech=True, timestamp=0.0)
    assert sm.process_speech_event(is_speech=True, timestamp=1.5) == DuckState.PAUSED
    sm.process_speech_event(is_speech=False, timestamp=1.6)

    # 2 s of silence: enough for silence_exit_ms, not for resume_after_silence_ms
    assert sm.process_speech_event(is_speech=False, timestamp=3.5) == DuckState.HOLD
    mock_media.resume_paused_media.assert_not_called()

    assert sm.process_speech_event(is_speech=False, timestamp=6.6) == DuckState.IDLE
    mock_media.resume_paused_media.assert_called_once()


def test_resume_after_silence_defaults_to_silence_exit():
    sm = VoiceDuckerStateMachine(MagicMock(), silence_exit_ms=2500)
    assert sm.resume_after_silence_duration == 2.5
