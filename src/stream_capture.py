"""Dual-Stream Audio Capture with WASAPI Loopback and Acoustic Echo Rejection.

Uses continuous rolling ring buffers (FIFO) with condition variable sleep,
ensuring zero CPU utilization while waiting for hardware audio interrupts.
"""

import collections
import logging
import threading
import time
from typing import Optional, Tuple

import numpy as np
import pyaudiowpatch as pyaudio

from src.echo import analyze_echo

logger = logging.getLogger(__name__)


class DualStreamCapture:
    """Manages simultaneous capture of Microphone and Speaker Loopback via WASAPI."""

    def __init__(self, config: dict):
        self.config = config
        self.audio_cfg = config.get("audio", {})
        self.target_rate = int(self.audio_cfg.get("sample_rate", 16000))
        self.chunk_size = int(self.audio_cfg.get("frame_samples", 512))
        self.speaker_bleed_factor = float(self.audio_cfg.get("speaker_bleed_factor", 0.15))
        # Longest speaker->mic delay searched by echo rejection
        echo_delay_ms = float(self.audio_cfg.get("echo_max_delay_ms", 40))
        self.max_echo_lag = max(0, int(self.target_rate * echo_delay_ms / 1000.0))
        # Older loopback samples kept so delayed echo can still be matched
        self._loop_tail = np.zeros(self.max_echo_lag, dtype=np.float32)
        self.last_echo_lag = 0

        self.p: Optional[pyaudio.PyAudio] = None
        self.mic_stream = None
        self.loop_stream = None

        # Continuous FIFO sample deques
        self.mic_buffer = collections.deque(maxlen=32000)
        self.loop_buffer = collections.deque(maxlen=32000)
        # Condition variable for zero-CPU event sleeping
        self._cond = threading.Condition()

        self._running = False
        self.mic_dev_info = None
        self.loop_dev_info = None

    def start(self):
        """Initialize WASAPI devices and start recording streams."""
        if self._running:
            return

        with self._cond:
            self.mic_buffer.clear()
            self.loop_buffer.clear()
        self._loop_tail = np.zeros(self.max_echo_lag, dtype=np.float32)

        self.p = pyaudio.PyAudio()

        try:
            wasapi_info = self.p.get_host_api_info_by_type(pyaudio.paWASAPI)
        except OSError:
            raise RuntimeError("WASAPI host API is not available on this system.")

        self.loop_dev_info = self.p.get_default_wasapi_loopback()

        default_in_idx = wasapi_info.get("defaultInputDevice", -1)
        if default_in_idx < 0:
            default_in_idx = self.p.get_default_input_device_info()["index"]
        self.mic_dev_info = self.p.get_device_info_by_index(default_in_idx)

        logger.info("Using Microphone: %s (Index %d)", self.mic_dev_info["name"], self.mic_dev_info["index"])
        logger.info("Using Loopback: %s (Index %d)", self.loop_dev_info["name"], self.loop_dev_info["index"])

        mic_rate = int(self.mic_dev_info["defaultSampleRate"])
        loop_rate = int(self.loop_dev_info["defaultSampleRate"])

        mic_channels = min(2, int(self.mic_dev_info["maxInputChannels"]))
        loop_channels = min(2, int(self.loop_dev_info["maxInputChannels"]))

        def mic_callback(in_data, frame_count, time_info, status):
            if not self._running:
                return (None, pyaudio.paComplete)
            raw = np.frombuffer(in_data, dtype=np.float32)
            if mic_channels > 1:
                raw = raw.reshape(-1, mic_channels).mean(axis=1)
            if mic_rate != self.target_rate:
                raw = self._resample(raw, mic_rate, self.target_rate)

            with self._cond:
                self.mic_buffer.extend(raw)
                if len(self.mic_buffer) >= self.chunk_size:
                    self._cond.notify()
            return (None, pyaudio.paContinue)

        def loop_callback(in_data, frame_count, time_info, status):
            if not self._running:
                return (None, pyaudio.paComplete)
            raw = np.frombuffer(in_data, dtype=np.float32)
            if loop_channels > 1:
                raw = raw.reshape(-1, loop_channels).mean(axis=1)
            if loop_rate != self.target_rate:
                raw = self._resample(raw, loop_rate, self.target_rate)

            with self._cond:
                self.loop_buffer.extend(raw)
            return (None, pyaudio.paContinue)

        self._running = True

        self.mic_stream = self.p.open(
            format=pyaudio.paFloat32,
            channels=mic_channels,
            rate=mic_rate,
            input=True,
            input_device_index=self.mic_dev_info["index"],
            stream_callback=mic_callback,
        )

        self.loop_stream = self.p.open(
            format=pyaudio.paFloat32,
            channels=loop_channels,
            rate=loop_rate,
            input=True,
            input_device_index=self.loop_dev_info["index"],
            stream_callback=loop_callback,
        )

        self.mic_stream.start_stream()
        self.loop_stream.start_stream()

    @staticmethod
    def _resample(audio: np.ndarray, orig_rate: int, target_rate: int) -> np.ndarray:
        target_len = int(len(audio) * target_rate / orig_rate)
        if target_len <= 0:
            return np.zeros(0, dtype=np.float32)
        orig_indices = np.linspace(0, len(audio) - 1, num=target_len)
        return np.interp(orig_indices, np.arange(len(audio)), audio).astype(np.float32)

    def read_clean_frame(self, timeout: float = 0.05) -> Tuple[np.ndarray, float, float, bool]:
        """Extracts a continuous 512-sample contiguous frame and performs acoustic analysis.
        
        Returns:
            (clean_mic_frame, mic_rms, loopback_rms, is_echo)
        """
        with self._cond:
            if len(self.mic_buffer) < self.chunk_size:
                self._cond.wait(timeout=timeout)

            if len(self.mic_buffer) >= self.chunk_size:
                mic_frame = np.array([self.mic_buffer.popleft() for _ in range(self.chunk_size)], dtype=np.float32)
            else:
                mic_frame = np.zeros(self.chunk_size, dtype=np.float32)

            # Time-align loopback with the mic frame. Both buffers end at
            # "now", so the loopback samples matching the oldest mic frame
            # start (loop_len - mic_len) samples in. Anything older is stale:
            # without this trim the loopback could drift up to 2 s behind.
            excess = len(self.loop_buffer) - len(self.mic_buffer) - self.chunk_size
            for _ in range(max(0, excess)):
                self.loop_buffer.popleft()

            if len(self.loop_buffer) >= self.chunk_size:
                loop_frame = np.array([self.loop_buffer.popleft() for _ in range(self.chunk_size)], dtype=np.float32)
            else:
                loop_frame = np.zeros(self.chunk_size, dtype=np.float32)

        mic_rms = float(np.sqrt(np.mean(mic_frame**2)))
        loop_rms = float(np.sqrt(np.mean(loop_frame**2)))

        loop_history = np.concatenate([self._loop_tail, loop_frame])
        if self.max_echo_lag:
            self._loop_tail = loop_history[-self.max_echo_lag:].copy()

        # Acoustic echo analysis over a range of speaker->mic delays
        result = analyze_echo(
            mic_frame,
            loop_history,
            mic_rms,
            loop_rms,
            speaker_bleed_factor=self.speaker_bleed_factor,
        )
        self.last_echo_lag = result.lag_samples
        clean_mic = np.zeros_like(mic_frame) if result.is_echo else mic_frame

        return clean_mic, mic_rms, loop_rms, result.is_echo

    def stop(self):
        """Stop and close all audio streams."""
        self._running = False
        with self._cond:
            self._cond.notify_all()

        if self.mic_stream:
            try:
                self.mic_stream.stop_stream()
                self.mic_stream.close()
            except Exception:
                pass
        if self.loop_stream:
            try:
                self.loop_stream.stop_stream()
                self.loop_stream.close()
            except Exception:
                pass
        if self.p:
            try:
                self.p.terminate()
            except Exception:
                pass
