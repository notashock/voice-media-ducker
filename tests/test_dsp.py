"""Unit tests for the ring buffer and the streaming resampler."""

import numpy as np
import pytest

from src.dsp import SampleRingBuffer, StreamingResampler


def test_ring_buffer_fifo_and_wraparound():
    rb = SampleRingBuffer(8)
    rb.extend(np.arange(5))
    assert rb.read(3).tolist() == [0, 1, 2]
    rb.extend(np.arange(5, 11))  # wraps around the end of storage
    assert len(rb) == 8
    assert rb.read(8).tolist() == list(range(3, 11))
    assert len(rb) == 0


def test_ring_buffer_drops_oldest_on_overflow():
    rb = SampleRingBuffer(4)
    rb.extend(np.arange(3))
    rb.extend(np.arange(3, 6))
    assert rb.read(4).tolist() == [2, 3, 4, 5]
    rb.extend(np.arange(10))  # larger than capacity
    assert rb.read(4).tolist() == [6, 7, 8, 9]


def test_ring_buffer_drop_and_underflow():
    rb = SampleRingBuffer(4)
    rb.extend([1, 2, 3])
    rb.drop(2)
    assert rb.read(1).tolist() == [3]
    with pytest.raises(ValueError):
        rb.read(1)


def _tone_power(signal, rate, freq):
    spectrum = np.abs(np.fft.rfft(signal * np.hanning(len(signal))))
    freqs = np.fft.rfftfreq(len(signal), 1 / rate)
    band = (freqs > freq * 0.9) & (freqs < freq * 1.1)
    return float(spectrum[band].max()) if band.any() else 0.0


@pytest.mark.parametrize("orig_rate", [48000, 44100])
def test_resampler_output_length_across_chunks(orig_rate):
    rs = StreamingResampler(orig_rate, 16000)
    total_in = 0
    total_out = 0
    for chunk in (480, 441, 1024, 333, 4800):
        total_in += chunk
        total_out += len(rs.process(np.zeros(chunk, dtype=np.float32)))
    expected = total_in * 16000 / orig_rate
    assert abs(total_out - expected) <= 1


def test_resampler_keeps_speech_band_and_removes_aliases():
    orig = 48000
    t = np.arange(orig) / orig  # 1 second
    speech = np.sin(2 * np.pi * 1000 * t)
    # 15 kHz would alias to |16k - 15k| = 1 kHz... use 13 kHz -> aliases to 3 kHz
    alias_src = np.sin(2 * np.pi * 13000 * t)
    rs = StreamingResampler(orig, 16000)
    chunks = np.array_split((speech + alias_src).astype(np.float32), 100)
    out = np.concatenate([rs.process(c) for c in chunks])

    keep = _tone_power(out[1000:], 16000, 1000)
    alias = _tone_power(out[1000:], 16000, 3000)
    assert keep > 50 * alias  # alias suppressed by > 34 dB


def test_resampler_is_seamless_across_chunk_boundaries():
    orig = 48000
    t = np.arange(orig // 2) / orig
    sig = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    one_shot = StreamingResampler(orig, 16000).process(sig)
    rs = StreamingResampler(orig, 16000)
    chunked = np.concatenate([rs.process(c) for c in np.array_split(sig, 37)])
    n = min(len(one_shot), len(chunked))
    assert np.max(np.abs(one_shot[:n] - chunked[:n])) < 1e-4


def test_resampler_passthrough():
    rs = StreamingResampler(16000, 16000)
    x = np.arange(10, dtype=np.float32)
    assert rs.process(x).tolist() == x.tolist()
