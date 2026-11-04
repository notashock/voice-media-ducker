"""Multi-Tier Voice Activity Detector (VAD) with Zero-CPU Idle Sleep.

Combines:
1. Activity-Gated Zero-CPU Idle Bypass (skips ONNX & FFT during quiet room)
2. Telephony Speech Bandpass Analysis (300Hz - 3400Hz vocal formants)
3. Adaptive Room Noise Floor Tracking
4. Corrected Silero VAD v5 with 576-sample context alignment
5. Multi-cue Decision Fusion
"""

import logging
import os
from typing import Optional, Tuple

import numpy as np
import onnxruntime as ort

logger = logging.getLogger(__name__)


class MultiTierVAD:
    """Robust, multi-cue human voice activity detector with zero-CPU idle gating."""

    def __init__(
        self,
        model_path: Optional[str] = None,
        vad_threshold: float = 0.35,
        energy_threshold: float = 0.012,
        idle_gate_rms: float = 0.004,
    ):
        if model_path is None:
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            model_path = os.path.join(base_dir, "models", "silero_vad.onnx")
        elif not os.path.isabs(model_path):
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            model_path = os.path.join(base_dir, model_path)

        self.vad_threshold = vad_threshold
        self.energy_threshold = energy_threshold
        self.idle_gate_rms = idle_gate_rms
        self.sample_rate = 16000
        self.chunk_size = 512
        self.context_size = 64  # Silero v5 requires 64 context samples prepended (total 576)

        # Context buffer and recurrent state
        self._context = np.zeros(self.context_size, dtype=np.float32)
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._sr_tensor = np.array(self.sample_rate, dtype=np.int64)

        # Ambient noise floor tracking (exponential moving average)
        self.ambient_noise_floor = 0.005

        # Initialize ONNX runtime session
        self.session = None
        if os.path.exists(model_path):
            try:
                opts = ort.SessionOptions()
                opts.inter_op_num_threads = 1
                opts.intra_op_num_threads = 1
                opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                self.session = ort.InferenceSession(model_path, sess_options=opts, providers=["CPUExecutionProvider"])
                logger.info("Silero VAD ONNX model loaded from %s", model_path)
            except Exception as e:
                logger.warning("Could not initialize Silero ONNX session: %s. Using acoustic formant VAD fallback.", e)
        else:
            logger.warning("Silero VAD model not found at %s. Using acoustic formant VAD.", model_path)

    def reset(self):
        """Reset internal buffers and neural states."""
        self._context = np.zeros(self.context_size, dtype=np.float32)
        self._state = np.zeros((2, 1, 128), dtype=np.float32)

    def is_speech(self, audio_chunk: np.ndarray) -> Tuple[bool, float]:
        """Evaluates a 512-sample audio chunk for human speech.
        
        Returns:
            (is_speech_bool, confidence_score_float [0.0 - 1.0])
        """
        # Ensure exact 512 samples
        if len(audio_chunk) < self.chunk_size:
            audio_chunk = np.pad(audio_chunk, (0, self.chunk_size - len(audio_chunk)))
        elif len(audio_chunk) > self.chunk_size:
            audio_chunk = audio_chunk[:self.chunk_size]

        rms = float(np.sqrt(np.mean(audio_chunk**2)))

        # 1. Zero-CPU Idle Gate:
        # If signal is below idle energy threshold, instantly return False without FFT or ONNX forward pass
        if rms < self.idle_gate_rms:
            # Low-cost noise floor track
            self.ambient_noise_floor = 0.99 * self.ambient_noise_floor + 0.01 * max(0.001, rms)
            return False, 0.0

        # 2. Spectral Analysis (Speech Formant Band: 300Hz - 3400Hz)
        # At 16kHz with 512-point FFT, bin spacing is 31.25Hz.
        # Bins 10 to 109 span ~312Hz to ~3400Hz.
        fft_vals = np.abs(np.fft.rfft(audio_chunk))
        total_spectral_power = np.sum(fft_vals**2) + 1e-9
        speech_band_power = np.sum(fft_vals[10:110]**2)
        speech_band_ratio = float(speech_band_power / total_spectral_power)

        # Zero crossing rate
        signs = np.sign(audio_chunk)
        zcr = float(np.mean(np.abs(signs[1:] - signs[:-1])) / 2.0)

        # 3. Neural Silero VAD v5 Inference with 64-sample context
        neural_prob = 0.0
        if self.session is not None:
            try:
                # Prepend 64-sample context -> (1, 576) tensor
                full_input = np.concatenate([self._context, audio_chunk]).reshape(1, 576).astype(np.float32)
                outputs = self.session.run(
                    None,
                    {
                        "input": full_input,
                        "state": self._state,
                        "sr": self._sr_tensor,
                    },
                )
                neural_prob = float(outputs[0][0][0])
                self._state = outputs[1]
                # Update running context
                self._context = audio_chunk[-self.context_size:].copy()
            except Exception as e:
                logger.debug("Neural VAD inference failed: %s", e)

        # 4. Multi-Cue Decision Fusion:
        cue_neural = neural_prob >= self.vad_threshold

        cue_acoustic = (
            (rms >= self.energy_threshold)
            and (rms > self.ambient_noise_floor * 2.2)
            and (speech_band_ratio >= 0.35)
            and (0.02 <= zcr <= 0.65)
        )

        cue_loud_speech = (rms >= 0.035) and (speech_band_ratio >= 0.30)

        is_voice = cue_neural or cue_acoustic or cue_loud_speech

        if is_voice:
            acoustic_score = min(1.0, (rms / 0.06) * 0.5 + speech_band_ratio * 0.5)
            confidence = max(neural_prob, acoustic_score, 0.70)
        else:
            confidence = max(neural_prob, min(0.25, rms / max(0.04, self.energy_threshold * 2)))

        if not is_voice and rms < 0.02:
            self.ambient_noise_floor = 0.98 * self.ambient_noise_floor + 0.02 * max(0.001, rms)

        return is_voice, confidence
