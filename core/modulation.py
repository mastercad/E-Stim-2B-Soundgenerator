"""
Modulation effects for E-Stim 2B audio signals.

Provides amplitude modulation (AM), frequency modulation (FM),
envelope shaping (ADSR), and other modulation effects that create
dynamic and interesting stimulation patterns.
"""

import numpy as np
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


def fm_time_offset(times, rate, depth):
    """Time shift applied to the carrier phase before waveform synthesis."""
    return 0.01 * depth * np.sin(2 * np.pi * rate * times)


class ModulationType(Enum):
    """Available modulation types."""
    NONE = "none"
    AM = "am"               # Amplitude Modulation
    FM = "fm"               # Frequency Modulation
    PWM = "pwm"             # Pulse Width Modulation
    TREMOLO = "tremolo"     # Rhythmic amplitude variation
    RAMP_UP = "ramp_up"     # Gradual intensity increase
    RAMP_DOWN = "ramp_down" # Gradual intensity decrease
    GROUPED = "gruppenpuls"    # Accented groups with smooth edges
    WAVE = "wave"           # Wave-shaped intensity


rampModulations = (ModulationType.RAMP_UP, ModulationType.RAMP_DOWN)


@dataclass
class EnvelopeADSR:
    """
    ADSR Envelope for shaping signal amplitude over time.

    attack:  Time in seconds for signal to reach peak
    decay:   Time in seconds to fall from peak to sustain level
    sustain: Amplitude level during sustain phase [0.0, 1.0]
    release: Time in seconds for signal to fade to zero
    """
    attack: float = 0.1
    decay: float = 0.1
    sustain: float = 0.7
    release: float = 0.2

    def generate(self, duration: float, sample_rate: int = 44100) -> np.ndarray:
        """
        Generate the ADSR envelope.

        If the total duration is shorter than attack+decay+release,
        phases are proportionally scaled.
        """
        num_samples = int(duration * sample_rate)
        return self.generate_slice(duration, sample_rate, 0, num_samples)

    def generate_slice(self, duration: float, sample_rate: int, start: int, stop: int) -> np.ndarray:
        num_samples = int(duration * sample_rate)
        envelope = np.empty(stop - start)

        total_adr = self.attack + self.decay + self.release
        sustain_time = max(0, duration - total_adr)

        # Calculate sample counts for each phase
        if total_adr > duration:
            # Scale phases proportionally
            scale = duration / total_adr
            a_samples = int(self.attack * scale * sample_rate)
            d_samples = int(self.decay * scale * sample_rate)
            s_samples = 0
            r_samples = num_samples - a_samples - d_samples
        else:
            a_samples = int(self.attack * sample_rate)
            d_samples = int(self.decay * sample_rate)
            s_samples = int(sustain_time * sample_rate)
            r_samples = num_samples - a_samples - d_samples - s_samples

        release_start = self.sustain if s_samples or d_samples else float(a_samples > 1)
        offset = 0
        phases = (
            (a_samples, 0.0, 1.0),
            (d_samples, 1.0, self.sustain),
            (s_samples, self.sustain, self.sustain),
            (r_samples, release_start, 0.0),
        )
        for count, first, last in phases:
            lo, hi = max(start, offset), min(stop, offset + count)
            if lo < hi:
                indices = np.arange(lo - offset, hi - offset)
                envelope[lo - start:hi - start] = first + (last - first) * indices / max(1, count - 1)
            offset += count
        return envelope


@dataclass
class ModulationParams:
    """Parameters for signal modulation."""
    mod_type: ModulationType = ModulationType.NONE
    rate: float = 1.0           # Modulation rate in Hz
    depth: float = 0.5          # Modulation depth [0.0, 1.0]
    envelope: Optional[EnvelopeADSR] = None

    def __post_init__(self):
        if self.envelope is None:
            self.envelope = EnvelopeADSR()


class Modulator:
    """
    Applies modulation effects to audio signals.

    Works with numpy arrays of float64 samples.
    """

    def __init__(self, sample_rate: int = 44100):
        self.sample_rate = sample_rate
        self._sample_count = 0

    def reset_phase(self):
        """Reset modulation time."""
        self._sample_count = 0

    def apply(
        self,
        signal: np.ndarray,
        params: ModulationParams,
        continuous: bool = False,
    ) -> np.ndarray:
        """
        Apply modulation to a signal.

        Args:
            signal: Input signal array
            params: Modulation parameters
            continuous: Maintain phase continuity for streaming

        Returns:
            Modulated signal array
        """
        if params.mod_type == ModulationType.NONE:
            return signal.copy()

        num_samples = len(signal) if signal.ndim == 1 else signal.shape[0]

        offset = self._sample_count if continuous else 0
        t = (np.arange(num_samples) + offset) / self.sample_rate
        if continuous:
            self._sample_count += num_samples

        return self.apply_at(signal, t, params)

    def apply_at(self, signal: np.ndarray, t: np.ndarray, params: ModulationParams) -> np.ndarray:
        """Apply modulation at the given segment-local times."""
        modulator_func = {
            ModulationType.AM: self._am,
            ModulationType.FM: self._fm,
            ModulationType.PWM: self._pwm,
            ModulationType.TREMOLO: self._tremolo,
            ModulationType.RAMP_UP: self._ramp_up,
            ModulationType.RAMP_DOWN: self._ramp_down,
            ModulationType.WAVE: self._wave,
            ModulationType.GROUPED: self._grouped,
        }

        func = modulator_func.get(params.mod_type)
        if func is None:
            return signal.copy()

        return func(signal, t, params)

    def apply_envelope(
        self,
        signal: np.ndarray,
        envelope: EnvelopeADSR,
        duration: float,
    ) -> np.ndarray:
        """Apply an ADSR envelope to a signal."""
        env = envelope.generate(duration, self.sample_rate)

        # Handle length mismatch
        num_samples = len(signal) if signal.ndim == 1 else signal.shape[0]
        if len(env) < num_samples:
            env = np.pad(env, (0, num_samples - len(env)))
        elif len(env) > num_samples:
            env = env[:num_samples]

        if signal.ndim == 2:
            return signal * env[:, np.newaxis]
        return signal * env

    def _am(self, signal: np.ndarray, t: np.ndarray, params: ModulationParams) -> np.ndarray:
        """Amplitude Modulation."""
        mod = 1.0 - params.depth * (1.0 - np.sin(2 * np.pi * params.rate * t)) / 2.0
        if signal.ndim == 2:
            return signal * mod[:, np.newaxis]
        return signal * mod

    def _fm(self, signal: np.ndarray, t: np.ndarray, params: ModulationParams) -> np.ndarray:
        """
        Frequency Modulation - achieved by time-warping the signal.
        For real-time use, this modulates the playback speed.
        """
        num_samples = len(t)
        # Create a modulated time index for pre-existing audio.
        indices = np.arange(num_samples) + fm_time_offset(t, params.rate, params.depth) * self.sample_rate
        indices = np.clip(indices, 0, num_samples - 1).astype(int)
        if signal.ndim == 2:
            return signal[indices]
        return signal[indices]

    def _pwm(self, signal: np.ndarray, t: np.ndarray, params: ModulationParams) -> np.ndarray:
        """Pulse Width Modulation effect."""
        mod_duty = 0.5 + params.depth * 0.4 * np.sin(2 * np.pi * params.rate * t)
        threshold = 2.0 * mod_duty - 1.0
        if signal.ndim == 2:
            mask_l = np.where(signal[:, 0] > threshold, 1.0, -1.0)
            mask_r = np.where(signal[:, 1] > threshold, 1.0, -1.0)
            return np.column_stack([mask_l, mask_r])
        return np.where(signal > threshold, 1.0, -1.0)

    def _tremolo(self, signal: np.ndarray, t: np.ndarray, params: ModulationParams) -> np.ndarray:
        """Tremolo - rhythmic amplitude variation."""
        mod = 1.0 - params.depth * (1.0 + np.sin(2 * np.pi * params.rate * t)) / 2.0
        if signal.ndim == 2:
            return signal * mod[:, np.newaxis]
        return signal * mod

    def _ramp_up(self, signal: np.ndarray, t: np.ndarray, params: ModulationParams) -> np.ndarray:
        """Gradual intensity increase.

        Uses absolute time so the ramp progresses across buffers.
        ``rate`` controls the ramp speed: full ramp duration = 1/rate seconds.
        """
        ramp_duration = max(1.0 / params.rate, 0.1) if params.rate > 0 else 100.0
        ramp = np.clip(t / ramp_duration, 0.0, 1.0)
        base = 1.0 - params.depth
        mod = base + params.depth * ramp
        if signal.ndim == 2:
            return signal * mod[:, np.newaxis]
        return signal * mod

    def _ramp_down(self, signal: np.ndarray, t: np.ndarray, params: ModulationParams) -> np.ndarray:
        """Gradual intensity decrease.

        Uses absolute time so the ramp progresses across buffers.
        ``rate`` controls the ramp speed: full ramp duration = 1/rate seconds.
        """
        ramp_duration = max(1.0 / params.rate, 0.1) if params.rate > 0 else 100.0
        ramp = np.clip(1.0 - t / ramp_duration, 0.0, 1.0)
        base = 1.0 - params.depth
        mod = base + params.depth * ramp
        if signal.ndim == 2:
            return signal * mod[:, np.newaxis]
        return signal * mod

    def _wave(self, signal: np.ndarray, t: np.ndarray, params: ModulationParams) -> np.ndarray:
        """Wave-shaped intensity pattern (sine envelope)."""
        mod = 1.0 - params.depth * (1.0 - np.abs(np.sin(np.pi * params.rate * t)))
        if signal.ndim == 2:
            return signal * mod[:, np.newaxis]
        return signal * mod

    def _grouped(self, signal: np.ndarray, t: np.ndarray, params: ModulationParams) -> np.ndarray:
        """Repeat an accent, two lighter pulses, and a rest."""
        beat = t * params.rate
        accent = np.array([1.0, 0.62, 0.78, 0.0])[np.floor(beat).astype(np.int64) % 4]
        pulse = np.sin(np.pi * (beat % 1.0)) ** 2
        gain = 1.0 - params.depth * (1.0 - accent * pulse)
        return signal * (gain[:, None] if signal.ndim == 2 else gain)
