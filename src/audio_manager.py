"""Audio Manager module.

Manages Windows audio sessions across all active audio endpoints (Speakers,
Headphones, Bluetooth, USB) via PyCaw, categorizes sessions into call
versus media, and performs smooth volume ducking/restoration.
"""

import logging
import math
import os
import threading
import time
import warnings
import winreg
from typing import Dict, List, Optional, Tuple

# Filter COM property warnings on inactive/virtual devices
warnings.filterwarnings("ignore")

import comtypes
from pycaw.constants import AudioDeviceState
from pycaw.pycaw import AudioSession, AudioUtilities, IAudioMeterInformation, IAudioSessionControl2, ISimpleAudioVolume

from src.volume_journal import VolumeJournal, plan_recovery

logger = logging.getLogger(__name__)


class AudioManager:
    """Controls Windows application audio levels and isolates call applications."""

    def __init__(self, config: dict):
        self.config = config
        self.audio_cfg = config.get("audio", {})
        self.exceptions_cfg = config.get("exceptions", {})

        self.duck_level = float(self.audio_cfg.get("duck_level", 0.20))
        self.attack_ms = int(self.audio_cfg.get("attack_ms", 100))
        self.release_ms = int(self.audio_cfg.get("release_ms", 400))
        self.curve_type = str(self.audio_cfg.get("curve_type", "scurve")).lower()

        self.call_processes = set(p.lower() for p in self.exceptions_cfg.get("call_processes", []))
        self.browser_processes = set(p.lower() for p in self.exceptions_cfg.get("browser_processes", []))
        self.protect_system_sounds = bool(self.exceptions_cfg.get("protect_system_sounds", True))

        # {process_name_lower: (checked_at_monotonic, is_using_mic)}
        self._mic_usage_cache: Dict[str, Tuple[float, bool]] = {}
        self.mic_cache_ttl_sec = 2.0

        # Stores baseline/original volume for sessions: {session_key: original_volume}
        self.original_volumes: Dict[str, float] = {}
        # Tracks current duck state: 0.0 (full normal volume) to 1.0 (fully ducked)
        self.current_duck_ratio = 0.0
        self.target_duck_ratio = 0.0

        # Dynamic ramp tracking for smooth easing curves
        self._ramp_start_time = 0.0
        self._ramp_start_ratio = 0.0
        self._ramp_duration = 0.0

        # Cached active render endpoint managers: list of (friendly_name, session_manager)
        self._cached_managers: List[Tuple[str, object]] = []
        self._last_endpoint_refresh = 0.0

        self._ramp_thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._running = True

        # Crash-safe copy of original_volumes on disk (see src/volume_journal.py)
        state_file = self.audio_cfg.get("state_file", ".state/ducked_volumes.json")
        if state_file and not os.path.isabs(state_file):
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            state_file = os.path.join(base_dir, state_file)
        self.journal = VolumeJournal(state_file or None)

    def recover_from_crash(self) -> int:
        """Restore volumes left ducked by a previous run that did not exit cleanly.

        Returns the number of sessions whose volume was restored.
        """
        leftover = self.journal.load()
        if not leftover:
            return 0

        restored = 0
        try:
            comtypes.CoInitialize()
            sessions = self._get_all_render_sessions()
            current = {}
            controls = {}
            for key, _proc_name, volume_ctl in sessions:
                try:
                    current[key] = volume_ctl.GetMasterVolume()
                    controls[key] = volume_ctl
                except Exception:
                    continue

            for key, volume in plan_recovery(leftover, current).items():
                try:
                    controls[key].SetMasterVolume(volume, None)
                    restored += 1
                    logger.info("Recovered volume for %s -> %.0f%%", key, volume * 100)
                except Exception as e:
                    logger.debug("Could not recover volume for %s: %s", key, e)
        except Exception as e:
            logger.warning("Volume recovery failed: %s", e)
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass

        if restored:
            logger.warning("Previous run did not exit cleanly; restored %d ducked session(s)", restored)
        self.journal.clear()
        return restored

    def _refresh_active_endpoints(self):
        """Scans and caches active render endpoint managers."""
        now = time.monotonic()
        if now - self._last_endpoint_refresh < 4.0 and self._cached_managers:
            return

        new_managers = []
        try:
            for dev in AudioUtilities.GetAllDevices():
                if dev.state == AudioDeviceState.Active:
                    try:
                        mgr = dev.AudioSessionManager
                        if mgr is not None:
                            new_managers.append((dev.FriendlyName, mgr))
                    except Exception:
                        pass
            self._cached_managers = new_managers
            self._last_endpoint_refresh = now
        except Exception as e:
            logger.debug("Failed refreshing audio endpoints: %s", e)

    @staticmethod
    def _endpoint_id(device) -> Optional[str]:
        """Endpoint ID of a pycaw device (AudioDevice in new pycaw, raw IMMDevice in old)."""
        if device is None:
            return None
        dev_id = getattr(device, "id", None)
        if dev_id:
            return str(dev_id)
        try:
            return str(device.GetId())
        except Exception:
            return None

    def get_default_device_ids(self) -> Tuple[Optional[str], Optional[str]]:
        """Return (default speaker id, default microphone id); None where unavailable.

        Used to notice when the user switches output/input (e.g. plugs in
        headphones), so capture can be restarted on the new devices.
        Call from a thread that has COM initialised.
        """
        speaker_id = mic_id = None
        try:
            speaker_id = self._endpoint_id(AudioUtilities.GetSpeakers())
        except Exception as e:
            logger.debug("No default render device: %s", e)
        try:
            mic_id = self._endpoint_id(AudioUtilities.GetMicrophone())
        except Exception as e:
            logger.debug("No default capture device: %s", e)
        return speaker_id, mic_id

    def is_process_using_microphone(self, proc_name: str) -> bool:
        """Cached wrapper around the registry check.

        The volume ramp runs at 60 Hz and classifies every session on each
        tick, so without a cache the registry was scanned dozens of times a
        second per browser session. Mic state changes on a human timescale,
        so a short TTL is plenty.
        """
        proc_lower = proc_name.lower()
        now = time.monotonic()
        cached = self._mic_usage_cache.get(proc_lower)
        if cached is not None and now - cached[0] < self.mic_cache_ttl_sec:
            return cached[1]
        in_use = self._query_mic_registry(proc_lower)
        self._mic_usage_cache[proc_lower] = (now, in_use)
        return in_use

    def _query_mic_registry(self, proc_lower: str) -> bool:
        """Check Windows Registry ConsentStore to determine if an app is actively using the microphone."""
        proc_name = proc_lower
        base_path = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged"

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base_path) as root_key:
                num_subkeys = winreg.QueryInfoKey(root_key)[0]
                for i in range(num_subkeys):
                    key_name = winreg.EnumKey(root_key, i)
                    if proc_lower in key_name.lower():
                        with winreg.OpenKey(root_key, key_name) as sub_key:
                            try:
                                start_time, _ = winreg.QueryValueEx(sub_key, "LastUsedTimeStart")
                                stop_time, _ = winreg.QueryValueEx(sub_key, "LastUsedTimeStop")
                                if (stop_time == 0 and start_time > 0) or (start_time > stop_time):
                                    return True
                            except FileNotFoundError:
                                continue
        except Exception as e:
            logger.debug("Failed checking mic registry for %s: %s", proc_name, e)

        return False

    def is_call_session(self, proc_name: Optional[str]) -> bool:
        """Determine if a process should be treated as an exempt call session."""
        if not proc_name:
            return self.protect_system_sounds

        name_lower = proc_name.lower()

        # Dedicated call apps (Teams, Zoom, Discord, Slack, etc.)
        if name_lower in self.call_processes:
            return True

        # Browser processes (Google Meet, Teams Web, etc.)
        if name_lower in self.browser_processes:
            if self.is_process_using_microphone(name_lower):
                logger.debug("Browser %s is actively using the microphone (Call active)", proc_name)
                return True

        return False

    def _get_all_render_sessions(self) -> List[tuple]:
        """Fetch all sessions across ALL active audio render devices (Speakers, Headphones, BT).
        
        Returns list of: (session_key, process_name, simple_audio_volume)
        """
        self._refresh_active_endpoints()
        results = []

        for dev_name, mgr in self._cached_managers:
            try:
                session_enum = mgr.GetSessionEnumerator()
                if session_enum is None:
                    continue
                count = session_enum.GetCount()
                for i in range(count):
                    ctl = session_enum.GetSession(i)
                    if ctl is None:
                        continue
                    ctl2 = ctl.QueryInterface(IAudioSessionControl2)
                    if ctl2 is not None:
                        session = AudioSession(ctl2)
                        proc = session.Process
                        pname = proc.name() if proc else None
                        pid = session.ProcessId
                        key = f"{dev_name}:{pid}:{pname}"
                        results.append((key, pname, session.SimpleAudioVolume))
            except Exception:
                pass

        return results

    def get_media_sessions(self) -> List[tuple]:
        """Fetch all currently active media audio sessions that should be ducked.
        
        Returns a list of tuples: (session_key, process_name, simple_audio_volume)
        """
        media_sessions = []
        try:
            comtypes.CoInitialize()
            for key, proc_name, volume in self._get_all_render_sessions():
                if not self.is_call_session(proc_name):
                    media_sessions.append((key, proc_name, volume))
        except Exception as e:
            logger.debug("Error querying media sessions: %s", e)
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass

        return media_sessions

    def get_active_call_apps(self) -> List[str]:
        """Returns names of call apps that are currently running or using the microphone."""
        active_calls = []
        try:
            comtypes.CoInitialize()
            for _, proc_name, _ in self._get_all_render_sessions():
                if proc_name and self.is_call_session(proc_name):
                    active_calls.append(proc_name)
        except Exception:
            pass
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass
        return sorted(list(set(active_calls)))

    def set_duck_target(self, ducked: bool):
        """Set target duck state: True for ducked (e.g. 20% vol), False for normal (100% vol)."""
        target = 1.0 if ducked else 0.0
        with self._lock:
            if self.target_duck_ratio == target:
                return
            self._ramp_start_time = time.monotonic()
            self._ramp_start_ratio = self.current_duck_ratio
            self.target_duck_ratio = target
            duration_ms = self.attack_ms if target > self._ramp_start_ratio else self.release_ms
            self._ramp_duration = max(0.01, duration_ms / 1000.0)

            # Start ramp transition thread if not already running
            if self._ramp_thread is None or not self._ramp_thread.is_alive():
                self._ramp_thread = threading.Thread(target=self._run_volume_ramp, daemon=True)
                self._ramp_thread.start()

    def _run_volume_ramp(self):
        """Smoothly interpolates volume across attack or release duration with S-curve easing."""
        try:
            comtypes.CoInitialize()
        except Exception:
            pass

        tick_rate = 60.0  # 60 updates per second (~16.6ms interval for buttery smoothness)
        dt = 1.0 / tick_rate

        while self._running:
            with self._lock:
                now = time.monotonic()
                elapsed = now - self._ramp_start_time
                progress = min(1.0, max(0.0, elapsed / max(self._ramp_duration, 0.001)))

                if self.curve_type == "scurve":
                    # Cosine smoothstep: 0.5 * (1 - cos(pi * p))
                    # Produces zero acceleration at edges, eliminating audio pops
                    eased_progress = 0.5 * (1.0 - math.cos(math.pi * progress))
                else:
                    eased_progress = progress

                current = self._ramp_start_ratio + (self.target_duck_ratio - self._ramp_start_ratio) * eased_progress
                self.current_duck_ratio = current
                is_complete = progress >= 1.0

            # Apply volume updates to media sessions
            self._apply_duck_ratio(current)

            if is_complete:
                break

            time.sleep(dt)

        # Ensure final target is applied exactly
        with self._lock:
            self.current_duck_ratio = self.target_duck_ratio
            final_target = self.target_duck_ratio
        self._apply_duck_ratio(final_target)

        try:
            comtypes.CoUninitialize()
        except Exception:
            pass

    def has_active_audio_output(self) -> bool:
        """Determines if any media audio session is currently producing sound.
        
        Checks AudioMeterInformation peak values and session active states.
        """
        try:
            comtypes.CoInitialize()
            self._refresh_active_endpoints()

            for dev_name, mgr in self._cached_managers:
                try:
                    session_enum = mgr.GetSessionEnumerator()
                    if session_enum is None:
                        continue
                    count = session_enum.GetCount()
                    for i in range(count):
                        ctl = session_enum.GetSession(i)
                        if ctl is None:
                            continue
                        ctl2 = ctl.QueryInterface(IAudioSessionControl2)
                        if ctl2 is None:
                            continue

                        session = AudioSession(ctl2)
                        proc = session.Process
                        pname = proc.name() if proc else None

                        if self.is_call_session(pname):
                            continue

                        # Check state (1 = Active)
                        state = ctl2.GetState()
                        if state == 1:
                            # Verify if actively rendering audio via peak meter
                            try:
                                meter = ctl.QueryInterface(IAudioMeterInformation)
                                if meter and meter.GetPeakValue() > 0.0001:
                                    return True
                            except Exception:
                                return True
                except Exception:
                    continue
        except Exception as e:
            logger.debug("Error checking active audio output: %s", e)
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass

        return False

    def _apply_duck_ratio(self, ratio: float):
        """Applies ducking ratio (0.0 = full, 1.0 = duck_level) to active media sessions."""
        try:
            sessions = self._get_all_render_sessions()
            current_keys = set()

            for key, proc_name, volume_ctl in sessions:
                if self.is_call_session(proc_name):
                    continue

                current_keys.add(key)
                cur_vol = volume_ctl.GetMasterVolume()

                # Always record the genuine pre-ducked volume
                if key not in self.original_volumes:
                    self.original_volumes[key] = cur_vol if cur_vol > 0.0 else 1.0

                orig_vol = self.original_volumes[key]
                if ratio <= 0.001:
                    target_session_vol = orig_vol
                else:
                    target_session_vol = orig_vol * (1.0 - ratio * (1.0 - self.duck_level))
                    target_session_vol = max(0.0, min(1.0, target_session_vol))

                # Apply volume update
                if abs(cur_vol - target_session_vol) > 0.005:
                    volume_ctl.SetMasterVolume(target_session_vol, None)

            # Persist originals while ducked so a crash can be undone.
            # save() only touches the disk when the set of originals changed.
            if ratio > 0.001:
                self.journal.save(self.original_volumes)

            # Cleanup closed sessions when back at full volume
            if ratio <= 0.001:
                for k in list(self.original_volumes.keys()):
                    if k not in current_keys:
                        del self.original_volumes[k]
                self.journal.clear()

        except Exception as e:
            logger.debug("Error applying volume duck ratio: %s", e)

    def restore_all(self):
        """Immediately restore all media sessions to original volumes."""
        self._running = False
        self.set_duck_target(False)
        self._apply_duck_ratio(0.0)
