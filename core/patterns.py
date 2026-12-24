"""
Pattern and Segment definitions for E-Stim 2B sessions.

A Pattern defines how a signal behaves over a time segment:
- Waveform type, frequency, amplitude for each channel
- Modulation settings
- Transition behavior (how to blend into the next pattern)
"""

import json
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import List, Optional, Dict, Any

from .waveforms import WaveformType
from .modulation import ModulationType, ModulationParams, EnvelopeADSR, rampModulations


def _readModulation(data):
    return ModulationParams(
        mod_type=ModulationType(data.get("type", "none")),
        rate=data.get("rate", 1.0),
        depth=data.get("depth", 0.5),
    )


def _writeModulation(modulation):
    return {"type": modulation.mod_type.value, "rate": modulation.rate, "depth": modulation.depth}


class TransitionType(Enum):
    """How to transition between patterns."""
    INSTANT = "instant"       # Hard cut
    CROSSFADE = "crossfade"   # Smooth blend
    FADE_OUT_IN = "fade_out_in"  # Fade out then fade in


@dataclass
class ChannelConfig:
    """Configuration for a single E-Stim channel."""
    waveform: WaveformType = WaveformType.SINE
    frequency: float = 80.0       # Hz
    amplitude: float = 0.7        # [0.0, 1.0]
    duty_cycle: float = 0.5       # For pulse waveform
    phase_offset: float = 0.0     # Radians

    # Frequency range for dynamic variation
    freq_min: Optional[float] = None
    freq_max: Optional[float] = None
    end_frequency: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "waveform": self.waveform.value,
            "frequency": self.frequency,
            "amplitude": self.amplitude,
            "duty_cycle": self.duty_cycle,
            "phase_offset": self.phase_offset,
            "freq_min": self.freq_min,
            "freq_max": self.freq_max,
            "end_frequency": self.end_frequency,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ChannelConfig":
        return cls(
            waveform=WaveformType(data.get("waveform", "sine")),
            frequency=data.get("frequency", 80.0),
            amplitude=data.get("amplitude", 0.7),
            duty_cycle=data.get("duty_cycle", 0.5),
            phase_offset=data.get("phase_offset", 0.0),
            freq_min=data.get("freq_min"),
            freq_max=data.get("freq_max"),
            end_frequency=data.get("end_frequency"),
        )


@dataclass
class PatternSegment:
    """
    A segment in a session timeline.

    Represents a time period with specific stimulation parameters
    for both channels.
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = "Segment"
    duration: float = 10.0  # Duration in seconds

    # Channel configurations
    channel_a: ChannelConfig = field(default_factory=ChannelConfig)
    channel_b: ChannelConfig = field(default_factory=ChannelConfig)

    # Modulation
    modulation_a: ModulationParams = field(default_factory=ModulationParams)
    modulation_b: ModulationParams = field(default_factory=ModulationParams)

    # Envelope
    use_envelope: bool = False
    envelope: EnvelopeADSR = field(default_factory=EnvelopeADSR)

    # Transition to next segment
    transition: TransitionType = TransitionType.CROSSFADE
    transition_duration: float = 1.0  # Seconds for transition
    gain_contour: List[float] = field(default_factory=list)
    pulse_pattern: str = ""
    channel_sequence: List[str] = field(default_factory=list)
    channel_floor: float = 0.0
    smooth_handoffs: Optional[bool] = None
    allow_pulse_rests: Optional[bool] = None
    is_pause: bool = False
    pulseRate: Optional[float] = None
    baseModulationA: Optional[ModulationParams] = None
    baseModulationB: Optional[ModulationParams] = None

    def signalModulation(self, channelIndex, modulation, baseModulations=None):
        if baseModulations is None:
            baseModulations = (self.baseModulationA, self.baseModulationB)
        base = baseModulations[channelIndex]
        if base is not None and (modulation.mod_type in rampModulations or modulation.mod_type is ModulationType.NONE):
            return base
        return modulation

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "duration": self.duration,
            "channel_a": self.channel_a.to_dict(),
            "channel_b": self.channel_b.to_dict(),
            "modulation_a": _writeModulation(self.modulation_a),
            "modulation_b": _writeModulation(self.modulation_b),
            **({"base_modulation_a": _writeModulation(self.baseModulationA)} if self.baseModulationA else {}),
            **({"base_modulation_b": _writeModulation(self.baseModulationB)} if self.baseModulationB else {}),
            "use_envelope": self.use_envelope,
            "envelope": {
                "attack": self.envelope.attack,
                "decay": self.envelope.decay,
                "sustain": self.envelope.sustain,
                "release": self.envelope.release,
            },
            "transition": self.transition.value,
            "transition_duration": self.transition_duration,
            "gain_contour": self.gain_contour,
            "pulse_pattern": self.pulse_pattern,
            "pulse_rate": self.pulseRate,
            "channel_sequence": self.channel_sequence,
            "channel_floor": self.channel_floor,
            "smooth_handoffs": self.smooth_handoffs,
            "allow_pulse_rests": self.allow_pulse_rests,
            "is_pause": self.is_pause,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PatternSegment":
        baseA = data.get("base_modulation_a")
        baseB = data.get("base_modulation_b")
        env_data = data.get("envelope", {})

        return cls(
            id=data.get("id", str(uuid.uuid4())[:8]),
            name=data.get("name", "Segment"),
            duration=data.get("duration", 10.0),
            channel_a=ChannelConfig.from_dict(data.get("channel_a", {})),
            channel_b=ChannelConfig.from_dict(data.get("channel_b", {})),
            modulation_a=_readModulation(data.get("modulation_a", {})),
            modulation_b=_readModulation(data.get("modulation_b", {})),
            baseModulationA=_readModulation(baseA) if baseA is not None else None,
            baseModulationB=_readModulation(baseB) if baseB is not None else None,
            use_envelope=data.get("use_envelope", False),
            envelope=EnvelopeADSR(
                attack=env_data.get("attack", 0.1),
                decay=env_data.get("decay", 0.1),
                sustain=env_data.get("sustain", 0.7),
                release=env_data.get("release", 0.2),
            ),
            transition=TransitionType(data.get("transition", "crossfade")),
            transition_duration=data.get("transition_duration", 1.0),
            gain_contour=data.get("gain_contour", []),
            pulse_pattern=data.get("pulse_pattern", ""),
            pulseRate=data.get("pulse_rate"),
            channel_sequence=data.get("channel_sequence", []),
            channel_floor=data.get("channel_floor", 0.0),
            smooth_handoffs=data.get("smooth_handoffs"),
            allow_pulse_rests=data.get("allow_pulse_rests"),
            is_pause=data.get("is_pause", False),
        )


# ─── Preset Patterns ──────────────────────────────────────────────

def create_preset_patterns() -> Dict[str, PatternSegment]:
    """Create a library of preset patterns optimized for E-Stim 2B."""

    presets = {}

    # Gentle Pulse - Low frequency, soft sensation
    presets["gentle_pulse"] = PatternSegment(
        name="Sanfter Puls",
        duration=30.0,
        channel_a=ChannelConfig(
            waveform=WaveformType.SINE, frequency=30.0, amplitude=0.5
        ),
        channel_b=ChannelConfig(
            waveform=WaveformType.SINE, frequency=30.0, amplitude=0.5
        ),
        modulation_a=ModulationParams(
            mod_type=ModulationType.TREMOLO, rate=0.5, depth=0.3
        ),
        modulation_b=ModulationParams(
            mod_type=ModulationType.TREMOLO, rate=0.5, depth=0.3
        ),
    )

    # Rhythmic Waves - Alternating channels
    presets["rhythmic_waves"] = PatternSegment(
        name="Rhythmische Wellen",
        duration=30.0,
        channel_a=ChannelConfig(
            waveform=WaveformType.SINE, frequency=60.0, amplitude=0.7
        ),
        channel_b=ChannelConfig(
            waveform=WaveformType.SINE, frequency=60.0, amplitude=0.7,
            phase_offset=3.14159  # Phase shifted for alternating feel
        ),
        modulation_a=ModulationParams(
            mod_type=ModulationType.WAVE, rate=0.3, depth=0.6
        ),
        modulation_b=ModulationParams(
            mod_type=ModulationType.WAVE, rate=0.3, depth=0.6
        ),
    )

    # Sharp Tingle - Higher frequency square wave
    presets["sharp_tingle"] = PatternSegment(
        name="Scharfes Kribbeln",
        duration=20.0,
        channel_a=ChannelConfig(
            waveform=WaveformType.SQUARE, frequency=150.0, amplitude=0.6
        ),
        channel_b=ChannelConfig(
            waveform=WaveformType.SQUARE, frequency=160.0, amplitude=0.6
        ),
        modulation_a=ModulationParams(
            mod_type=ModulationType.AM, rate=2.0, depth=0.4
        ),
        modulation_b=ModulationParams(
            mod_type=ModulationType.AM, rate=2.0, depth=0.4
        ),
    )

    # Deep Throb - Low frequency with strong modulation
    presets["deep_throb"] = PatternSegment(
        name="Tiefes Pochen",
        duration=30.0,
        channel_a=ChannelConfig(
            waveform=WaveformType.TRIANGLE, frequency=15.0, amplitude=0.8
        ),
        channel_b=ChannelConfig(
            waveform=WaveformType.TRIANGLE, frequency=15.0, amplitude=0.8
        ),
        modulation_a=ModulationParams(
            mod_type=ModulationType.TREMOLO, rate=1.0, depth=0.8
        ),
        modulation_b=ModulationParams(
            mod_type=ModulationType.TREMOLO, rate=1.0, depth=0.8
        ),
    )

    # Climbing Intensity - Ramp up
    presets["climbing"] = PatternSegment(
        name="Aufsteigend",
        duration=60.0,
        channel_a=ChannelConfig(
            waveform=WaveformType.SINE, frequency=80.0, amplitude=0.9
        ),
        channel_b=ChannelConfig(
            waveform=WaveformType.SINE, frequency=80.0, amplitude=0.9
        ),
        modulation_a=ModulationParams(
            mod_type=ModulationType.RAMP_UP, rate=1.0, depth=0.8
        ),
        modulation_b=ModulationParams(
            mod_type=ModulationType.RAMP_UP, rate=1.0, depth=0.8
        ),
    )

    # Burst Fire - Short pulses
    presets["burst_fire"] = PatternSegment(
        name="Stoßfeuer",
        duration=20.0,
        channel_a=ChannelConfig(
            waveform=WaveformType.BURST, frequency=100.0, amplitude=0.7,
            duty_cycle=0.3
        ),
        channel_b=ChannelConfig(
            waveform=WaveformType.BURST, frequency=100.0, amplitude=0.7,
            duty_cycle=0.3
        ),
    )

    # Frequency Sweep
    presets["sweep"] = PatternSegment(
        name="Frequenz-Sweep",
        duration=30.0,
        channel_a=ChannelConfig(
            waveform=WaveformType.CHIRP, frequency=20.0, amplitude=0.7,
            freq_min=20.0, freq_max=200.0
        ),
        channel_b=ChannelConfig(
            waveform=WaveformType.CHIRP, frequency=20.0, amplitude=0.7,
            freq_min=20.0, freq_max=200.0
        ),
    )

    # Asymmetric - Different patterns per channel
    presets["asymmetric"] = PatternSegment(
        name="Asymmetrisch",
        duration=30.0,
        channel_a=ChannelConfig(
            waveform=WaveformType.SINE, frequency=50.0, amplitude=0.6
        ),
        channel_b=ChannelConfig(
            waveform=WaveformType.SQUARE, frequency=80.0, amplitude=0.5
        ),
        modulation_a=ModulationParams(
            mod_type=ModulationType.TREMOLO, rate=0.5, depth=0.5
        ),
        modulation_b=ModulationParams(
            mod_type=ModulationType.AM, rate=1.5, depth=0.4
        ),
    )

    presets["alternating_channels"] = PatternSegment(
        name="A/B-Wechsel",
        duration=24.0,
        channel_sequence=["a", "b"] * 4,
        pulse_pattern="double",
    )
    presets["stereo_and_alternating"] = PatternSegment(
        name="Stereo und A/B-Wechsel",
        duration=30.0,
        channel_sequence=["stereo", "a", "b", "stereo", "b", "a"],
        pulse_pattern="flow",
    )

    presets["pause"] = PatternSegment(name="Pause", duration=3.0, is_pause=True)

    return presets
