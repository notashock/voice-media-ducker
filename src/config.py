"""Configuration loading and validation.

Fails fast with a readable message instead of letting a bad value break
things silently later (e.g. the Silero VAD only accepts 512-sample frames at
16 kHz, so any other frame_samples used to produce garbage, not an error).
"""

import os
from typing import Any, Dict, List

import yaml

# Silero VAD v5 supports exactly these at 16 kHz (see vad_detector.py)
SUPPORTED_SAMPLE_RATE = 16000
SUPPORTED_FRAME_SAMPLES = 512


class ConfigError(ValueError):
    """Raised when config.yaml contains an invalid value."""


def load_config(config_path: str = "config.yaml") -> Dict[str, Any]:
    if not os.path.exists(config_path):
        raise FileNotFoundError(f"Configuration file not found: {config_path}")
    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    if not isinstance(config, dict):
        raise ConfigError(f"{config_path} must contain a YAML mapping at the top level")
    validate_config(config)
    return config


def _check_range(errors: List[str], section: dict, name: str, path: str, lo: float, hi: float) -> None:
    if name not in section:
        return
    try:
        value = float(section[name])
    except (TypeError, ValueError):
        errors.append(f"{path}.{name} must be a number, got {section[name]!r}")
        return
    if not (lo <= value <= hi):
        errors.append(f"{path}.{name} must be between {lo} and {hi}, got {value}")


def validate_config(config: Dict[str, Any]) -> None:
    """Raise ConfigError listing every invalid value found."""
    errors: List[str] = []
    audio = config.get("audio", {}) or {}
    media = config.get("media_control", {}) or {}
    standby = config.get("standby", {}) or {}

    if int(audio.get("sample_rate", SUPPORTED_SAMPLE_RATE)) != SUPPORTED_SAMPLE_RATE:
        errors.append(
            f"audio.sample_rate must be {SUPPORTED_SAMPLE_RATE} (the Silero VAD model only supports 16 kHz)"
        )
    if int(audio.get("frame_samples", SUPPORTED_FRAME_SAMPLES)) != SUPPORTED_FRAME_SAMPLES:
        errors.append(
            f"audio.frame_samples must be {SUPPORTED_FRAME_SAMPLES} (32 ms at 16 kHz, the Silero VAD frame size)"
        )

    _check_range(errors, audio, "duck_level", "audio", 0.0, 1.0)
    _check_range(errors, audio, "vad_threshold", "audio", 0.0, 1.0)
    _check_range(errors, audio, "speaker_bleed_factor", "audio", 0.0, 10.0)
    _check_range(errors, audio, "energy_threshold", "audio", 0.0, 1.0)
    _check_range(errors, audio, "idle_gate_rms", "audio", 0.0, 1.0)
    for name in ("attack_ms", "release_ms", "min_conversation_hold_ms", "silence_exit_ms", "echo_max_delay_ms"):
        _check_range(errors, audio, name, "audio", 0, 600_000)
    _check_range(errors, audio, "debounce_frames", "audio", 1, 1000)

    curve = str(audio.get("curve_type", "scurve")).lower()
    if curve not in ("scurve", "linear"):
        errors.append(f'audio.curve_type must be "scurve" or "linear", got {curve!r}')

    for name in ("pause_after_speech_ms", "resume_after_silence_ms"):
        _check_range(errors, media, name, "media_control", 0, 600_000)
    _check_range(errors, standby, "idle_timeout_sec", "standby", 0, 86_400)
    _check_range(errors, standby, "poll_interval_sec", "standby", 0.1, 3_600)

    if errors:
        raise ConfigError("Invalid configuration:\n  - " + "\n  - ".join(errors))
