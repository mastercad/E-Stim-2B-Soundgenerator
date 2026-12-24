"""
Automatic session generator for E-Stim 2B.

Generates dynamic sessions based on user-defined parameters such as:
- Preferred waveforms and frequencies
- Intensity curve (gentle start, build-up, climax, cool-down)
- Session duration and number of phases
- Variation and randomness levels
"""

import random
import numpy as np
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import List, Optional, Tuple

from .waveforms import WaveformType
from .modulation import ModulationType, ModulationParams, EnvelopeADSR, rampModulations, fm_time_offset
from .patterns import PatternSegment, ChannelConfig, TransitionType
from .session import Session
from .session_render import SessionRenderer


class IntensityCurve(Enum):
    """Predefined intensity curves for session generation."""
    AUTOMATIC = "automatic"
    LINEAR_UP = "linear_up"           # Steady increase
    LINEAR_DOWN = "linear_down"       # Steady decrease
    TRIANGLE = "triangle"             # Up then down
    WAVE = "wave"                     # Multiple peaks
    PLATEAU = "plateau"               # Build up, sustain, release
    RANDOM = "random"                 # Randomized intensity
    ESCALATION = "escalation"         # Staircase up with breaks
    TEASE = "tease"                   # Build up, drop, repeat, climax


class SessionStyle(Enum):
    """Session style presets."""
    RELAXATION = "relaxation"         # Gentle, flowing
    RHYTHMIC = "rhythmic"             # Beat-based
    INTENSE = "intense"               # Strong, dynamic
    TEASING = "teasing"               # Variable, unpredictable
    MEDITATION = "meditation"         # Steady, monotone
    ADVENTURE = "adventure"           # Diverse patterns
    MIX = "mix"                       # Alternate distinct motifs


    @property
    def allows_pause_segments(self):
        return self not in (SessionStyle.RELAXATION, SessionStyle.MEDITATION)


_CONTOURS = {
    # Slow gain landmarks within a phase. The style controls the shape and contrast.
    SessionStyle.RELAXATION: ((.82, 1, .84), (.88, .78, 1, .9)),
    SessionStyle.RHYTHMIC: ((.66, 1, .72, .94, .64), (.74, .94, .6, .84, 1, .7)),
    SessionStyle.INTENSE: ((.64, .92, .74, 1, .68), (.76, 1, .61, .93, .76)),
    SessionStyle.TEASING: ((.58, .92, .55, 1, .63), (.9, .56, .76, 1, .58, .82)),
    SessionStyle.MEDITATION: ((.9, 1, .92), (.93, .88, .96, 1)),
    SessionStyle.ADVENTURE: ((.76, 1, .63, .95, .7), (.63, .82, .64, 1, .76, .9)),
}

_STYLE_PULSES = {
    SessionStyle.RELAXATION: ("flow", "", "slow"),
    SessionStyle.MEDITATION: ("slow", "", ""),
    SessionStyle.RHYTHMIC: ("double", "reply", "syncopated"),
    SessionStyle.INTENSE: ("syncopated", "double", ""),
    SessionStyle.TEASING: ("reply", "rests", "flow"),
    SessionStyle.ADVENTURE: ("reply", "syncopated", "rests", "double"),
}

# Probability of isolated channel passages and approximate time per turn.
_CHANNEL_TURNS = {
    SessionStyle.MEDITATION: (.25, 7.0),
    SessionStyle.RELAXATION: (.35, 5.0),
    SessionStyle.RHYTHMIC: (.65, 2.5),
    SessionStyle.INTENSE: (.65, 2.0),
    SessionStyle.TEASING: (.75, 3.0),
    SessionStyle.ADVENTURE: (.65, 3.0),
}

_DEFAULT_CARRIER_RANGE = (200.0, 800.0)


# ── Style profiles: strict parameter constraints per session style ────
#
# Based on analysis of ~4000 real E-Stim audio files (Claude SSG, BigTip,
# EFun, Sparkie, Yoda, Stimaddict, Henk, etc.) the key characteristics
# of professional E-Stim signals are:
#
#   1. HIGH carrier frequencies: 200-1000 Hz (typically 300-800 Hz)
#      – this is what the E-Stim device converts to electrical pulses
#   2. Rich harmonic content: square/pulse/saw waveforms, not just sine
#   3. AM modulation at 0.5-10 Hz creates the "feel" pattern (throbbing,
#      pulsing, rhythmic sensations)
#   4. Significant stereo independence: L/R channels often have
#      different amplitudes, modulation depth, or slight frequency offsets
#   5. Slow frequency evolution: carrier drifts gradually over 30-200s
#   6. Pulse/burst patterns: variable duty cycles for texture variety
#
_STYLE_PROFILES = {
    SessionStyle.RELAXATION: {
        # Smooth carrier, moderate frequency, slow gentle AM
        'waveforms': [WaveformType.SINE, WaveformType.TRIANGLE],
        'freq_range': (200.0, 500.0),
        'preferred_frequencies': [250, 300, 350, 400],
        'modulations': [ModulationType.TREMOLO, ModulationType.WAVE, ModulationType.AM],
        'mod_rate_range': (0.3, 2.0),
        'mod_depth_range': (0.3, 0.6),
        'modulation_probability': 0.85,
        'transition_duration_range': (3.0, 6.0),
        'max_freq_drift': 0.08,
        'waveform_change_prob': 0.10,
        'channel_symmetry_bias': 0.6,      # moderate L/R independence
        'duty_cycle_range': (0.3, 0.7),
        'stereo_freq_offset': (0.0, 15.0), # slight L/R detuning
    },
    SessionStyle.RHYTHMIC: {
        # Pulse/square carrier, rhythmic AM creating beat patterns
        'waveforms': [WaveformType.SQUARE, WaveformType.PULSE, WaveformType.SINE],
        'freq_range': (300.0, 700.0),
        'preferred_frequencies': [350, 440, 500, 600],
        'modulations': [ModulationType.AM, ModulationType.TREMOLO, ModulationType.WAVE,
                        ModulationType.GROUPED],
        'mod_rate_range': (1.0, 6.0),
        'mod_depth_range': (0.4, 0.8),
        'modulation_probability': 0.90,
        'transition_duration_range': (2.0, 4.0),
        'max_freq_drift': 0.12,
        'waveform_change_prob': 0.25,
        'channel_symmetry_bias': 0.4,
        'duty_cycle_range': (0.2, 0.6),
        'stereo_freq_offset': (0.0, 30.0),
    },
    SessionStyle.INTENSE: {
        # Harsh carrier (square/saw/pulse), high freq, strong fast AM
        'waveforms': [WaveformType.SQUARE, WaveformType.SAWTOOTH, WaveformType.PULSE],
        'freq_range': (400.0, 900.0),
        'preferred_frequencies': [480, 560, 640, 800],
        'modulations': [ModulationType.AM, ModulationType.TREMOLO, ModulationType.FM],
        'mod_rate_range': (2.0, 10.0),
        'mod_depth_range': (0.5, 0.9),
        'modulation_probability': 0.95,
        'transition_duration_range': (1.5, 3.0),
        'max_freq_drift': 0.15,
        'waveform_change_prob': 0.30,
        'channel_symmetry_bias': 0.3,
        'duty_cycle_range': (0.15, 0.5),
        'stereo_freq_offset': (5.0, 50.0),
    },
    SessionStyle.TEASING: {
        # Variable carrier, unpredictable AM, high stereo independence
        'waveforms': [WaveformType.SINE, WaveformType.PULSE, WaveformType.SQUARE,
                      WaveformType.TRIANGLE],
        'freq_range': (250.0, 700.0),
        'preferred_frequencies': [300, 400, 500, 600],
        'modulations': [ModulationType.WAVE, ModulationType.TREMOLO,
                        ModulationType.RAMP_UP, ModulationType.RAMP_DOWN, ModulationType.AM],
        'mod_rate_range': (0.5, 5.0),
        'mod_depth_range': (0.3, 0.8),
        'modulation_probability': 0.85,
        'transition_duration_range': (2.0, 4.0),
        'max_freq_drift': 0.15,
        'waveform_change_prob': 0.30,
        'channel_symmetry_bias': 0.3,
        'duty_cycle_range': (0.2, 0.7),
        'stereo_freq_offset': (0.0, 40.0),
    },
    SessionStyle.MEDITATION: {
        # Smooth sine carrier, low-moderate freq, very slow AM
        'waveforms': [WaveformType.SINE, WaveformType.TRIANGLE],
        'freq_range': (200.0, 400.0),
        'preferred_frequencies': [250, 300, 350],
        'modulations': [ModulationType.WAVE, ModulationType.TREMOLO],
        'mod_rate_range': (0.2, 1.0),
        'mod_depth_range': (0.2, 0.5),
        'modulation_probability': 0.80,
        'transition_duration_range': (4.0, 8.0),
        'max_freq_drift': 0.05,
        'waveform_change_prob': 0.08,
        'channel_symmetry_bias': 0.7,
        'duty_cycle_range': (0.4, 0.7),
        'stereo_freq_offset': (0.0, 5.0),
    },
    SessionStyle.ADVENTURE: {
        # Full range of carriers and modulations, high variety
        'waveforms': [WaveformType.SINE, WaveformType.SQUARE, WaveformType.TRIANGLE,
                      WaveformType.SAWTOOTH, WaveformType.PULSE, WaveformType.BURST],
        'freq_range': (200.0, 900.0),
        'preferred_frequencies': [300, 440, 500, 640, 800],
        'modulations': [ModulationType.AM, ModulationType.FM,
                        ModulationType.TREMOLO, ModulationType.WAVE,
                        ModulationType.RAMP_UP, ModulationType.RAMP_DOWN],
        'mod_rate_range': (0.5, 8.0),
        'mod_depth_range': (0.3, 0.8),
        'modulation_probability': 0.90,
        'transition_duration_range': (1.5, 4.0),
        'max_freq_drift': 0.20,
        'waveform_change_prob': 0.35,
        'channel_symmetry_bias': 0.35,
        'duty_cycle_range': (0.15, 0.7),
        'stereo_freq_offset': (0.0, 60.0),
    },
}


@dataclass
class GeneratorConfig:
    """Configuration for the automatic session generator."""

    # General
    session_name: str = "Generierte Session"
    total_duration: float = 300.0     # Total session duration in seconds (5 min default)
    num_phases: int = 0               # Number of phases (0 = auto based on duration)

    # Style and curve
    style: SessionStyle = SessionStyle.RHYTHMIC
    intensity_curve: IntensityCurve = IntensityCurve.AUTOMATIC

    # Intensity range
    min_intensity: float = 0.2        # Minimum amplitude [0.0, 1.0]
    max_intensity: float = 0.9        # Maximum amplitude [0.0, 1.0]

    # Frequency preferences (carrier frequency for E-Stim)
    preferred_frequencies: List[float] = field(default_factory=lambda: [300, 400, 500, 600, 800])
    freq_range: Tuple[float, float] = _DEFAULT_CARRIER_RANGE

    # Waveform preferences
    allowed_waveforms: List[WaveformType] = field(default_factory=lambda: [
        WaveformType.SINE, WaveformType.SQUARE, WaveformType.TRIANGLE,
        WaveformType.SAWTOOTH, WaveformType.PULSE
    ])

    # Modulation preferences
    allowed_modulations: List[ModulationType] = field(default_factory=lambda: [
        ModulationType.AM, ModulationType.TREMOLO, ModulationType.WAVE
    ])
    modulation_probability: float = 0.85  # E-Stim signals almost always have AM

    # Variation
    randomness: float = 0.3           # Overall randomness [0.0, 1.0]
    channel_symmetry: float = 0.4     # How similar A and B should be [0.0=independent, 1.0=identical]

    # Transitions
    transition_duration: float = 2.0  # Default transition time
    preferred_transition: TransitionType = TransitionType.CROSSFADE

    # Envelope
    use_envelopes: bool = True
    envelope_probability: float = 0.4
    allow_pauses: bool = True


class SessionGenerator:
    """
    Automatically generates E-Stim sessions based on configuration parameters.

    Creates varied, dynamic sessions that follow an intensity curve
    while respecting user preferences for waveforms, frequencies, and modulation.
    """

    def __init__(self, config: GeneratorConfig = None):
        self.config = config or GeneratorConfig()

    def generate(self, config: GeneratorConfig = None) -> Session:
        """
        Generate a complete session based on the configuration.

        Returns a Session object with all segments configured.
        """
        cfg = config or self.config
        maximum = float(np.clip(cfg.max_intensity, 0.0, 1.0))
        minimum = float(np.clip(cfg.min_intensity, 0.0, maximum))
        cfg = replace(cfg, min_intensity=minimum, max_intensity=maximum)

        session = Session(
            name=cfg.session_name,
            smooth_handoffs=True,
            allow_pulse_rests=False,
            description=f"Auto-generiert | Stil: {cfg.style.value} | "
                       f"Kurve: {cfg.intensity_curve.value}",
        )

        # Determine number of phases
        num_phases = cfg.num_phases if cfg.num_phases > 0 else self._auto_num_phases(cfg)

        # Generate intensity curve
        intensities = self._generate_intensity_curve(cfg, num_phases)

        # Calculate segment durations
        durations = self._generate_durations(cfg, num_phases)

        # Generate each segment (pass previous for smooth transitions)
        prev_segment = None
        prev_style = None
        remaining_styles = []
        exchange_phase = random.randrange(num_phases)
        for i in range(num_phases):
            if cfg.style == SessionStyle.MIX:
                if not remaining_styles:
                    remaining_styles = list(_CONTOURS)
                    random.shuffle(remaining_styles)
                    if remaining_styles[-1] == prev_style:
                        remaining_styles[-1], remaining_styles[0] = remaining_styles[0], remaining_styles[-1]
                style = remaining_styles.pop()
                phase_config = replace(cfg, style=style)
            else:
                style, phase_config = cfg.style, cfg
            gentle = not style.allows_pause_segments
            floor = cfg.max_intensity * (.22 if gentle else .12)
            segment = self._generate_segment(
                cfg=phase_config,
                index=i,
                total_phases=num_phases,
                intensity=max(floor, intensities[i]),
                duration=durations[i],
                prev_segment=prev_segment if prev_style == style else None,
            )
            segment.channel_sequence = self._channel_sequence(style, durations[i], i == exchange_phase)
            if gentle:
                segment.channel_floor = .60
            session.add_segment(segment)
            prev_segment, prev_style = segment, style

        if cfg.allow_pauses and cfg.style.allows_pause_segments:
            insert_pause_segments(session, random)
        plan_generated_transitions(session)
        for segment in session.segments:
            if not segment.is_pause:
                for modulation in (segment.modulation_a, segment.modulation_b):
                    if modulation.mod_type in rampModulations:
                        modulation.rate = 1 / segment.duration
        return session

    @staticmethod
    def _channel_sequence(style, duration, include_both_modes):
        probability, seconds_per_turn = _CHANNEL_TURNS[style]
        if not include_both_modes and random.random() >= probability:
            return []
        turns = max(2, round(duration / (seconds_per_turn * random.uniform(.8, 1.25))))
        first, second = random.sample(("a", "b"), 2)
        sequence = [first, second] * (turns // 2)
        if turns % 2:
            sequence.append(first)
        if include_both_modes or random.random() < .4:
            sequence.insert(random.randrange(len(sequence) + 1), "stereo")
        return sequence

    def _auto_num_phases(self, cfg: GeneratorConfig) -> int:
        """Determine optimal number of phases based on duration and style."""
        base_phase_duration = {
            SessionStyle.RELAXATION: 30.0,
            SessionStyle.RHYTHMIC: 20.0,
            SessionStyle.INTENSE: 15.0,
            SessionStyle.TEASING: 12.0,
            SessionStyle.MEDITATION: 45.0,
            SessionStyle.ADVENTURE: 18.0,
            SessionStyle.MIX: 10.0,
        }
        duration = base_phase_duration.get(cfg.style, 20.0)
        num = max(3, int(cfg.total_duration / duration))
        # For long sessions (>30min): vary segment length more to avoid monotony
        if cfg.total_duration > 1800:
            # Mix short and long segments — aim for 15-45s average
            num = max(num, int(cfg.total_duration / 25))
        return min(num, 500)  # Allow many phases for very long sessions

    def _generate_intensity_curve(self, cfg: GeneratorConfig, num_phases: int) -> List[float]:
        """Generate intensity values for each phase based on the selected curve."""
        t = np.linspace(0, 1, num_phases)
        if cfg.intensity_curve == IntensityCurve.AUTOMATIC:
            contrast = {
                SessionStyle.MEDITATION: .16, SessionStyle.RELAXATION: .28,
                SessionStyle.RHYTHMIC: .5, SessionStyle.INTENSE: .55,
                SessionStyle.TEASING: .6, SessionStyle.ADVENTURE: .56, SessionStyle.MIX: .65,
            }[cfg.style]
            landmarks = np.linspace(0, 1, max(3, (num_phases + 1) // 2))
            values = np.array([-.65 if i % 2 == 0 else .7 for i in range(len(landmarks))])
            values += np.random.uniform(-.25, .25, len(values)) * cfg.randomness
            positions = t * (len(landmarks) - 1)
            left = np.minimum(positions.astype(int), len(landmarks) - 2)
            blend = positions - left
            blend = blend * blend * (3 - 2 * blend)
            raw = .58 + contrast * (values[left] * (1 - blend) + values[left + 1] * blend)
            return (cfg.min_intensity + np.clip(raw, 0.0, 1.0)
                    * (cfg.max_intensity - cfg.min_intensity)).tolist()

        curves = {
            IntensityCurve.LINEAR_UP: t,
            IntensityCurve.LINEAR_DOWN: 1.0 - t,
            IntensityCurve.TRIANGLE: 1.0 - np.abs(2.0 * t - 1.0),
            IntensityCurve.WAVE: 0.5 + 0.5 * np.sin(2 * np.pi * t * 2),
            IntensityCurve.PLATEAU: self._plateau_curve(t),
            IntensityCurve.RANDOM: np.random.uniform(0, 1, num_phases),
            IntensityCurve.ESCALATION: self._escalation_curve(t),
            IntensityCurve.TEASE: self._tease_curve(t),
        }

        raw = curves.get(cfg.intensity_curve, t)

        # Add randomness
        if cfg.randomness > 0:
            variation = np.random.uniform(-cfg.randomness * 0.3, cfg.randomness * 0.3, num_phases)
            for index in range(1, num_phases):
                variation[index] = 0.65 * variation[index - 1] + 0.35 * variation[index]
            raw = np.clip(raw + variation, 0, 1)

        # Scale to min/max intensity range
        intensities = cfg.min_intensity + raw * (cfg.max_intensity - cfg.min_intensity)
        return intensities.tolist()

    @staticmethod
    def _plateau_curve(t: np.ndarray) -> np.ndarray:
        """Build up → plateau → release intensity curve."""
        result = np.zeros_like(t)
        for i, v in enumerate(t):
            if v < 0.2:
                result[i] = v / 0.2
            elif v < 0.8:
                result[i] = 1.0
            else:
                result[i] = (1.0 - v) / 0.2
        return result

    @staticmethod
    def _escalation_curve(t: np.ndarray) -> np.ndarray:
        """Staircase escalation with small drops between steps."""
        steps = 5
        result = np.zeros_like(t)
        for i, v in enumerate(t):
            step = int(v * steps)
            within_step = (v * steps) % 1.0
            base = step / steps
            # Small rise within each step
            result[i] = base + (1.0 / steps) * within_step * 0.8
        return np.clip(result, 0, 1)

    @staticmethod
    def _tease_curve(t: np.ndarray) -> np.ndarray:
        """Tease curve: build up, sudden drop, repeat, final climax."""
        result = np.zeros_like(t)
        for i, v in enumerate(t):
            if v < 0.3:
                # Build up
                result[i] = v / 0.3 * 0.7
            elif v < 0.35:
                # Drop
                result[i] = 0.2
            elif v < 0.6:
                # Build up again
                result[i] = 0.2 + (v - 0.35) / 0.25 * 0.8
            elif v < 0.65:
                # Drop again
                result[i] = 0.3
            elif v < 0.9:
                # Final build
                result[i] = 0.3 + (v - 0.65) / 0.25 * 0.7
            else:
                # Peak and release
                result[i] = 1.0 - (v - 0.9) / 0.1 * 0.5
        return result

    def _generate_durations(self, cfg: GeneratorConfig, num_phases: int) -> List[float]:
        """Generate segment durations that sum to total_duration."""
        if num_phases == 0:
            return []

        # Base equal distribution
        base_duration = cfg.total_duration / num_phases

        # Add variation based on randomness
        durations = []
        for i in range(num_phases):
            variation = 1.0 + random.uniform(-cfg.randomness * 0.5, cfg.randomness * 0.5)
            phrase_lengths = (1.15, .81, 1.31, .73)
            contrast = .45 if cfg.style in (SessionStyle.MEDITATION, SessionStyle.RELAXATION) else 1.0
            d = base_duration * variation * (1 + contrast * (phrase_lengths[i % 4] - 1))
            # For longer sessions: allow wider duration range (5s–90s) for variety
            if cfg.total_duration > 600:
                # Occasionally produce short bursts or long sustained segments
                if random.random() < 0.15:
                    d = random.uniform(3.0, 8.0)  # short burst
                elif random.random() < 0.10:
                    d = random.uniform(45.0, 90.0)  # sustained
            durations.append(d)

        # Normalize to match total duration
        total = sum(durations)
        scale = cfg.total_duration / total
        durations = [d * scale for d in durations]

        # Ensure minimum segment duration of 3 seconds
        floor = min(3.0, base_duration)
        excess = sum(max(0.0, d - floor) for d in durations)
        if excess:
            remaining = cfg.total_duration - floor * num_phases
            return [floor + max(0.0, d - floor) * remaining / excess for d in durations]

        return durations

    def _get_profile(self, cfg: GeneratorConfig) -> dict:
        """Get the style profile for the current session style."""
        profile = _STYLE_PROFILES.get(cfg.style, _STYLE_PROFILES[SessionStyle.RHYTHMIC])
        requested_lo, requested_hi = sorted(cfg.freq_range)
        style_lo, style_hi = profile['freq_range']
        lo, hi = max(requested_lo, style_lo), min(requested_hi, style_hi)
        if lo > hi:
            lo, hi = requested_lo, requested_hi
        return {**profile, 'freq_range': (lo, hi),
                'preferred_frequencies': [f for f in profile['preferred_frequencies'] if lo <= f <= hi]}

    def _generate_segment(
        self,
        cfg: GeneratorConfig,
        index: int,
        total_phases: int,
        intensity: float,
        duration: float,
        prev_segment: Optional[PatternSegment] = None,
    ) -> PatternSegment:
        """Generate a single segment modelled on real E-Stim audio patterns.

        Architecture (based on analysis of ~4000 professional E-Stim files):

          Signal = Carrier(200-1000 Hz, rich waveform)
                 × AM_Envelope(0.5-10 Hz, depth 0.3-0.9)
                 × IntensityScale

        Left and right channels have independent but correlated
        parameters (frequency offsets, amplitude differences, different
        AM depths) to create spatial/travelling sensations.
        """
        profile = self._get_profile(cfg)
        sym_bias = profile.get('channel_symmetry_bias', cfg.channel_symmetry)
        # Effective symmetry: blend config slider with style recommendation
        eff_symmetry = cfg.channel_symmetry * 0.5 + sym_bias * 0.5

        # ── Carrier waveform (style-strict, prefer stability) ──
        waveform_a = self._select_waveform(profile, prev_segment, 'a')
        if random.random() < eff_symmetry:
            waveform_b = waveform_a
        else:
            waveform_b = self._select_waveform(profile, prev_segment, 'b')

        if waveform_a == WaveformType.BURST:
            waveform_a = WaveformType.SINE
        if waveform_b == WaveformType.BURST:
            waveform_b = WaveformType.SINE

        # ── Carrier frequency (gradual drift, high range) ──
        freq_a = self._select_frequency(profile, intensity, prev_segment, 'a', cfg.randomness)

        # Channel B: same carrier with optional stereo offset
        stereo_lo, stereo_hi = profile.get('stereo_freq_offset', (0.0, 20.0))
        if random.random() < eff_symmetry:
            # Slight detuning for spatial effect (like real E-Stim files)
            offset = random.uniform(stereo_lo, stereo_hi)
            if random.random() < 0.5:
                offset = -offset
            lo, hi = profile['freq_range']
            freq_b = float(np.clip(freq_a + offset, lo, hi))
        else:
            freq_b = self._select_frequency(profile, intensity, prev_segment, 'b', cfg.randomness)

        # ── Modulation: AM envelope is the core of E-Stim sensation ──
        mod_a = self._select_modulation(profile, intensity, prev_segment, 'a')

        # Channel B modulation: correlated but independent
        if random.random() < eff_symmetry * 0.7:
            # Similar modulation with slight rate/depth variation
            rate_lo, rate_hi = profile['mod_rate_range']
            depth_lo, depth_hi = profile['mod_depth_range']
            mod_b = ModulationParams(
                mod_type=mod_a.mod_type,
                rate=float(np.clip(
                    mod_a.rate * random.uniform(0.8, 1.2), rate_lo, rate_hi)),
                depth=float(np.clip(
                    mod_a.depth * random.uniform(0.7, 1.3), depth_lo, depth_hi)),
            )
        else:
            mod_b = self._select_modulation(profile, intensity, prev_segment, 'b')

        # ── Duty cycle: controls pulse width for PULSE/BURST waveforms ──
        dc_lo, dc_hi = profile.get('duty_cycle_range', (0.2, 0.7))
        duty_a = random.uniform(dc_lo, dc_hi)
        if random.random() < eff_symmetry:
            duty_b = duty_a * random.uniform(0.9, 1.1)
            duty_b = float(np.clip(duty_b, dc_lo, dc_hi))
        else:
            duty_b = random.uniform(dc_lo, dc_hi)

        # ── Amplitude: L/R independence for spatial effect ──
        amp_a = intensity
        if random.random() < eff_symmetry:
            amp_b = intensity * random.uniform(0.85, 1.0)
        else:
            # Significant L/R amplitude difference (like BT / Heaven and Hell)
            amp_b = intensity * random.uniform(0.5, 1.0)

        # Give each mood phrasing at two time scales: its usual modulation
        # and a slower contour that can evolve even over a sustained carrier.
        contour = list(_CONTOURS[cfg.style][index % len(_CONTOURS[cfg.style])])
        pulse_choices = _STYLE_PULSES[cfg.style]
        pulse_pattern = pulse_choices[index % len(pulse_choices)]
        if cfg.style == SessionStyle.RHYTHMIC and prev_segment is None:
            pulse_pattern = "double"
            rate_lo, rate_hi = profile['mod_rate_range']
            mod_a = ModulationParams(ModulationType.GROUPED, random.uniform(rate_lo, rate_hi), mod_a.depth)
        elif pulse_pattern and mod_a.mod_type == ModulationType.NONE:
            rate_lo, rate_hi = profile['mod_rate_range']
            mod_a.rate = random.uniform(rate_lo, rate_hi)

        lo, hi = profile['freq_range']
        glide = profile['max_freq_drift']
        freq_a, end_a = self._directedGlide(freq_a, lo, hi, glide, random.choice((-1, 0, 1)))
        freq_b, end_b = self._directedGlide(freq_b, lo, hi, glide * .7, random.choice((-1, 0, 1)))

        use_envelope = cfg.use_envelopes and random.random() < cfg.envelope_probability
        depthRange = (.12, .22) if not cfg.style.allows_pause_segments else (.25, .75)
        pulseRate = mod_a.rate if pulse_pattern else None
        mod_a, baseA = self._levelVariation(mod_a, duration, depthRange)
        mod_b, baseB = self._levelVariation(mod_b, duration, depthRange)
        envelope = (self._generate_envelope(cfg, duration, intensity)
                    if use_envelope else EnvelopeADSR())

        # ── Transition ──
        is_last = index == total_phases - 1
        td_lo, td_hi = profile['transition_duration_range']
        transition_dur = random.uniform(td_lo, td_hi)
        transition = TransitionType.FADE_OUT_IN if is_last else TransitionType.CROSSFADE

        # Phase name
        phase_name = self._get_phase_name(index, total_phases, cfg.style)

        segment = PatternSegment(
            name=phase_name,
            duration=duration,
            channel_a=ChannelConfig(
                waveform=waveform_a,
                frequency=freq_a,
                amplitude=amp_a,
                duty_cycle=duty_a,
                end_frequency=end_a,
            ),
            channel_b=ChannelConfig(
                waveform=waveform_b,
                frequency=freq_b,
                amplitude=amp_b,
                duty_cycle=duty_b,
                end_frequency=end_b,
            ),
            modulation_a=mod_a,
            modulation_b=mod_b,
            baseModulationA=baseA,
            baseModulationB=baseB,
            use_envelope=use_envelope,
            gain_contour=contour,
            pulse_pattern=pulse_pattern,
            pulseRate=pulseRate,
            envelope=envelope,
            transition=transition,
            transition_duration=min(transition_dur, duration * 0.3),
        )

        return segment

    @staticmethod
    def _directedGlide(start, lower, upper, amount, direction):
        if not direction or lower == upper:
            return start, start
        span = min(start * amount, upper - lower)
        if direction > 0:
            start = min(start, upper - span)
        else:
            start = max(start, lower + span)
        return start, min(upper, max(lower, start + direction * span))

    @staticmethod
    def _levelVariation(modulation, duration, depthRange):
        choice = random.choice((None, ModulationType.RAMP_UP, ModulationType.RAMP_DOWN))
        if modulation.mod_type in rampModulations:
            modulation = replace(modulation, mod_type=ModulationType.NONE)
        if choice is None:
            return modulation, None
        return ModulationParams(choice, 1 / duration, random.uniform(*depthRange)), modulation

    # ── Style-strict selection helpers ────────────────────────────────

    def _select_waveform(
        self, profile: dict, prev_segment: Optional[PatternSegment], channel: str,
    ) -> WaveformType:
        """Select a waveform strictly from the style profile.

        Prefers keeping the previous segment's waveform to avoid jarring
        changes.  The waveform_change_prob controls how often a switch
        happens.
        """
        allowed = profile['waveforms']
        if not allowed:
            return WaveformType.SINE

        if prev_segment is not None:
            prev_wf = (prev_segment.channel_a.waveform if channel == 'a'
                       else prev_segment.channel_b.waveform)
            if prev_wf in allowed and random.random() > profile['waveform_change_prob']:
                return prev_wf

        return random.choice(allowed)

    def _select_frequency(
        self, profile: dict, intensity: float,
        prev_segment: Optional[PatternSegment], channel: str,
        randomness: float,
    ) -> float:
        """Select carrier frequency within the style's range, drifting gradually.

        Real E-Stim files show carriers at 200-1000 Hz with slow drift
        over time (e.g. Claude SSG-C.7 Dynamique rises 600→700 Hz over 200s).
        """
        lo, hi = profile['freq_range']

        if prev_segment is not None:
            prev_freq = (prev_segment.channel_a.frequency if channel == 'a'
                         else prev_segment.channel_b.frequency)
            max_drift = profile['max_freq_drift']
            drift = random.uniform(-max_drift, max_drift)
            freq = prev_freq * (1.0 + drift)
        else:
            preferred = profile['preferred_frequencies']
            if preferred and random.random() > randomness:
                freq = random.choice(preferred)
            else:
                freq = random.uniform(lo, hi)

        return float(np.clip(freq, lo, hi))

    def _select_modulation(
        self, profile: dict, intensity: float,
        prev_segment: Optional[PatternSegment], channel: str,
    ) -> ModulationParams:
        """Select AM modulation — the core of E-Stim sensation patterns.

        Real E-Stim files use AM at 0.5-10 Hz with depth 0.3-0.9.
        This creates the pulsing/throbbing/rhythmic feel.
        Modulation is almost always present in professional E-Stim audio.
        """
        if random.random() > profile['modulation_probability']:
            return ModulationParams(mod_type=ModulationType.NONE)

        allowed = [m for m in profile['modulations'] if m != ModulationType.NONE]
        if not allowed:
            return ModulationParams(mod_type=ModulationType.NONE)

        rate_lo, rate_hi = profile['mod_rate_range']
        depth_lo, depth_hi = profile['mod_depth_range']

        # Prefer previous modulation type for smooth transitions
        if prev_segment is not None:
            prev_mod = (prev_segment.modulation_a if channel == 'a'
                        else prev_segment.modulation_b)
            prev_mod = prev_segment.signalModulation(0 if channel == 'a' else 1, prev_mod)
            if prev_mod.mod_type in allowed and random.random() < 0.35:
                new_rate = prev_mod.rate * random.uniform(0.85, 1.15)
                new_depth = prev_mod.depth * random.uniform(0.85, 1.15)
                return ModulationParams(
                    mod_type=prev_mod.mod_type,
                    rate=float(np.clip(new_rate, rate_lo, rate_hi)),
                    depth=float(np.clip(new_depth, depth_lo, depth_hi)),
                )

        if prev_segment is not None and len(allowed) > 1:
            allowed = [mode for mode in allowed if mode != prev_mod.mod_type]
        mod_type = random.choice(allowed)
        rate = random.uniform(rate_lo, rate_hi)
        # Higher intensity → deeper modulation for more pronounced effect
        depth = random.uniform(depth_lo, depth_hi) * (0.6 + 0.4 * intensity)
        depth = float(np.clip(depth, depth_lo, depth_hi))

        return ModulationParams(mod_type=mod_type, rate=rate, depth=depth)

    def _generate_envelope(self, cfg: GeneratorConfig, duration: float, intensity: float) -> EnvelopeADSR:
        """Generate an ADSR envelope for a segment."""
        # Stretch the contour with the phase so long segments keep evolving.
        attack = duration * random.uniform(0.12, 0.26)
        decay = duration * random.uniform(0.22, 0.42)
        sustain = 0.5 + 0.4 * intensity
        release = duration * random.uniform(0.05, 0.12)
        return EnvelopeADSR(attack=attack, decay=decay, sustain=sustain, release=release)

    def _get_phase_name(self, index: int, total: int, style: SessionStyle) -> str:
        """Generate a descriptive name for a phase."""
        progress = index / max(total - 1, 1)

        phase_names = {
            SessionStyle.RELAXATION: [
                "Einstimmung", "Sanfter Beginn", "Wärme", "Tiefe Entspannung",
                "Fließende Wellen", "Sanftes Gleiten", "Innere Ruhe",
                "Schweben", "Geborgenheit", "Ausklang",
            ],
            SessionStyle.INTENSE: [
                "Aufwärmen", "Erste Stufe", "Zündung", "Steigerung",
                "Volle Kraft", "Druck", "Höhepunkt", "Nachbeben",
                "Letzte Welle", "Abkühlung",
            ],
            SessionStyle.TEASING: [
                "Annäherung", "Aufbau", "Steigerung", "Rückzug", "Spannung",
                "Erneuter Aufbau", "Überraschung", "Höhepunkt",
                "Nachlassen", "Finale",
            ],
            SessionStyle.MEDITATION: [
                "Zentrierung", "Stille Kraft", "Tiefe", "Gleichmäßig",
                "Erdung", "Fokus", "Weite", "Präsenz",
                "Harmonie", "Auflösung",
            ],
            SessionStyle.ADVENTURE: [
                "Aufbruch", "Erkundung", "Entdeckung", "Strom",
                "Abenteuer", "Wendepunkt", "Neues Terrain",
                "Wildnis", "Gipfel", "Heimkehr",
            ],
            SessionStyle.RHYTHMIC: [
                "Takt", "Groove", "Beat", "Flow", "Puls",
                "Rhythmus", "Trommel", "Synkope", "Crescendo", "Finale",
            ],
        }

        names = phase_names.get(style, [f"Phase {i}" for i in range(1, 11)])

        # Cycle through names for sessions with many segments
        name_idx = int(progress * (len(names) - 1))
        base_name = names[min(name_idx, len(names) - 1)]

        return f"{base_name} ({index + 1}/{total})"


def insert_pause_segments(session, rng):
    """Use a small part of an occasional phrase's duration for a separate pause."""
    next_pause = rng.randint(6, 10)
    timeline = []
    for index, segment in enumerate(session.segments, 1):
        timeline.append(segment)
        if index == next_pause and index < len(session.segments):
            duration = min(segment.duration * .15, rng.uniform(.45, .95))
            segment.duration -= duration
            timeline.append(PatternSegment(name="Pause", duration=duration, is_pause=True))
            next_pause += rng.randint(6, 10)
    session.segments = timeline


def plan_generated_transitions(session):
    """Add phase-aligned overlaps to an existing sequence of non-overlapping durations."""
    fundamental_phase = {WaveformType.TRIANGLE: -np.pi / 2, WaveformType.SAWTOOTH: np.pi}
    for previous, following in zip(session.segments, session.segments[1:]):
        if previous.is_pause or following.is_pause or previous.transition != TransitionType.CROSSFADE:
            continue
        channels = (
            (previous.channel_a, following.channel_a, previous.modulation_a),
            (previous.channel_b, following.channel_b, previous.modulation_b),
        )
        # A long overlap between separate carriers can beat or cancel.
        # Match their phase at the first shared sample and limit the join
        # when the two carrier frequencies are far apart.
        difference = max(abs((old.end_frequency or old.frequency) - new.frequency)
                         for old, new, _ in channels)
        join = min(.018, .35 / max(1.0, difference))
        overlap = min(join, previous.duration / 2, following.duration / 2)
        previous.transition_duration = overlap
        previous.duration += overlap
        if previous.use_envelope:
            previous.envelope.release += overlap
        join_sample = int(previous.duration * session.sample_rate) - round(overlap * session.sample_rate)
        start = join_sample / session.sample_rate
        for old, new, modulation in channels:
            carrier_time = start
            if modulation.mod_type == ModulationType.FM:
                carrier_time += fm_time_offset(start, modulation.rate, modulation.depth)
            end = old.end_frequency if old.end_frequency is not None else old.frequency
            cycles = old.frequency * carrier_time + .5 * (end - old.frequency) * carrier_time ** 2 / previous.duration
            shape_offset = fundamental_phase.get(new.waveform, 0) - fundamental_phase.get(old.waveform, 0)
            new.phase_offset = float((old.phase_offset + 2 * np.pi * cycles + shape_offset) % (2 * np.pi))


def copy_with_continuous_phrases(source, name):
    """Keep the original phrase timing while updating previously generated joins."""
    session = Session.from_dict(source.to_dict())
    session.id = Session().id
    session.name = name
    session.description += " | Pausen als eigene Segmente"
    session.smooth_handoffs = True
    session.allow_pulse_rests = False
    renderer = SessionRenderer(source, source.sample_rate)
    ends = renderer.starts[1:] + [renderer.sample_count]
    for window, end in zip(renderer.windows, ends):
        segment = session.segments[window.index]
        duration = (end - window.start) / source.sample_rate
        if segment.use_envelope:
            segment.envelope.release = max(0.0, segment.envelope.release - (segment.duration - duration))
        segment.duration = duration
    insert_pause_segments(session, random.Random(source.id))
    plan_generated_transitions(session)
    return session


def quick_generate(
    duration_minutes: float = 5.0,
    style: str = "rhythmic",
    intensity: str = "medium",
    curve: str = "automatic",
) -> Session:
    """
    Quick session generation with simple parameters.

    Args:
        duration_minutes: Session duration in minutes
        style: One of: relaxation, rhythmic, intense, teasing, meditation, adventure, mix
        intensity: One of: low, medium, high
        curve: One of: automatic, linear_up, linear_down, triangle, wave, plateau, random, escalation, tease

    Returns:
        Generated Session object
    """
    intensity_map = {
        "low": (0.1, 0.5),
        "medium": (0.2, 0.7),
        "high": (0.4, 0.95),
    }
    min_int, max_int = intensity_map.get(intensity, (0.2, 0.7))

    config = GeneratorConfig(
        session_name=f"Auto: {style.capitalize()} ({duration_minutes:.0f} Min)",
        total_duration=duration_minutes * 60,
        style=SessionStyle(style),
        intensity_curve=IntensityCurve(curve),
        min_intensity=min_int,
        max_intensity=max_int,
        freq_range=(200.0, 800.0),
    )

    generator = SessionGenerator(config)
    return generator.generate()
