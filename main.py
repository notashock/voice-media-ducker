"""Windows Voice-Activated Media Ducking Service with Conversation Hold.

Intelligently detects human voice via Multi-Tier VAD, sustains ducking through natural
conversation pauses, auto-pauses playing media during extended conversations, requires
uninterrupted silence to restore, rejects PC speaker bleed, protects active calls (Teams,
Zoom, Google Meet), and runs in deep 0% CPU standby when no media is playing.
"""

import argparse
import logging
import logging.handlers
import os
import sys
import time
from typing import Optional

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from src.audio_manager import AudioManager
from src.capture_supervisor import CaptureSupervisor
from src.config import load_config
from src.media_controller import MediaController
from src.presence_monitor import PresenceMonitor
from src.state_machine import DuckState, VoiceDuckerStateMachine
from src.stream_capture import DualStreamCapture
from src.vad_detector import MultiTierVAD

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
logger = logging.getLogger("VoiceMediaDucker")


def setup_logging(config: dict, debug_mode: bool = False) -> Optional[str]:
    """Configure logging to a rotating file, plus the console when one exists.

    Under pythonw.exe there is no console (sys.stdout/sys.stderr are None), so
    without a file handler every log line in background mode would be lost.

    Returns the absolute path of the log file, or None if file logging is off.
    """
    log_cfg = config.get("logging", {}) or {}
    level_name = str(log_cfg.get("level", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)
    log_file = log_cfg.get("file", "logs/voice-media-ducker.log")
    max_bytes = int(log_cfg.get("max_bytes", 1_000_000))
    backup_count = int(log_cfg.get("backup_count", 3))

    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    log_path = None
    if log_file:
        log_path = log_file if os.path.isabs(log_file) else os.path.join(PROJECT_ROOT, log_file)
        try:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            file_handler = logging.handlers.RotatingFileHandler(
                log_path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
            )
            file_handler.setFormatter(formatter)
            root.addHandler(file_handler)
        except OSError as e:
            log_path = None
            if sys.stderr is not None:
                sys.stderr.write(f"Could not open log file {log_file}: {e}\n")

    # Console output only when a console exists. In debug mode the live meter
    # owns the terminal, so only warnings and errors go to the console.
    if sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S"))
        console.setLevel(logging.WARNING if debug_mode else level)
        root.addHandler(console)

    return log_path


def draw_meter(val: float, max_val: float = 0.5, length: int = 15) -> str:
    """Generates an ASCII bar meter for visual monitoring."""
    ratio = min(1.0, max(0.0, val / max_val))
    filled = int(ratio * length)
    return f"[{'#' * filled}{'-' * (length - filled)}]"


def run_service(config: dict, debug_mode: bool = False):

    audio_cfg = config.get("audio", {})
    vad_thresh = float(audio_cfg.get("vad_threshold", 0.35))
    energy_thresh = float(audio_cfg.get("energy_threshold", 0.012))
    idle_gate = float(audio_cfg.get("idle_gate_rms", 0.004))
    min_convo_ms = int(audio_cfg.get("min_conversation_hold_ms", 3000))
    silence_exit_ms = int(audio_cfg.get("silence_exit_ms", 3000))
    debounce_frames = int(audio_cfg.get("debounce_frames", 3))

    media_cfg = config.get("media_control", {})
    media_ctrl_enabled = bool(media_cfg.get("enabled", True))
    pause_speech_ms = int(media_cfg.get("pause_after_speech_ms", 4000))
    resume_silence_ms = int(media_cfg.get("resume_after_silence_ms", silence_exit_ms))

    standby_cfg = config.get("standby", {})
    standby_enabled = bool(standby_cfg.get("enabled", True))
    idle_timeout_sec = float(standby_cfg.get("idle_timeout_sec", 5.0))
    standby_poll_sec = float(standby_cfg.get("poll_interval_sec", 2.0))

    audio_manager = AudioManager(config)
    audio_manager.recover_from_crash()
    media_controller = MediaController(enabled=media_ctrl_enabled)
    state_machine = VoiceDuckerStateMachine(
        audio_manager,
        media_controller=media_controller,
        min_conversation_hold_ms=min_convo_ms,
        silence_exit_ms=silence_exit_ms,
        pause_after_speech_ms=pause_speech_ms,
        resume_after_silence_ms=resume_silence_ms,
        debounce_frames=debounce_frames,
    )
    stream_capture = DualStreamCapture(config)
    vad = MultiTierVAD(
        vad_threshold=vad_thresh,
        energy_threshold=energy_thresh,
        idle_gate_rms=idle_gate,
    )

    print("=" * 75)
    print(" [MIC] Windows Voice-Activated Media Ducking (Conversation & Auto-Pause)")
    print("=" * 75)
    print(f" Mode: {'Live Visual Debugger' if debug_mode else 'Background Service'}")
    print(f" Hold: {min_convo_ms/1000.0:.1f}s | Silence Exit: {silence_exit_ms/1000.0:.1f}s | Auto-Pause: {pause_speech_ms/1000.0:.1f}s")
    print(f" VAD Thresh: {vad_thresh:.2f} | Idle Gate: {idle_gate:.4f} RMS | Debounce: {debounce_frames} frames")
    print(f" Deep Standby: {'Enabled (' + str(idle_timeout_sec) + 's idle)' if standby_enabled else 'Disabled'}")
    print(" Press Ctrl+C at any time to quit safely.\n")
    logger.info(
        "Service starting (mode=%s, hold=%dms, silence_exit=%dms, auto_pause=%dms, standby=%s)",
        "debug" if debug_mode else "background",
        min_convo_ms,
        silence_exit_ms,
        pause_speech_ms,
        standby_enabled,
    )

    presence = PresenceMonitor(audio_manager, media_controller, interval_sec=2.0)
    presence.start()
    capture = CaptureSupervisor(stream_capture)
    # Learn the current default devices first so a later switch can be detected
    capture.update_devices(presence.wait_for_update(after=0.0, timeout=3.0).default_devices)
    capture.request_start()

    last_ui_draw = 0.0
    last_media_active_time = time.monotonic()
    last_presence_seen = 0.0

    try:
        while True:
            now = time.monotonic()

            # The presence monitor polls media/call state on its own thread;
            # here we only read its latest snapshot, so the audio loop never blocks.
            snap = presence.snapshot
            active_calls = snap.active_calls
            capture.update_devices(snap.default_devices)
            if snap.updated_at > last_presence_seen:
                last_presence_seen = snap.updated_at
                if snap.media_active or state_machine.current_state != DuckState.IDLE:
                    last_media_active_time = now

                # Check if we should enter Deep Standby (0% CPU, release microphone)
                if standby_enabled and (state_machine.current_state == DuckState.IDLE):
                    if (now - last_media_active_time) >= idle_timeout_sec:
                        if debug_mode:
                            sys.stdout.write("\n[STANDBY] No media active. Capture suspended (0% CPU). Waiting for audio...\n")
                            sys.stdout.flush()
                        logger.info("No media active -> Entering Deep Standby (0% CPU)")

                        capture.stop()
                        presence.interval_sec = standby_poll_sec

                        # Standby loop: sleep until the monitor sees playback start
                        while True:
                            snap = presence.wait_for_update(after=last_presence_seen, timeout=standby_poll_sec * 2)
                            last_presence_seen = snap.updated_at
                            if snap.playback_started:
                                if debug_mode:
                                    print("[WAKE] Media playback detected! Reactivating microphone...")
                                logger.info("Media playback detected -> Reactivating microphone stream")

                                presence.interval_sec = 2.0
                                capture.update_devices(snap.default_devices)
                                capture.request_start()
                                state_machine.reset()
                                vad.reset()
                                last_media_active_time = time.monotonic()
                                break
                        continue

            # Restart capture on device change, stalled mic or earlier failure
            if not capture.tick():
                # No audio right now: treat as silence so any duck/pause ends
                # normally, and wait for the supervisor's next retry.
                state_machine.process_speech_event(False, timestamp=now)
                time.sleep(0.1)
                continue

            # Read synchronized continuous frames (blocks on condition event)
            clean_frame, mic_rms, loop_rms, is_echo = stream_capture.read_clean_frame(timeout=0.04)

            # Pass clean frame to Multi-Tier Voice Activity Detector
            is_speech, prob = vad.is_speech(clean_frame)

            # Update conversation state machine
            state = state_machine.process_speech_event(is_speech, timestamp=now)

            # Throttle terminal rendering to 20Hz (every 50ms) to conserve CPU
            if debug_mode and (now - last_ui_draw >= 0.05):
                last_ui_draw = now
                mic_bar = draw_meter(mic_rms, max_val=0.15, length=10)
                loop_bar = draw_meter(loop_rms, max_val=0.15, length=10)
                vad_bar = draw_meter(prob, max_val=1.0, length=10)

                echo_tag = "[ECHO] " if is_echo else "[CLEAN]"
                state_tag = f"{state.value:<6}"

                # Calculate remaining silence lock countdown
                if state == DuckState.HOLD:
                    silence_left = max(0.0, state_machine.required_silence() - (now - state_machine.last_speech_time))
                    status_extra = f"LOCK:{silence_left:.1f}s"
                elif state == DuckState.PAUSED:
                    status_extra = "PAUSED (TALKING)"
                elif state == DuckState.DUCKED:
                    status_extra = "TALKING"
                else:
                    status_extra = "NORMAL"

                call_str = ", ".join(active_calls) if active_calls else "None"

                sys.stdout.write(
                    f"\rMic:{mic_bar} Loop:{loop_bar} VAD:{vad_bar} {prob*100:3.0f}% | "
                    f"[{state_tag}] {status_extra:<16} | {echo_tag} | Calls:[{call_str[:8]}]"
                )
                sys.stdout.flush()

    except KeyboardInterrupt:
        print("\n\nStopping service and safely restoring audio volumes...")
    finally:
        presence.stop()
        stream_capture.stop()
        if media_controller:
            media_controller.resume_paused_media()
            media_controller.stop()
        audio_manager.restore_all()
        print("Done. All audio sessions restored to original volumes.")
        logger.info("All audio sessions restored to original volumes")


def main():
    parser = argparse.ArgumentParser(description="Voice-Activated Media Ducking Service for Windows")
    parser.add_argument("--debug", action="store_true", help="Launch live terminal debugger with audio meters")
    parser.add_argument("--run", action="store_true", help="Run as quiet background service")
    parser.add_argument("--config", type=str, default="config.yaml", help="Path to config.yaml")

    args = parser.parse_args()

    debug = args.debug or not args.run

    config_path = args.config
    if not os.path.isabs(config_path) and not os.path.exists(config_path):
        config_path = os.path.join(PROJECT_ROOT, config_path)
    config = load_config(config_path)

    log_path = setup_logging(config, debug_mode=debug)
    if log_path and debug:
        print(f"Logging to {log_path}")

    try:
        run_service(config, debug_mode=debug)
    except Exception:
        logger.exception("Service stopped because of an unhandled error")
        raise
    finally:
        logger.info("Service exited")
        logging.shutdown()


if __name__ == "__main__":
    main()
