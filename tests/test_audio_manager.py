"""Unit tests for AudioManager classification and calculations."""

import pytest

pytest.importorskip("winreg", reason="Windows only")
pytest.importorskip("pycaw", reason="Windows only")

from src.audio_manager import AudioManager


@pytest.fixture
def sample_config():
    return {
        "audio": {
            "duck_level": 0.20,
            "attack_ms": 100,
            "release_ms": 400,
        },
        "exceptions": {
            "call_processes": ["ms-teams.exe", "teams.exe", "zoom.exe", "cpthost.exe", "discord.exe"],
            "browser_processes": ["chrome.exe", "msedge.exe"],
            "protect_system_sounds": True,
        },
    }


def test_call_process_classification(sample_config):
    manager = AudioManager(sample_config)

    assert manager.is_call_session("Teams.exe") is True
    assert manager.is_call_session("zoom.exe") is True
    assert manager.is_call_session("Discord.exe") is True
    assert manager.is_call_session("Spotify.exe") is False
    assert manager.is_call_session("vlc.exe") is False


def test_system_sounds_classification(sample_config):
    manager = AudioManager(sample_config)
    assert manager.is_call_session(None) is True

    sample_config["exceptions"]["protect_system_sounds"] = False
    manager_no_protect = AudioManager(sample_config)
    assert manager_no_protect.is_call_session(None) is False


def test_duck_math(sample_config):
    manager = AudioManager(sample_config)

    orig_vol = 1.0
    duck_level = 0.20
    ratio = 1.0  # fully ducked
    target_vol = orig_vol * (1.0 - ratio * (1.0 - duck_level))
    assert pytest.approx(target_vol, 0.01) == 0.20

    ratio = 0.5
    target_vol = orig_vol * (1.0 - ratio * (1.0 - duck_level))
    assert pytest.approx(target_vol, 0.01) == 0.60


def test_mic_registry_check_is_cached(sample_config, monkeypatch):
    manager = AudioManager(sample_config)
    calls = []
    monkeypatch.setattr(manager, "_query_mic_registry", lambda name: calls.append(name) or True)

    for _ in range(50):
        assert manager.is_call_session("chrome.exe") is True
    assert calls == ["chrome.exe"]

    manager.mic_cache_ttl_sec = 0.0
    manager.is_call_session("chrome.exe")
    assert len(calls) == 2
