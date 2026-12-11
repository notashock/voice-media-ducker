"""Voice Ducking State Machine with Conversation Hold, Transient Debounce, and Auto-Pause.

Guarantees a minimum conversation duration, continuously checks for speech in parallel
during hold periods, re-arms the hold on any detected speech, pauses playing media during
extended conversations (>4.0s), and requires uninterrupted continuous silence before
resuming media and smoothly restoring audio volume.
"""

from enum import Enum
import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)


class DuckState(Enum):
    IDLE = "IDLE"
    DUCKED = "DUCKED"
    PAUSED = "PAUSED"
    HOLD = "HOLD"


class VoiceDuckerStateMachine:
    """Manages conversational ducking lifecycle, debouncing, and media pause/resume."""

    def __init__(
        self,
        audio_manager,
        media_controller=None,
        min_conversation_hold_ms: int = 3000,
        silence_exit_ms: int = 3000,
        pause_after_speech_ms: int = 4000,
        debounce_frames: int = 1,
        resume_after_silence_ms: Optional[int] = None,
    ):
        self.audio_manager = audio_manager
        self.media_controller = media_controller
        self.min_conversation_duration = min_conversation_hold_ms / 1000.0  # seconds
        self.silence_exit_duration = silence_exit_ms / 1000.0              # seconds
        self.pause_after_speech_duration = pause_after_speech_ms / 1000.0  # seconds
        # Silence needed to end a conversation in which media was paused.
        # Defaults to silence_exit_ms, so behaviour is unchanged unless set.
        if resume_after_silence_ms is None:
            resume_after_silence_ms = silence_exit_ms
        self.resume_after_silence_duration = resume_after_silence_ms / 1000.0  # seconds
        self.debounce_frames = max(1, debounce_frames)

        self.current_state = DuckState.IDLE
        self.conversation_start_time = 0.0
        self.last_speech_time = 0.0
        self.consecutive_speech_frames = 0
        self.media_was_paused = False
        # Pause is attempted at most once per conversation. Without this, when no
        # pausable GSMTC session exists (e.g. game audio), the pause call was
        # retried on every speech frame (~31 times a second) in the audio loop.
        self.pause_attempted = False

    def required_silence(self) -> float:
        """Seconds of uninterrupted silence needed to leave HOLD right now."""
        if self.media_was_paused:
            return self.resume_after_silence_duration
        return self.silence_exit_duration

    def process_speech_event(self, is_speech: bool, timestamp: Optional[float] = None) -> DuckState:
        """Process an audio frame speech event and update conversational state.
        
        Args:
            is_speech: True if speech was detected in this frame.
            timestamp: Current monotonic time (defaults to time.monotonic()).
            
        Returns:
            Updated DuckState
        """
        now = time.monotonic() if timestamp is None else timestamp

        if is_speech:
            self.consecutive_speech_frames += 1

            if self.current_state == DuckState.IDLE:
                # Require consecutive speech frames to reject acoustic transients (clicks/taps)
                if self.consecutive_speech_frames < self.debounce_frames:
                    return DuckState.IDLE

                # Debounce threshold satisfied: start fresh conversation
                self.conversation_start_time = now
                self.last_speech_time = now
                self.media_was_paused = False
                self.pause_attempted = False
                self.current_state = DuckState.DUCKED
                logger.debug("Conversation started at %.2fs (debounced)", now)
                if self.audio_manager:
                    self.audio_manager.set_duck_target(True)
            else:
                # Re-arm/extend speech timestamp
                self.last_speech_time = now
                convo_duration = now - self.conversation_start_time

                # Check if conversation has exceeded auto-pause threshold
                if (
                    not self.pause_attempted
                    and self.media_controller
                    and convo_duration >= self.pause_after_speech_duration
                ):
                    self.pause_attempted = True
                    paused = self.media_controller.pause_active_media()
                    if paused:
                        self.media_was_paused = True
                        logger.info("Extended speech (%.2fs >= %.2fs) -> Paused active media", convo_duration, self.pause_after_speech_duration)
                        self.current_state = DuckState.PAUSED
                    else:
                        logger.info("Extended speech but no pausable media session; staying ducked")
                        self.current_state = DuckState.DUCKED
                elif self.media_was_paused:
                    self.current_state = DuckState.PAUSED
                else:
                    self.current_state = DuckState.DUCKED

        else:
            # Speech stopped
            self.consecutive_speech_frames = 0

            if self.current_state in (DuckState.DUCKED, DuckState.PAUSED):
                # Speech paused; enter conversational hold
                self.current_state = DuckState.HOLD
                logger.debug("Speech paused -> Entering conversation hold (media_was_paused=%s)", self.media_was_paused)

            elif self.current_state == DuckState.HOLD:
                silence_elapsed = now - self.last_speech_time
                convo_elapsed = now - self.conversation_start_time

                # To exit hold and restore volume:
                # 1. Must satisfy minimum conversation hold duration
                # 2. Must observe uninterrupted silence for the full exit duration
                if (silence_elapsed >= self.required_silence()) and (convo_elapsed >= self.min_conversation_duration):
                    # If media was paused by us, resume it first at the currently ducked volume
                    if self.media_was_paused and self.media_controller:
                        self.media_controller.resume_paused_media()
                        self.media_was_paused = False
                        logger.info(
                            "Silence confirmed (%.2fs) -> Resumed media at ducked volume, initiating ramp to 100%%",
                            silence_elapsed,
                        )

                    self.current_state = DuckState.IDLE
                    logger.debug(
                        "Conversation concluded (Silence: %.2fs, Total: %.2fs) -> Restoring volume",
                        silence_elapsed,
                        convo_elapsed,
                    )
                    if self.audio_manager:
                        self.audio_manager.set_duck_target(False)

        return self.current_state

    def reset(self):
        """Reset state machine to IDLE and resume any paused media."""
        if self.media_was_paused and self.media_controller:
            self.media_controller.resume_paused_media()
            self.media_was_paused = False

        self.current_state = DuckState.IDLE
        self.conversation_start_time = 0.0
        self.last_speech_time = 0.0
        self.consecutive_speech_frames = 0
        self.pause_attempted = False
        if self.audio_manager:
            self.audio_manager.set_duck_target(False)
