"""Unit tests for MediaController and GSMTC integration."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from src import media_controller as _mc

if not _mc.WINSDK_AVAILABLE:
    pytest.skip("Windows Runtime media control APIs not installed (Windows only)", allow_module_level=True)

from src.media_controller import MediaController, PlaybackStatus


def test_media_controller_disabled_when_flag_false():
    mc = MediaController(enabled=False)
    assert mc.enabled is False
    assert mc.is_any_media_playing() is False
    assert mc.pause_active_media() is False
    assert mc.resume_paused_media() is False


def test_async_pause_playing_sessions():
    async def _run():
        mc = MediaController(enabled=False)

        # Create mock session that is PLAYING
        mock_session = MagicMock()
        mock_info = MagicMock()
        mock_info.playback_status = PlaybackStatus.PLAYING
        mock_session.get_playback_info.return_value = mock_info
        mock_session.source_app_user_model_id = "Spotify.exe"
        mock_session.try_pause_async = AsyncMock(return_value=True)

        # Create mock manager
        mock_mgr = MagicMock()
        mock_mgr.get_sessions.return_value = [mock_session]

        with patch.object(mc, "_async_get_manager", AsyncMock(return_value=mock_mgr)):
            paused = await mc._async_pause_playing_sessions()
            assert "Spotify.exe" in paused
            mock_session.try_pause_async.assert_awaited_once()

    asyncio.run(_run())


def test_async_resume_paused_sessions():
    async def _run():
        mc = MediaController(enabled=False)

        # Create mock session that is PAUSED
        mock_session = MagicMock()
        mock_info = MagicMock()
        mock_info.playback_status = PlaybackStatus.PAUSED
        mock_session.get_playback_info.return_value = mock_info
        mock_session.source_app_user_model_id = "chrome.exe"
        mock_session.try_play_async = AsyncMock(return_value=True)

        # Create mock manager
        mock_mgr = MagicMock()
        mock_mgr.get_sessions.return_value = [mock_session]

        with patch.object(mc, "_async_get_manager", AsyncMock(return_value=mock_mgr)):
            resumed = await mc._async_resume_sessions({"chrome.exe"})
            assert "chrome.exe" in resumed
            mock_session.try_play_async.assert_awaited_once()

    asyncio.run(_run())


def test_async_is_any_playing():
    async def _run():
        mc = MediaController(enabled=False)

        mock_session = MagicMock()
        mock_info = MagicMock()
        mock_info.playback_status = PlaybackStatus.PLAYING
        mock_session.get_playback_info.return_value = mock_info

        mock_mgr = MagicMock()
        mock_mgr.get_sessions.return_value = [mock_session]

        with patch.object(mc, "_async_get_manager", AsyncMock(return_value=mock_mgr)):
            assert await mc._async_is_any_playing() is True

    asyncio.run(_run())
