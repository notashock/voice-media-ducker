"""Small signal-processing helpers for the capture path (numpy only).

SampleRingBuffer replaces collections.deque of floats: popping 512 samples
one by one in Python twice per frame was the hottest code in the loop.

StreamingResampler replaces per-callback np.interp, which had no
anti-aliasing filter (48 kHz -> 16 kHz folded everything above 8 kHz back
into the speech band) and restarted at every callback boundary.
"""

import numpy as np


class SampleRingBuffer:
    """Fixed-capacity FIFO of float32 samples. Oldest samples drop on overflow."""

    def __init__(self, capacity: int):
        self.capacity = int(capacity)
        self._buf = np.zeros(self.capacity, dtype=np.float32)
        self._start = 0
        self._len = 0

    def __len__(self) -> int:
        return self._len

    def clear(self) -> None:
        self._start = 0
        self._len = 0

    def extend(self, samples: np.ndarray) -> None:
        samples = np.asarray(samples, dtype=np.float32).ravel()
        n = len(samples)
        if n == 0:
            return
        if n >= self.capacity:
            self._buf[:] = samples[-self.capacity:]
            self._start = 0
            self._len = self.capacity
            return
        overflow = self._len + n - self.capacity
        if overflow > 0:
            self.drop(overflow)
        end = (self._start + self._len) % self.capacity
        first = min(n, self.capacity - end)
        self._buf[end:end + first] = samples[:first]
        if first < n:
            self._buf[:n - first] = samples[first:]
        self._len += n

    def drop(self, n: int) -> None:
        """Discard up to n of the oldest samples."""
        n = max(0, min(int(n), self._len))
        self._start = (self._start + n) % self.capacity
        self._len -= n

    def read(self, n: int) -> np.ndarray:
        """Remove and return the n oldest samples (n must be <= len)."""
        n = int(n)
        if n > self._len:
            raise ValueError(f"requested {n} samples, only {self._len} buffered")
        idx = (self._start + np.arange(n)) % self.capacity
        out = self._buf[idx].copy()
        self.drop(n)
        return out


def _lowpass_taps(cutoff: float, num_taps: int) -> np.ndarray:
    """Windowed-sinc low-pass FIR. `cutoff` is in cycles/sample (0..0.5)."""
    m = np.arange(num_taps) - (num_taps - 1) / 2.0
    taps = 2 * cutoff * np.sinc(2 * cutoff * m) * np.blackman(num_taps)
    return (taps / taps.sum()).astype(np.float32)


class StreamingResampler:
    """Anti-aliased resampler that keeps state across callback chunks.

    Low-pass filter at ~90% of the output Nyquist frequency, then linear
    interpolation at the output rate. Filter history and the fractional read
    position carry over between calls, so chunk boundaries are seamless.
    """

    def __init__(self, orig_rate: int, target_rate: int, num_taps: int = 63):
        self.orig_rate = int(orig_rate)
        self.target_rate = int(target_rate)
        self.passthrough = self.orig_rate == self.target_rate
        self.step = self.orig_rate / self.target_rate  # input samples per output sample
        if self.passthrough:
            return
        cutoff = 0.45 * min(1.0, self.target_rate / self.orig_rate)
        self.taps = _lowpass_taps(cutoff, num_taps)
        self._hist = np.zeros(num_taps - 1, dtype=np.float32)
        self._prev = np.float32(0.0)  # last filtered sample of the previous chunk
        self._pos = 0.0               # next output position, in filtered-sample index

    def reset(self) -> None:
        if not self.passthrough:
            self._hist[:] = 0.0
            self._prev = np.float32(0.0)
            self._pos = 0.0

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        if self.passthrough or len(x) == 0:
            return x.copy()

        buf = np.concatenate([self._hist, x])
        filtered = np.convolve(buf, self.taps, mode="valid")  # len(x) samples
        self._hist = buf[len(buf) - len(self._hist):]

        # Index 0 of `z` is the last sample of the previous chunk (position -1)
        z = np.concatenate([[self._prev], filtered])
        positions = np.arange(self._pos, len(filtered) - 1 + 1e-9, self.step)
        out = np.interp(positions + 1.0, np.arange(len(z)), z).astype(np.float32)

        next_pos = (positions[-1] + self.step) if len(positions) else self._pos
        self._pos = next_pos - len(filtered)
        self._prev = filtered[-1]
        return out
