"""Unit tests for MultiTierVAD with Zero-CPU Idle Gating."""

import numpy as np
import pytest
from src.vad_detector import MultiTierVAD


def test_zero_cpu_idle_gate():
    """Verify quiet frames immediately return without FFT or neural inference."""
    vad = MultiTierVAD(idle_gate_rms=0.004)
    # Ultra-quiet background noise (rms ~ 0.001)
    silence = np.random.uniform(-0.001, 0.001, 512).astype(np.float32)

    is_speech, conf = vad.is_speech(silence)
    assert is_speech is False
    assert conf == 0.0


def test_silence_detection():
    vad = MultiTierVAD()
    silence = np.zeros(512, dtype=np.float32)

    is_speech, conf = vad.is_speech(silence)
    assert is_speech is False
    assert conf == 0.0


def test_high_frequency_noise_rejected():
    vad = MultiTierVAD(idle_gate_rms=0.004)
    t = np.linspace(0, 512 / 16000, 512, endpoint=False)
    # High frequency hiss (6500 Hz, above human vocal speech formant band)
    hiss = (np.sin(2 * np.pi * 6500 * t)).astype(np.float32) * 0.015

    is_speech, conf = vad.is_speech(hiss)
    assert is_speech is False


def test_human_vocal_formant_detected():
    vad = MultiTierVAD(idle_gate_rms=0.004)
    t = np.linspace(0, 512 / 16000, 512, endpoint=False)
    # Synthetic vowel formant with 300Hz fundamental + 1200Hz harmonic
    vowel = (np.sin(2 * np.pi * 300 * t) + 0.7 * np.sin(2 * np.pi * 1200 * t)).astype(np.float32) * 0.03

    is_speech, conf = vad.is_speech(vowel)
    assert is_speech is True
    assert conf >= 0.60


def test_loud_voice_detected():
    vad = MultiTierVAD(idle_gate_rms=0.004)
    t = np.linspace(0, 512 / 16000, 512, endpoint=False)
    voice = (np.sin(2 * np.pi * 400 * t) + 0.5 * np.sin(2 * np.pi * 1500 * t)).astype(np.float32) * 0.10

    is_speech, conf = vad.is_speech(voice)
    assert is_speech is True
    assert conf >= 0.65


def test_vad_reset():
    vad = MultiTierVAD()
    t = np.linspace(0, 512 / 16000, 512, endpoint=False)
    voice = (np.sin(2 * np.pi * 400 * t)).astype(np.float32) * 0.05

    vad.is_speech(voice)
    vad.reset()

    assert np.all(vad._context == 0)
    assert np.all(vad._state == 0)
