"""
Waveform generators for E-Stim 2B audio signals.

Provides basic waveform shapes and composite waveforms optimized
for electro-stimulation. All generators produce numpy arrays of
float64 samples in the range [-1.0, 1.0].
"""

import numpy as np
from enum import Enum
from typing import Optional


class WaveformType(Enum):
    """Available waveform types."""
    SINE = "sine"
    SQUARE = "square"
    TRIANGLE = "triangle"
    SAWTOOTH = "sawtooth"
    PULSE = "pulse"
    NOISE = "noise"
    CHIRP = "chirp"
    BURST = "burst"


def sweepCycles(times, start, end, duration):
    cycles = start * times
    if end is not None and duration > 0:
        sweepTime = np.clip(times, 0, duration)
        cycles += (end - start) * sweepTime * (times - .5 * sweepTime) / duration
    return cycles


def sweepFrequency(time, start, end, duration):
    return start if end is None else start + (end - start) * min(1, max(0, time / duration))


class WaveformGenerator:
    """
    Generates audio waveforms suitable for E-Stim 2B input.

    All waveforms are generated as numpy arrays with values in [-1.0, 1.0].
    The generator maintains phase continuity for real-time streaming,
    even across frequency changes (no clicks/pops).
    """

    def __init__(self, sample_rate: int = 44100):
        self.sample_rate = sample_rate
        self._phase = 0.0        # Phase accumulator (radians, mod 2π)
        self._sample_count = 0   # Global sample count for non-phase-aware types

    def reset_phase(self):
        """Reset the phase accumulator."""
        self._phase = 0.0
        self._sample_count = 0

    def generate(
        self,
        waveform_type: WaveformType,
        frequency: float,
        duration: float = None,
        num_samples: int = None,
        amplitude: float = 1.0,
        duty_cycle: float = 0.5,
        phase_offset: float = 0.0,
        continuous: bool = False,
        time_offset: Optional[np.ndarray] = None,
    ) -> np.ndarray:
        """
        Generate a waveform.

        Args:
            waveform_type: Type of waveform to generate
            frequency: Frequency in Hz
            duration: Duration in seconds (mutually exclusive with num_samples)
            num_samples: Number of samples to generate
            amplitude: Peak amplitude [0.0, 1.0]
            duty_cycle: Duty cycle for pulse waveform [0.0, 1.0]
            phase_offset: Phase offset in radians
            continuous: If True, maintain phase continuity between calls
                        (smooth across frequency changes — no clicks)

        Returns:
            numpy array of float64 samples
        """
        if duration is not None:
            num_samples = int(self.sample_rate * duration)
        elif num_samples is None:
            raise ValueError("Either duration or num_samples must be specified")

        if continuous:
            # ── Phase-accumulator approach ──────────────────────
            # Increment phase by (2π × freq / sr) per sample.
            # Because the starting phase is carried over from the previous
            # buffer, changing frequency between calls produces NO
            # discontinuity — the waveform simply continues from where it
            # left off, just at a different speed.
            phase_inc = 2 * np.pi * frequency / self.sample_rate
            phase = self._phase + phase_offset + np.arange(num_samples) * phase_inc
            # Store final phase for next call (keep within [0, 2π) to
            # avoid float precision loss over long playback)
            self._phase = (phase[-1] + phase_inc) % (2 * np.pi) if num_samples > 0 else self._phase
            self._sample_count += num_samples
        else:
            # One-shot (preview, export) — no state kept
            t = np.arange(num_samples) / self.sample_rate
            phase = 2 * np.pi * frequency * t + phase_offset

        # For chirp/burst we still need a time array
        t: np.ndarray = np.empty(0)
        if waveform_type in (WaveformType.CHIRP, WaveformType.BURST):
            if continuous:
                t = (np.arange(num_samples) + self._sample_count - num_samples) / self.sample_rate
            else:
                t = np.arange(num_samples) / self.sample_rate

        if time_offset is not None:
            phase += 2 * np.pi * frequency * time_offset
            if len(t):
                t = t + time_offset
        return self._render(waveform_type, phase, t, frequency, amplitude, duty_cycle,
                            duration or num_samples / self.sample_rate)

    def render_at(self, waveform_type: WaveformType, times: np.ndarray, frequency: float,
                  amplitude: float, duty_cycle: float, duration: float,
                  phase_offset: float = 0.0, end_frequency=None) -> np.ndarray:
        if waveform_type is WaveformType.CHIRP:
            waveform_type = WaveformType.SINE
            if end_frequency is None:
                end_frequency = 2 * frequency
        cycles = sweepCycles(times, frequency, end_frequency, duration)
        phase = 2 * np.pi * cycles + phase_offset
        return self._render(waveform_type, phase, times, frequency, amplitude, duty_cycle, duration)

    def _render(self, waveform_type, phase, t, frequency, amplitude, duty_cycle, duration):
        generators = {
            WaveformType.SINE: self._sine,
            WaveformType.SQUARE: self._square,
            WaveformType.TRIANGLE: self._triangle,
            WaveformType.SAWTOOTH: self._sawtooth,
            WaveformType.PULSE: lambda p: self._pulse(p, duty_cycle),
            WaveformType.NOISE: lambda p: self._noise(len(p)),
            WaveformType.CHIRP: lambda p: self._chirp(t, frequency, frequency * 2, duration),
            WaveformType.BURST: lambda p: self._burst(t, frequency, duty_cycle, p),
        }

        generator = generators.get(waveform_type)
        if generator is None:
            raise ValueError(f"Unknown waveform type: {waveform_type}")

        signal = generator(phase) * amplitude
        return np.clip(signal, -1.0, 1.0)

    def generate_realtime_block(
        self,
        waveform_type: WaveformType,
        frequency: float,
        num_samples: int,
        amplitude: float = 1.0,
        duty_cycle: float = 0.5,
    ) -> np.ndarray:
        """
        Generate a block of samples for real-time streaming.
        Automatically maintains phase continuity.
        """
        return self.generate(
            waveform_type=waveform_type,
            frequency=frequency,
            num_samples=num_samples,
            amplitude=amplitude,
            duty_cycle=duty_cycle,
            continuous=True,
        )

    # --- Waveform implementations ---

    @staticmethod
    def _sine(phase: np.ndarray) -> np.ndarray:
        """Pure sine wave."""
        return np.sin(phase)

    @staticmethod
    def _square(phase: np.ndarray) -> np.ndarray:
        """Square wave."""
        return np.sign(np.sin(phase))

    @staticmethod
    def _triangle(phase: np.ndarray) -> np.ndarray:
        """Triangle wave."""
        return 2.0 * np.abs(2.0 * (phase / (2 * np.pi) % 1.0) - 1.0) - 1.0

    @staticmethod
    def _sawtooth(phase: np.ndarray) -> np.ndarray:
        """Sawtooth wave."""
        return 2.0 * (phase / (2 * np.pi) % 1.0) - 1.0

    @staticmethod
    def _pulse(phase: np.ndarray, duty_cycle: float) -> np.ndarray:
        """Pulse wave with variable duty cycle."""
        normalized = phase / (2 * np.pi) % 1.0
        return np.where(normalized < duty_cycle, 1.0, -1.0)

    @staticmethod
    def _noise(num_samples: int) -> np.ndarray:
        """White noise."""
        return np.random.uniform(-1.0, 1.0, num_samples)

    @staticmethod
    def _chirp(t: np.ndarray, freq_start: float, freq_end: float, duration: float) -> np.ndarray:
        """Frequency sweep (chirp) from freq_start to freq_end."""
        if duration <= 0:
            duration = 1.0
        k = (freq_end - freq_start) / duration
        phase = 2 * np.pi * (freq_start * t + 0.5 * k * t ** 2)
        return np.sin(phase)

    @staticmethod
    def _burst(t: np.ndarray, frequency: float, duty_cycle: float, phase: np.ndarray) -> np.ndarray:
        """
        Burst pattern - periodic bursts of sine waves.
        duty_cycle controls the on/off ratio of the burst envelope.
        """
        burst_freq = frequency / 10  # Burst rate is 1/10 of carrier
        envelope = np.where((burst_freq * t % 1.0) < duty_cycle, 1.0, 0.0)
        return np.sin(phase) * envelope


class StereoWaveformGenerator:
    """
    Stereo waveform generator for E-Stim 2B dual channel output.

    Left channel  → E-Stim Channel A
    Right channel → E-Stim Channel B
    """

    def __init__(self, sample_rate: int = 44100):
        self.sample_rate = sample_rate
        self.channel_a = WaveformGenerator(sample_rate)
        self.channel_b = WaveformGenerator(sample_rate)

    def reset_phase(self):
        """Reset phase on both channels."""
        self.channel_a.reset_phase()
        self.channel_b.reset_phase()

    def generate_stereo(
        self,
        # Channel A (Left) parameters
        waveform_a: WaveformType = WaveformType.SINE,
        frequency_a: float = 100.0,
        amplitude_a: float = 1.0,
        duty_cycle_a: float = 0.5,
        # Channel B (Right) parameters
        waveform_b: WaveformType = WaveformType.SINE,
        frequency_b: float = 100.0,
        amplitude_b: float = 1.0,
        duty_cycle_b: float = 0.5,
        # Common parameters
        duration: float = None,
        num_samples: int = None,
        continuous: bool = False,
    ) -> np.ndarray:
        """
        Generate stereo audio with independent channel control.

        Returns:
            numpy array of shape (num_samples, 2) - column 0 = left/A, column 1 = right/B
        """
        left = self.channel_a.generate(
            waveform_type=waveform_a,
            frequency=frequency_a,
            duration=duration,
            num_samples=num_samples,
            amplitude=amplitude_a,
            duty_cycle=duty_cycle_a,
            continuous=continuous,
        )
        right = self.channel_b.generate(
            waveform_type=waveform_b,
            frequency=frequency_b,
            duration=duration,
            num_samples=num_samples,
            amplitude=amplitude_b,
            duty_cycle=duty_cycle_b,
            continuous=continuous,
        )

        return np.column_stack([left, right])

    def generate_stereo_block(
        self,
        num_samples: int,
        waveform_a: WaveformType = WaveformType.SINE,
        frequency_a: float = 100.0,
        amplitude_a: float = 1.0,
        duty_cycle_a: float = 0.5,
        waveform_b: WaveformType = WaveformType.SINE,
        frequency_b: float = 100.0,
        amplitude_b: float = 1.0,
        duty_cycle_b: float = 0.5,
    ) -> np.ndarray:
        """Generate a stereo block for real-time streaming (returns float32)."""
        stereo = self.generate_stereo(
            waveform_a=waveform_a,
            frequency_a=frequency_a,
            amplitude_a=amplitude_a,
            duty_cycle_a=duty_cycle_a,
            waveform_b=waveform_b,
            frequency_b=frequency_b,
            amplitude_b=amplitude_b,
            duty_cycle_b=duty_cycle_b,
            num_samples=num_samples,
            continuous=True,
        )
        # Ensure float32 for the audio callback (avoids per-buffer conversion)
        if stereo.dtype != np.float32:
            stereo = stereo.astype(np.float32)
        return stereo
