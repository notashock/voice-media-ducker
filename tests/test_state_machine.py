"""Unit tests for VoiceDuckerStateMachine in Conversation Mode."""

from unittest.mock import MagicMock
import pytest

from src.state_machine import DuckState, VoiceDuckerStateMachine


def test_initial_state():
    mock_audio = MagicMock()
    sm = VoiceDuckerStateMachine(mock_audio, min_conversation_hold_ms=3000, silence_exit_ms=3000)
    assert sm.current_state == DuckState.IDLE
    mock_audio.set_duck_target.assert_not_called()


def test_speech_triggers_ducking():
    mock_audio = MagicMock()
    sm = VoiceDuckerStateMachine(mock_audio, min_conversation_hold_ms=3000, silence_exit_ms=3000)

    state = sm.process_speech_event(is_speech=True, timestamp=10.0)
    assert state == DuckState.DUCKED
    assert sm.conversation_start_time == 10.0
    mock_audio.set_duck_target.assert_called_once_with(True)


def test_silence_enters_conversation_hold():
    mock_audio = MagicMock()
    sm = VoiceDuckerStateMachine(mock_audio, min_conversation_hold_ms=3000, silence_exit_ms=3000)

    sm.process_speech_event(is_speech=True, timestamp=10.0)
    state = sm.process_speech_event(is_speech=False, timestamp=10.5)

    assert state == DuckState.HOLD
    # Audio stays ducked
    assert mock_audio.set_duck_target.call_count == 1


def test_conversation_parallel_rearm():
    """Any voice detected during hold resets the silence timer."""
    mock_audio = MagicMock()
    sm = VoiceDuckerStateMachine(mock_audio, min_conversation_hold_ms=3000, silence_exit_ms=3000)

    sm.process_speech_event(is_speech=True, timestamp=10.0)
    sm.process_speech_event(is_speech=False, timestamp=10.5)

    # 2.0s of silence passed (at 12.5s)
    state = sm.process_speech_event(is_speech=False, timestamp=12.5)
    assert state == DuckState.HOLD

    # User speaks a word at 12.8s (interrupted silence)
    state = sm.process_speech_event(is_speech=True, timestamp=12.8)
    assert state == DuckState.DUCKED
    assert sm.last_speech_time == 12.8

    # Pause again at 13.0s
    state = sm.process_speech_event(is_speech=False, timestamp=13.0)
    assert state == DuckState.HOLD

    # Check at 15.0s (only 2.2s since last speech at 12.8s; full 3.0s not yet elapsed)
    state = sm.process_speech_event(is_speech=False, timestamp=15.0)
    assert state == DuckState.HOLD


def test_uninterrupted_silence_exits_conversation():
    """Requires full 3.0s of continuous silence and 3.0s total conversation to restore."""
    mock_audio = MagicMock()
    sm = VoiceDuckerStateMachine(mock_audio, min_conversation_hold_ms=3000, silence_exit_ms=3000)

    sm.process_speech_event(is_speech=True, timestamp=10.0)
    sm.process_speech_event(is_speech=False, timestamp=10.5)

    # At 12.5s: 2.5s since last speech frame (still within 3.0s hold lock)
    state = sm.process_speech_event(is_speech=False, timestamp=12.5)
    assert state == DuckState.HOLD

    # At 13.2s: 3.2s continuous silence AND 3.2s total conversation -> EXITS TO IDLE!
    state = sm.process_speech_event(is_speech=False, timestamp=13.2)
    assert state == DuckState.IDLE
    mock_audio.set_duck_target.assert_called_with(False)
