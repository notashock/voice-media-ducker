"""Unit tests for lag-searching speaker echo detection."""

import numpy as np

from src.echo import analyze_echo, best_lagged_correlation

RNG = np.random.default_rng(0)
N = 512
MAX_LAG = 640


def _rms(x):
    return float(np.sqrt(np.mean(x**2)))


def _speaker_signal(length):
    return (RNG.standard_normal(length) * 0.1).astype(np.float32)


def test_finds_delayed_echo_and_its_lag():
    history = _speaker_signal(N + MAX_LAG)
    delay = 300  # ~19 ms at 16 kHz
    # mic hears the speaker 300 samples late, attenuated, with a little noise
    mic = 0.2 * history[MAX_LAG - delay : MAX_LAG - delay + N]
    mic = mic + RNG.standard_normal(N).astype(np.float32) * 0.002

    corr, lag = best_lagged_correlation(mic, history)
    assert corr > 0.9
    assert lag == delay


def test_delayed_echo_rejected_where_zero_lag_check_would_miss_it():
    history = _speaker_signal(N + MAX_LAG)
    delay = 300
    mic = (0.2 * history[MAX_LAG - delay : MAX_LAG - delay + N]).astype(np.float32)
    loop_frame = history[-N:]

    # The old zero-lag check sees almost no correlation for this delay
    zero_lag = np.corrcoef(mic, loop_frame)[0, 1]
    assert abs(zero_lag) < 0.3

    result = analyze_echo(mic, history, _rms(mic), _rms(loop_frame))
    assert result.is_echo is True


def test_independent_speech_is_not_echo():
    history = _speaker_signal(N + MAX_LAG)
    t = np.arange(N) / 16000
    voice = (0.08 * np.sin(2 * np.pi * 220 * t) + 0.04 * np.sin(2 * np.pi * 660 * t)).astype(np.float32)
    result = analyze_echo(voice, history, _rms(voice), _rms(history[-N:]))
    assert result.is_echo is False
    assert result.correlation < 0.3


def test_quiet_speakers_skip_analysis():
    history = np.zeros(N + MAX_LAG, dtype=np.float32)
    mic = _speaker_signal(N)
    result = analyze_echo(mic, history, _rms(mic), 0.0)
    assert result.is_echo is False and result.correlation == 0.0


def test_silent_mic_has_zero_correlation():
    corr, lag = best_lagged_correlation(np.zeros(N, dtype=np.float32), _speaker_signal(N + MAX_LAG))
    assert corr == 0.0 and lag == 0
