"""Windows Media Control module using GlobalSystemMediaTransportControlsSessionManager (GSMTC).

Provides state-aware pausing and resuming of media playback (YouTube in Chrome/Edge,
Spotify, VLC, Windows Media Player, Netflix, etc.) during extended conversations.
Only pauses media that is actively playing, and only resumes media that was paused
by this service.
"""

import asyncio
import logging
import threading
from typing import List, Optional, Set

# Prefer the maintained modular pywinrt packages (winrt-Windows.Media.Control).
# Fall back to the deprecated monolithic `winsdk` package for older installs.
try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSession as MediaSession,
        GlobalSystemMediaTransportControlsSessionManager as SessionManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
    )
    WINSDK_AVAILABLE = True
except ImportError:
    try:
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSession as MediaSession,
            GlobalSystemMediaTransportControlsSessionManager as SessionManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
        )
        WINSDK_AVAILABLE = True
    except ImportError:
        WINSDK_AVAILABLE = False

logger = logging.getLogger(__name__)


class MediaController:
    """Manages Windows Media Play/Pause controls via GSMTC WinRT APIs."""

    def __init__(self, enabled: bool = True):
        self.enabled = enabled and WINSDK_AVAILABLE
        self._paused_session_ids: Set[str] = set()
        self._lock = threading.Lock()
        self._ready_event = threading.Event()

        # Dedicated background event loop thread for async WinRT calls
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None

        if not WINSDK_AVAILABLE:
            logger.warning(
                "winrt-Windows.Media.Control is not installed; GSMTC media auto-pause/resume is disabled."
            )
        elif self.enabled:
            self._start_worker()

    def _start_worker(self):
        """Starts an asyncio worker thread for running WinRT async tasks."""
        def run():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._ready_event.set()
            self._loop.run_forever()

        self._thread = threading.Thread(target=run, daemon=True, name="GSMTC-Worker")
        self._thread.start()
        self._ready_event.wait(timeout=2.0)

    def _run_async(self, coro, timeout: float = 1.0):
        """Dispatches an async coroutine to the worker loop and awaits its completion with timeout."""
        if not self.enabled or not self._ready_event.is_set() or not self._loop or not self._loop.is_running():
            coro.close()
            return None
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout=timeout)
        except Exception as e:
            logger.debug("GSMTC async call failed: %s", e)
            return None

    async def _async_get_manager(self) -> Optional[object]:
        try:
            return await SessionManager.request_async()
        except Exception as e:
            logger.debug("Failed requesting GSMTC SessionManager: %s", e)
            return None

    async def _async_pause_playing_sessions(self) -> List[str]:
        """Identifies all currently PLAYING sessions and requests pause."""
        paused_ids = []
        try:
            mgr = await self._async_get_manager()
            if not mgr:
                return paused_ids

            sessions = mgr.get_sessions()
            for session in sessions:
                try:
                    info = session.get_playback_info()
                    if info and info.playback_status == PlaybackStatus.PLAYING:
                        app_id = session.source_app_user_model_id or "unknown"
                        success = await session.try_pause_async()
                        if success:
                            paused_ids.append(app_id)
                            logger.info("Paused media session: %s", app_id)
                except Exception as ex:
                    logger.debug("Error pausing session: %s", ex)
        except Exception as e:
            logger.debug("Error querying sessions for pause: %s", e)

        return paused_ids

    async def _async_resume_sessions(self, target_ids: Set[str]) -> List[str]:
        """Resumes previously paused sessions."""
        resumed_ids = []
        if not target_ids:
            return resumed_ids

        try:
            mgr = await self._async_get_manager()
            if not mgr:
                return resumed_ids

            sessions = mgr.get_sessions()
            for session in sessions:
                try:
                    app_id = session.source_app_user_model_id or "unknown"
                    if app_id in target_ids:
                        info = session.get_playback_info()
                        if info and info.playback_status == PlaybackStatus.PAUSED:
                            success = await session.try_play_async()
                            if success:
                                resumed_ids.append(app_id)
                                logger.info("Resumed media session: %s", app_id)
                except Exception as ex:
                    logger.debug("Error resuming session: %s", ex)
        except Exception as e:
            logger.debug("Error querying sessions for resume: %s", e)

        return resumed_ids

    async def _async_is_any_playing(self) -> bool:
        """Checks if any session is actively playing."""
        try:
            mgr = await self._async_get_manager()
            if not mgr:
                return False
            sessions = mgr.get_sessions()
            for s in sessions:
                try:
                    info = s.get_playback_info()
                    if info and info.playback_status == PlaybackStatus.PLAYING:
                        return True
                except Exception:
                    continue
        except Exception:
            pass
        return False

    def pause_active_media(self) -> bool:
        """Synchronously request pause on all currently playing media sessions.
        
        Returns True if at least one session was paused.
        """
        if not self.enabled:
            return False

        with self._lock:
            # If we already have tracked paused sessions, do not overwrite them
            if self._paused_session_ids:
                return True

            paused_ids = self._run_async(self._async_pause_playing_sessions(), timeout=1.5)
            if paused_ids:
                self._paused_session_ids.update(paused_ids)
                return True
        return False

    def resume_paused_media(self) -> bool:
        """Synchronously request resume on sessions that were paused by this controller.
        
        Returns True if at least one session was resumed.
        """
        if not self.enabled:
            return False

        with self._lock:
            if not self._paused_session_ids:
                return False

            targets = set(self._paused_session_ids)
            self._paused_session_ids.clear()

        resumed_ids = self._run_async(self._async_resume_sessions(targets), timeout=1.5)
        return bool(resumed_ids)

    def has_paused_media(self) -> bool:
        """Returns True if there is media currently held in paused state by this controller."""
        with self._lock:
            return bool(self._paused_session_ids)

    def is_any_media_playing(self) -> bool:
        """Checks if any registered media session is currently playing."""
        if not self.enabled:
            return False
        result = self._run_async(self._async_is_any_playing(), timeout=0.8)
        return bool(result)

    def stop(self):
        """Cleanup worker thread and loop."""
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
