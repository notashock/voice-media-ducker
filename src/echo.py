"""Speaker-echo detection: does the mic frame look like a copy of the PC's own output?

Sound from the speakers reaches the mic after a delay (audio pipeline latency
plus the air gap), so comparing mic[n] with loopback[n] at zero lag misses
most real echo. This module searches a range of delays and uses the best
normalized cross-correlation.
"""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class EchoResult:
    is_echo: bool
    correlation: float  # best |normalized correlation| over the searched lags, 0..1
    lag_samples: int     # delay (mic behind loopback) at which it was found


def best_lagged_correlation(mic: np.ndarray, loop_history: np.ndarray) -> tuple:
    """Best |normalized correlation| between `mic` and a window of `loop_history`.

    `loop_history` holds max_lag older loopback samples followed by the
    loopback samples time-aligned with `mic`, so
    len(loop_history) == len(mic) + max_lag. A lag of d means the mic hears
    the speaker d samples later: mic[n] ~ loop[n - d].

    Returns (correlation, lag_samples).
    """
    n = len(mic)
    max_lag = len(loop_history) - n
    if n == 0 or max_lag < 0:
        return 0.0, 0

    mic_c = mic - mic.mean()
    mic_energy = float(np.dot(mic_c, mic_c))
    if mic_energy < 1e-10:
        return 0.0, 0

    hist = loop_history - loop_history.mean()
    # dots[k] = sum_i hist[k + i] * mic_c[i] for k = 0..max_lag
    dots = np.correlate(hist, mic_c, mode="valid")
    # Energy of each length-n window of hist, via a running sum of squares
    csum = np.concatenate(([0.0], np.cumsum(hist.astype(np.float64) ** 2)))
    win_energy = csum[n:] - csum[:-n]

    denom = np.sqrt(np.maximum(win_energy, 1e-12) * mic_energy)
    corr = np.abs(dots) / denom
    corr[win_energy < 1e-10] = 0.0

    k = int(np.argmax(corr))
    return float(corr[k]), max_lag - k


def analyze_echo(
    mic: np.ndarray,
    loop_history: np.ndarray,
    mic_rms: float,
    loop_rms: float,
    speaker_bleed_factor: float = 0.15,
    min_loop_rms: float = 0.01,
    strong_correlation: float = 0.60,
    weak_correlation: float = 0.30,
) -> EchoResult:
    """Decide whether a mic frame is just speaker bleed.

    Echo if the mic strongly matches a delayed copy of the speaker output, or
    matches it weakly and is no louder than expected bleed (so it carries no
    extra speech energy of its own).
    """
    if loop_rms <= min_loop_rms:
        return EchoResult(False, 0.0, 0)

    correlation, lag = best_lagged_correlation(mic, loop_history)
    expected_bleed = loop_rms * speaker_bleed_factor
    is_echo = correlation > strong_correlation or (
        mic_rms < expected_bleed * 1.5 and correlation > weak_correlation
    )
    return EchoResult(is_echo, correlation, lag)
