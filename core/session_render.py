"""Sample-indexed session rendering shared by playback and WAV export."""

from bisect import bisect_right
from dataclasses import dataclass

from zlib import crc32

import numpy as np

from .modulation import Modulator, ModulationType, rampModulations, fm_time_offset
from .patterns import TransitionType
from .waveforms import WaveformGenerator, WaveformType


# Each entry contains a duration in beats and a gain for each audio channel.
PULSE_PATTERNS = {
    "slow": ((2.5, 1, .9), (1.5, .76, .85), (1, .78, .78)),
    "flow": ((2, 1, .82), (1, .72, 1), (2, .92, .8)),
    "double": ((.75, 1, .6), (.5, .48, .82), (.75, .83, 1), (1, .58, .54)),
    "reply": ((1.5, 1, .45), (.5, .55, .55), (1, .5, 1), (1.5, .63, .49)),
    "syncopated": ((.5, 1, .74), (1.25, .6, .9), (.75, .92, .58), (1, .55, .54)),
    "rests": ((1, 1, .55), (.75, .55, .9), (.75, 0, 0), (1.5, .55, 1)),
}


_PULSE_DEPTH = {"slow": .35, "flow": .55}

# Session descriptions written by the localized generator before it retained the style metadata.
_legacyPlayfulDescriptions = {
    "Automatisch erstellt · Spielerisch",
    "Auto-generated · Playful",
    "Génération automatique · Ludique",
    "Generación automática · Juguetón",
    "Geração automática · Divertido",
    "Создано автоматически · Игривый",
    "自動產生 · 趣味",
}

@dataclass
class SegmentWindow:
    index: int
    start: int
    length: int
    fade_in: int = 0
    fade_out: int = 0

    @property
    def end(self):
        return self.start + self.length


@dataclass(frozen=True)
class FrequencySlew:
    start: float
    phase: float
    frequency: float

    timeConstant = .025

    def phaseShift(self, times):
        elapsed = np.maximum(0, times - self.start)
        return self.phase - 2 * np.pi * self.frequency * self.timeConstant * np.expm1(-elapsed / self.timeConstant)

    def remainingFrequency(self, time):
        return self.frequency * np.exp(-max(0, time - self.start) / self.timeConstant)


class SessionRenderer:
    def __init__(self, session, sample_rate, *, continuous=False):
        if continuous and len(session.segments) != 1:
            raise ValueError("Continuous playback requires exactly one segment")
        self.session = session
        self.sample_rate = sample_rate
        self.continuous = continuous
        self.waveform = WaveformGenerator(sample_rate)
        self.modulator = Modulator(sample_rate)
        # Older generated sessions already record their style in the description.
        generated_style = session.description.split(" | ", 2)[:2] if isinstance(session.description, str) else []
        self.level_ceiling = None
        if (generated_style == ["Auto-generiert", "Stil: teasing"]
                or isinstance(session.description, str) and session.description in _legacyPlayfulDescriptions):
            self.level_ceiling = min(
                (channel.amplitude for segment in session.segments if not segment.is_pause
                 for channel in (segment.channel_a, segment.channel_b) if channel.amplitude > 0),
                default=0.0,
            )
        self.windows = []
        for index, segment in enumerate(session.segments):
            edge_seconds = .16 if self._smooth(segment) else .01
            edge = max(2, round(sample_rate * edge_seconds))
            length = int(segment.duration * sample_rate)
            if length <= 0:
                continue
            window = SegmentWindow(index, 0, length, min(edge, length), min(edge, length))
            if self.windows:
                previous = self.windows[-1]
                outgoing = session.segments[previous.index]
                window.start = previous.end
                samples = round(outgoing.transition_duration * sample_rate)
                # Keep the transition at either end within its half of each segment.
                limit = min(previous.length // 2, length // 2)
                if outgoing.is_pause or segment.is_pause:
                    fade = min(round(sample_rate * .14), limit)
                    if fade >= 2:
                        if not outgoing.is_pause:
                            previous.fade_out = fade
                        if not segment.is_pause:
                            window.fade_in = fade
                elif outgoing.transition == TransitionType.CROSSFADE and min(samples, limit) >= 2:
                    overlap = min(samples, limit)
                    window.start -= overlap
                    previous.fade_out = window.fade_in = overlap
                elif outgoing.transition == TransitionType.FADE_OUT_IN and samples >= 4:
                    previous.fade_out = window.fade_in = min(samples // 2, limit)
            self.windows.append(window)
        if self.windows:
            last = self.windows[-1]
            segment = session.segments[last.index]
            if not segment.is_pause and segment.transition == TransitionType.FADE_OUT_IN:
                fade = min(round(segment.transition_duration * sample_rate) // 2, last.length // 2)
                if fade >= 2:
                    last.fade_out = max(last.fade_out, fade)
                    if len(self.windows) == 1:
                        last.fade_in = max(last.fade_in, fade)
            if continuous:
                last.fade_out = 0
        self.starts = [window.start for window in self.windows]
        self.windowsBySegment = {window.index: window for window in self.windows}
        self.sample_count = self.windows[-1].end if self.windows else 0
        self.routing_starts, self.routing_gains, self.routing_smooth = self._build_channel_routing()

    def _smooth(self, segment):
        return self.session.smooth_handoffs if segment.smooth_handoffs is None else segment.smooth_handoffs

    def _build_channel_routing(self):
        starts, gains, smooth = [], [], []
        masks = {"a": (1.0, 0.0), "b": (0.0, 1.0), "stereo": (1.0, 1.0)}
        if not any(self.session.segments[window.index].channel_sequence for window in self.windows):
            return np.empty(0, dtype=int), np.empty((0, 2)), np.empty(0, dtype=bool)
        for window, end in zip(self.windows, self.starts[1:] + [self.sample_count]):
            segment = self.session.segments[window.index]
            sequence = segment.channel_sequence or ["stereo"]
            floor = min(1.0, max(0.0, segment.channel_floor))
            soft = self._smooth(segment)
            length = end - window.start
            for index, mode in enumerate(sequence):
                start = window.start + length * index // len(sequence)
                stop = window.start + length * (index + 1) // len(sequence)
                mask = tuple(max(gain, floor) for gain in masks.get(mode, masks["stereo"]))
                if stop > start and (not gains or gains[-1] != mask or smooth[-1] != soft):
                    starts.append(start)
                    gains.append(mask)
                    smooth.append(soft)
        return np.asarray(starts), np.asarray(gains), np.asarray(smooth)

    def _apply_channel_routing(self, output, start):
        if not len(self.routing_starts):
            return
        positions = start + np.arange(len(output))
        indices = np.searchsorted(self.routing_starts, positions, side="right") - 1
        left = self.routing_starts[indices]
        next_indices = np.minimum(indices + 1, len(self.routing_starts) - 1)
        previous_indices = np.maximum(indices - 1, 0)
        previous = self.routing_gains[previous_indices]
        following = self.routing_gains[next_indices]
        right = np.where(next_indices == indices, self.sample_count, self.routing_starts[next_indices])
        gain = self.routing_gains[indices]
        smooth_in = self.routing_smooth[indices] | self.routing_smooth[previous_indices]
        smooth_out = self.routing_smooth[indices] | self.routing_smooth[next_indices]
        max_fade = (right - left) // 2
        fade_in_length = np.maximum(1, np.minimum(max_fade, self.sample_rate * np.where(smooth_in, .12, .04)))
        fade_out_length = np.maximum(1, np.minimum(max_fade, self.sample_rate * np.where(smooth_out, .12, .04)))
        fade_in = np.clip((positions - left) / fade_in_length, 0.0, 1.0)[:, None]
        fade_out = np.clip((right - 1 - positions) / fade_out_length, 0.0, 1.0)[:, None]
        fade_in = fade_in * fade_in * (3 - 2 * fade_in)
        fade_out = fade_out * fade_out * (3 - 2 * fade_out)
        incoming = np.where(smooth_in[:, None], (previous - gain) * (.5 * (1.0 - fade_in)),
                            np.where(previous < gain, gain * (fade_in - 1.0), 0.0))
        outgoing = np.where(smooth_out[:, None], (following - gain) * (.5 * (1.0 - fade_out)),
                            np.where(following < gain, gain * (fade_out - 1.0), 0.0))
        output *= gain + incoming + outgoing

    def segment_index(self, sample):
        if not self.windows:
            return 0
        return self.windows[max(0, bisect_right(self.starts, sample) - 1)].index

    def nextSegmentStart(self, sample):
        index = bisect_right(self.starts, sample)
        return self.starts[index] if index < len(self.starts) else self.sample_count

    @staticmethod
    def _fade(indices, length):
        if length == 1:
            return np.zeros(len(indices))
        progress = np.clip(indices / (length - 1), 0.0, 1.0)
        return progress * progress * (3.0 - 2.0 * progress)

    def _join_gain(self, window_index, indices, channel_index, amplitude):
        """Guide the level into a join without extending the carrier overlap."""
        window = self.windows[window_index]
        width = max(2, min(round(self.sample_rate * .18), window.length // 4))
        gain = 1.0
        if window_index and indices[0] < window.fade_in + width:
            previous = self.windows[window_index - 1]
            if previous.end > window.start:
                segment = self.session.segments[previous.index]
                level = (segment.channel_a, segment.channel_b)[channel_index].amplitude
                ratio = min(1.0, level / amplitude)
                gain = ratio + (1.0 - ratio) * self._fade(indices - window.fade_in, width)
        if window_index + 1 < len(self.windows) and indices[-1] >= window.length - window.fade_out - width:
            following = self.windows[window_index + 1]
            if following.start < window.end:
                segment = self.session.segments[following.index]
                level = (segment.channel_a, segment.channel_b)[channel_index].amplitude
                ratio = min(1.0, level / amplitude)
                distance = window.length - 1 - indices - window.fade_out
                gain = gain * (ratio + (1.0 - ratio) * self._fade(distance, width))
        return gain

    def render(self, start, frames, overrides=None, frequencySlews=None):
        output = np.zeros((frames, 2), dtype=np.float32)
        peak_budget = np.zeros(frames) if self.level_ceiling is not None else None
        stop = start + frames
        first = max(0, bisect_right(self.starts, start) - 2)
        for window_index in range(first, len(self.windows)):
            window = self.windows[window_index]
            if window.start >= stop:
                break
            lo = max(start, window.start)
            hi = stop if self.continuous else min(stop, window.end)
            if hi <= lo:
                continue

            local_start, local_stop = lo - window.start, hi - window.start
            indices = np.arange(local_start, local_stop)
            segment = self.session.segments[window.index]
            if segment.is_pause:
                continue
            smooth = self._smooth(segment)
            allow_rests = self.session.allow_pulse_rests if segment.allow_pulse_rests is None else segment.allow_pulse_rests
            channels = (segment.channel_a, segment.channel_b)
            modulations = (segment.modulation_a, segment.modulation_b)
            baseModulations = None
            rampStarts = (0, 0)
            sweeps = ((0, segment.duration, segment.duration),) * 2
            if overrides and window.index in overrides:
                controls = overrides[window.index]
                channels, modulations = controls[:2]
                if len(controls) > 2:
                    baseModulations = controls[2]
                if len(controls) > 3:
                    rampStarts = controls[3]
                if len(controls) > 4:
                    sweeps = controls[4]
            gain = np.ones(hi - lo)
            if window.fade_in:
                gain *= self._fade(indices, window.fade_in)
            if window.fade_out:
                gain *= self._fade(window.length - 1 - indices, window.fade_out)
            if len(segment.gain_contour) >= 2:
                contour = np.clip(segment.gain_contour, 0.0, 1.0)
                position = indices * ((len(contour) - 1) / max(1, window.length - 1))
                left = np.minimum(position.astype(int), len(contour) - 2)
                weight = position - left
                weight = weight * weight * (3.0 - 2.0 * weight)
                gain *= contour[left] * (1.0 - weight) + contour[left + 1] * weight
            if segment.use_envelope:
                envelope = segment.envelope.generate_slice(
                    segment.duration, self.sample_rate, local_start, local_stop
                )
                if smooth:
                    envelope = .55 + .45 * envelope
                gain *= envelope
            if peak_budget is not None:
                # Bound overlapping carriers together and keep the stereo mix.
                peak_budget[lo - start:hi - start] += gain * max(channel.amplitude for channel in channels)

            times = indices / self.sample_rate
            pattern = PULSE_PATTERNS.get(segment.pulse_pattern)
            if pattern:
                beat_lengths, *levels = np.asarray(pattern).T
                ends = np.cumsum(beat_lengths)
                rate = segment.pulseRate
                if rate is None:
                    rate = modulations[0].rate
                    if modulations[0].mod_type in rampModulations:
                        rate = segment.modulation_a.rate
                beat = (times * max(rate, .01)) % ends[-1]
                step = np.searchsorted(ends, beat, side="right")
                start_beat = np.concatenate(([0.0], ends[:-1]))
                progress = (beat - start_beat[step]) / beat_lengths[step]
                # Ease in and out at a step's edges. Rests contain no pulse.
                edge_fraction = .30 if smooth else .16
                edge = np.minimum(np.minimum(progress, 1.0 - progress) / edge_fraction, 1.0)
                pulse_gain = edge * edge * (3 - 2 * edge)
            for channel_index, (channel, selected) in enumerate(zip(channels, modulations)):
                mod = segment.signalModulation(channel_index, selected, baseModulations)
                original_mod = (segment.modulation_a, segment.modulation_b)[channel_index]
                original_mod = segment.signalModulation(channel_index, original_mod)
                live_mod = (mod.mod_type, mod.depth) != (original_mod.mod_type, original_mod.depth)
                live_mod |= mod.rate != original_mod.rate and (channel_index == 1 or segment.pulseRate is not None)
                apply_mod = (not pattern or live_mod or segment.pulseRate is not None)
                apply_mod &= mod.mod_type not in rampModulations and mod.mod_type is not ModulationType.FM
                pwm = apply_mod and mod.mod_type == ModulationType.PWM
                amplitude = 1.0 if pwm else channel.amplitude
                carrier_times = times
                if mod.mod_type == ModulationType.FM:
                    carrier_times = times + fm_time_offset(times, mod.rate, mod.depth)
                if channel.waveform == WaveformType.NOISE:
                    # Index-based noise keeps a saved segment repeatable across block sizes.
                    seed = crc32(segment.id.encode(), channel_index)
                    noise = np.rint(carrier_times * self.sample_rate).astype(np.uint32) ^ seed
                    noise = ((noise >> 16) ^ noise) * np.uint32(0x45D9F3B)
                    noise = ((noise >> 16) ^ noise) * np.uint32(0x45D9F3B)
                    noise = (noise >> 16) ^ noise
                    signal = (noise / 2147483648.0 - 1.0) * amplitude
                else:
                    phase = channel.phase_offset
                    slew = frequencySlews.get((window.index, channel_index)) if frequencySlews else None
                    if slew is not None:
                        phase += slew.phaseShift(times)
                    sweepStart, sweepDuration, _ = sweeps[channel_index]
                    signal = self.waveform.render_at(
                        channel.waveform, carrier_times - sweepStart / self.sample_rate, channel.frequency, amplitude,
                        channel.duty_cycle, sweepDuration, phase, channel.end_frequency,
                    )
                if pattern:
                    level = levels[channel_index][step]
                    baseline = np.where(level > 0, .35, 0.0)
                    # All step boundaries have the same baseline. Transitions into
                    # rests also ease to zero over the adjacent edge.
                    previous = levels[channel_index][(step - 1) % len(pattern)]
                    following = levels[channel_index][(step + 1) % len(pattern)]
                    boundary = np.where(progress < .5, previous, following)
                    floor = np.where(boundary > 0, baseline, 0.0)
                    pattern_gain = floor + (level - floor) * pulse_gain
                    if not allow_rests:
                        pattern_gain = .35 + .65 * pattern_gain
                    depth = _PULSE_DEPTH.get(segment.pulse_pattern, 1.0)
                if apply_mod:
                    signal = self.modulator.apply_at(signal, times, mod)
                if selected.mod_type in rampModulations:
                    rampTimes = (indices - rampStarts[channel_index]) / self.sample_rate
                    signal = self.modulator.apply_at(signal, rampTimes, selected)
                if pwm:
                    signal *= channel.amplitude
                if pattern:
                    signal *= 1.0 - depth * (1.0 - pattern_gain)
                if smooth and channel.amplitude > 0:
                    signal *= self._join_gain(window_index, indices, channel_index, channel.amplitude)
                output[lo - start:hi - start, channel_index] += signal * gain
        self._apply_channel_routing(output, start)
        if peak_budget is not None:
            np.maximum(peak_budget, np.max(np.abs(output), axis=1), out=peak_budget)
            np.maximum(peak_budget, self.level_ceiling, out=peak_budget)
            if self.level_ceiling:
                output *= (self.level_ceiling / peak_budget)[:, None]
            else:
                output.fill(0)
        return output
