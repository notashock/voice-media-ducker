"""Unit tests for config loading and validation."""

import pytest

from src.config import ConfigError, load_config, validate_config


def test_shipped_config_is_valid():
    config = load_config("config.yaml")
    assert config["audio"]["frame_samples"] == 512


@pytest.mark.parametrize(
    "audio, message",
    [
        ({"frame_samples": 1024}, "frame_samples"),
        ({"sample_rate": 48000}, "sample_rate"),
        ({"duck_level": 1.5}, "duck_level"),
        ({"vad_threshold": "high"}, "vad_threshold"),
        ({"curve_type": "bounce"}, "curve_type"),
        ({"debounce_frames": 0}, "debounce_frames"),
    ],
)
def test_invalid_audio_values_are_reported(audio, message):
    with pytest.raises(ConfigError, match=message):
        validate_config({"audio": audio})


def test_all_errors_reported_together():
    with pytest.raises(ConfigError) as exc:
        validate_config({"audio": {"frame_samples": 256, "duck_level": -1}, "standby": {"poll_interval_sec": 0}})
    text = str(exc.value)
    assert "frame_samples" in text and "duck_level" in text and "poll_interval_sec" in text


def test_missing_sections_use_defaults():
    validate_config({})


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_config(str(tmp_path / "nope.yaml"))
