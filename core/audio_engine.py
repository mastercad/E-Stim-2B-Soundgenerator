"""
Real-time audio engine for E-Stim 2B.

Handles real-time audio generation and playback with support for:
- Thread-safe parameter updates during playback
- Session playback with segment transitions
- Live modification of all parameters
- WAV file export
"""

import threading
import wave
from time import perf_counter
import numpy as np
from enum import Enum
from importlib.util import find_spec
from typing import Optional, Callable, Dict, Any
from dataclasses import dataclass, field

from .android_audio import BUFFERED_AUDIO_TRACK, create_audio_stream, is_android

# PortAudio enumerates devices on import. Leave that to stream creation.
HAS_AUDIO = find_spec("sounddevice") is not None or is_android()

from .waveforms import WaveformType, StereoWaveformGenerator, sweepCycles, sweepFrequency
from .modulation import Modulator, ModulationParams, ModulationType, rampModulations, fm_time_offset
from .patterns import PatternSegment, ChannelConfig
from .session import Session
from .session_render import FrequencySlew, SessionRenderer


class EngineState(Enum):
    """Audio engine states."""
    STOPPED = "stopped"
    PLAYING = "playing"
    PAUSED = "paused"


@dataclass
class PlaybackSettings:
    buffer_size: int = 2048
    max_amplitude: float = .9
    soft_start: bool = True


@dataclass
class LiveParams:
    """
    Thread-safe live parameters that can be modified during playback.
    All changes take effect in the next audio buffer cycle.
    """
    # Channel A
    waveform_a: WaveformType = WaveformType.SINE
    frequency_a: float = 80.0
    endFrequencyA: Optional[float] = None
    amplitude_a: float = 0.7
    duty_cycle_a: float = 0.5

    # Channel B
    waveform_b: WaveformType = WaveformType.SINE
    frequency_b: float = 80.0
    endFrequencyB: Optional[float] = None
    amplitude_b: float = 0.7
    duty_cycle_b: float = 0.5

    # Modulation A
    mod_type_a: ModulationType = ModulationType.NONE
    mod_rate_a: float = 1.0
    mod_depth_a: float = 0.5

    # Modulation B
    mod_type_b: ModulationType = ModulationType.NONE
    mod_rate_b: float = 1.0
    mod_depth_b: float = 0.5
    baseModulationA: Optional[ModulationParams] = None
    baseModulationB: Optional[ModulationParams] = None
    sweepDuration: Optional[float] = None

    # Master controls
    master_volume: float = 0.8
    balance: float = 0.0  # -1.0 = full left/A, 0.0 = center, 1.0 = full right/B

    # Lock for thread safety
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def update(self, **kwargs):
        """Thread-safe parameter update."""
        with self._lock:
            for key, value in kwargs.items():
                if hasattr(self, key) and not key.startswith('_'):
                    setattr(self, key, value)

    def get_snapshot(self) -> Dict[str, Any]:
        """Get a snapshot of all parameters.

        Individual attribute reads are atomic in CPython (GIL) so we
        can avoid locking here – this is the hot path called from the
        audio-callback thread and must never block.
        """
        return {
            'waveform_a': self.waveform_a,
            'frequency_a': self.frequency_a,
            'endFrequencyA': self.endFrequencyA,
            'amplitude_a': self.amplitude_a,
            'duty_cycle_a': self.duty_cycle_a,
            'waveform_b': self.waveform_b,
            'frequency_b': self.frequency_b,
            'endFrequencyB': self.endFrequencyB,
            'amplitude_b': self.amplitude_b,
            'duty_cycle_b': self.duty_cycle_b,
            'mod_type_a': self.mod_type_a,
            'mod_rate_a': self.mod_rate_a,
            'mod_depth_a': self.mod_depth_a,
            'mod_type_b': self.mod_type_b,
            'mod_rate_b': self.mod_rate_b,
            'mod_depth_b': self.mod_depth_b,
            'baseModulationA': self.baseModulationA,
            'baseModulationB': self.baseModulationB,
            'sweepDuration': self.sweepDuration,
            'master_volume': self.master_volume,
            'balance': self.balance,
        }

    def load_from_segment(self, segment: PatternSegment):
        """Load parameters from a pattern segment."""
        self.update(
            waveform_a=segment.channel_a.waveform,
            frequency_a=segment.channel_a.frequency,
            endFrequencyA=segment.channel_a.end_frequency,
            amplitude_a=segment.channel_a.amplitude,
            duty_cycle_a=segment.channel_a.duty_cycle,
            waveform_b=segment.channel_b.waveform,
            frequency_b=segment.channel_b.frequency,
            endFrequencyB=segment.channel_b.end_frequency,
            amplitude_b=segment.channel_b.amplitude,
            duty_cycle_b=segment.channel_b.duty_cycle,
            mod_type_a=segment.modulation_a.mod_type,
            mod_rate_a=segment.modulation_a.rate,
            mod_depth_a=segment.modulation_a.depth,
            mod_type_b=segment.modulation_b.mod_type,
            mod_rate_b=segment.modulation_b.rate,
            mod_depth_b=segment.modulation_b.depth,
            baseModulationA=segment.baseModulationA,
            baseModulationB=segment.baseModulationB,
            sweepDuration=segment.duration,
        )


class AudioEngine:
    """
    Real-time audio engine for E-Stim 2B signal generation and playback.

    Supports:
    - Free-play mode: Generate audio based on live parameters
    - Session mode: Play back a complete session with segments and transitions
    - Live parameter modification during playback
    - Callback hooks for UI updates

    Uses a short crossfade to eliminate clicks when parameters change.
    """

    # Audio buffer settings
    BUFFER_SIZE = 2048   # Samples per buffer (~46 ms at 44100 – more stable)
    SAMPLE_RATE = 44100
    CROSSFADE_SAMPLES = 64  # ~1.5 ms crossfade to eliminate clicks
    MODULATION_SMOOTHING_SECONDS = .035
    TRANSPORT_FADE_SECONDS = .04
    START_SILENCE_SECONDS = .06

    def __init__(self, sample_rate: int = 44100, buffer_size: int = 2048, stream_factory=None,
                 playback_settings=None):
        self.sample_rate = sample_rate
        self._output_rate = sample_rate
        self._stream_factory = stream_factory
        self._playbackSettings = playback_settings
        self.BUFFER_SIZE = buffer_size

        # Audio generators
        self.generator = StereoWaveformGenerator(sample_rate)
        self.modulator = Modulator(sample_rate)

        # State
        self.state = EngineState.STOPPED
        self.live_params = LiveParams()

        # Crossfade: only applied when parameters change between buffers
        self._prev_tail: Optional[np.ndarray] = None
        self._prev_params: Optional[Dict[str, Any]] = None  # detect changes

        # Pre-compute crossfade curves (avoids allocation in callback)
        cf = self.CROSSFADE_SAMPLES
        self._fade_out = np.linspace(1.0, 0.0, cf, dtype=np.float32).reshape(-1, 1)

        self._free_modulation = [None, None]
        self._start_fade_samples = 0
        self._start_silence_samples = 0
        self._stop_fade_samples = None
        self._pauseFade = False
        self._pauseSample = None
        self._outputFadeOut = None
        self._output_silent = threading.Event()
        self._configure_output_rate(sample_rate)
        self._wav = None
        self.output_preview = None

        # Session playback
        self._session: Optional[Session] = None
        self._session_position = 0.0  # Current playback position in seconds
        self._current_segment_idx = 0
        self._session_renderer: Optional[SessionRenderer] = None
        self._session_sample = 0
        self._session_overrides = {}
        self._sessionFrequencySlews = {}
        self._seek_fade_remaining = 0
        self._session_finished = False  # set True when non-loop session ends

        # Stream
        self._stream = None
        self.audio_fault = None

        # Callbacks
        self._on_position_update: Optional[Callable[[float, int], None]] = None
        self._on_state_change: Optional[Callable[[EngineState], None]] = None
        self._on_segment_change: Optional[Callable[[int, PatternSegment], None]] = None

        # Throttle position-update callback (called from audio thread)
        self._position_cb_counter = 0
        self._POSITION_CB_EVERY = 5  # only notify every N buffers (~230 ms at 2048/44100)

        # Threading
        self._lock = threading.Lock()
        self._callback_lock = threading.Lock()
        self._cleanup_lock = threading.Lock()
        self._cleanup_pending = False

    def set_callbacks(
        self,
        on_position_update: Callable[[float, int], None] = None,
        on_state_change: Callable[[EngineState], None] = None,
        on_segment_change: Callable[[int, PatternSegment], None] = None,
    ):
        """Set callback functions for UI updates."""
        self._on_position_update = on_position_update
        self._on_state_change = on_state_change
        self._on_segment_change = on_segment_change

    def _set_state(self, state: EngineState):
        """Update state and notify callback."""
        self.state = state
        if self._on_state_change:
            self._on_state_change(state)

    # ─── Free Play Mode ─────────────────────────────────────────────

    def play_free(self):
        """Start free-play mode with live parameters."""
        if not HAS_AUDIO:
            raise RuntimeError("Kein Audio-Backend verfügbar. Installiere sounddevice: pip install sounddevice")

        if self.state == EngineState.PLAYING:
            return

        self._require_clean_transport()
        self._session = None
        self._session_renderer = None
        self._prev_params = None
        self._prev_tail = None
        self._session_finished = False
        self._free_modulation = [None, None]
        self.generator.reset_phase()

        self._start_stream()
        self._set_state(EngineState.PLAYING)

    # ─── Session Playback ────────────────────────────────────────────

    def play_session(self, session: Session, *, continuous=False):
        """Start a session or sustain a single segment for live preview."""
        if not HAS_AUDIO:
            raise RuntimeError("Kein Audio-Backend verfügbar. Installiere sounddevice: pip install sounddevice")

        self.stop()
        self._require_clean_transport()

        renderer = SessionRenderer(session, self.sample_rate, continuous=continuous)
        if not renderer.sample_count:
            raise ValueError("Session hat keine Segmente mit Audiodaten")
        self._session = session
        self._session_renderer = renderer
        self._session_sample = 0
        self._session_position = 0.0
        self._session_overrides.clear()
        self._sessionFrequencySlews.clear()
        self._seek_fade_remaining = 0
        self._session_finished = False
        self.live_params.update(master_volume=session.output_gain)
        self._load_session_segment(renderer.segment_index(0))
        self._previous_session_mix = self.live_params.get_snapshot()

        self._start_stream()
        self._set_state(EngineState.PLAYING)

    def play_wav(self, filepath):
        """Play a PCM WAV at its recorded sample rate."""
        if not HAS_AUDIO:
            raise RuntimeError("Kein Audio-Backend verfügbar")
        self.stop()
        self._require_clean_transport()
        source = wave.open(str(filepath), "rb")
        try:
            if source.getsampwidth() != 2 or source.getnchannels() not in (1, 2):
                raise ValueError("Für die Wiedergabe wird eine 16-Bit-PCM-WAV mit einem oder zwei Kanälen benötigt")
            if not source.getnframes() or not source.getframerate():
                raise ValueError("Die WAV-Datei enthält keine Audiodaten")
            self._wav = source
            self.output_preview = None
            self._session = None
            self._session_finished = False
            self._previous_session_mix = self.live_params.get_snapshot()
            self._start_stream()
        except Exception:
            if self._wav is source:
                self.stop()
            else:
                source.close()
            raise
        self._set_state(EngineState.PLAYING)

    def seek(self, position: float):
        """Seek on the rendered session timeline."""
        if self._cleanup_pending:
            return
        with self._lock:
            renderer = self._session_renderer
            if renderer is None:
                return
            sample = max(0, round(position * self.sample_rate))
            self._session_sample = sample if renderer.continuous else min(renderer.sample_count, sample)
            self._sessionFrequencySlews.clear()
            self._session_position = self._session_sample / self.sample_rate
            self._session_finished = False
            self._seek_fade_remaining = max(2, round(self.sample_rate * 0.01))
            index = renderer.segment_index(self._session_sample)
            if index != self._current_segment_idx:
                self._load_session_segment(index)

    # ─── Common Controls ────────────────────────────────────────────

    def _configure_output_rate(self, rate):
        self._output_rate = rate
        self._transport_fade_length = max(2, round(rate * self.TRANSPORT_FADE_SECONDS))
        ramp = np.linspace(0, 1, self._transport_fade_length, dtype=np.float32)
        self._transport_fade = ramp * ramp * (3 - 2 * ramp)

    def _arm_output_start(self):
        self._start_silence_samples = round(self._output_rate * self.START_SILENCE_SECONDS)
        if self._playbackSettings and not self._playbackSettings.soft_start:
            length = max(2, round(self._output_rate * .005))
            indices = np.linspace(0, self._transport_fade_length - 1, length, dtype=int)
            self._startFade = self._transport_fade[indices]
        else:
            self._startFade = self._transport_fade
        self._start_fade_samples = len(self._startFade)
        self._stop_fade_samples = None
        self._pauseFade = False
        self._pauseSample = None
        self._outputFadeOut = None
        self._output_silent.clear()

    def _drain_output(self, stream, *, pause=False):
        """Wait for the fade to be rendered, then drain the backend queue."""
        if self.audio_fault:
            return False
        self._output_silent.clear()
        self._pauseFade = pause
        self._stop_fade_samples = self._transport_fade_length
        timeout = .25 + 2 * self.BUFFER_SIZE / self._output_rate
        if not self._output_silent.wait(timeout):
            self._set_audio_fault("Ausblendung der Audioausgabe nicht bestätigt")
            return False
        if self.audio_fault:
            return False
        try:
            stream.stop()
        except Exception as error:
            self._set_audio_fault(f"Audioausgabe konnte nicht beendet werden ({type(error).__name__})")
            return False
        return not self.audio_fault

    def pause(self):
        """Pause playback after fading the output to silence."""
        if self.state == EngineState.PLAYING:
            if self._stream and not self._drain_output(self._stream, pause=True):
                self.stop()
                return
            if self._pauseSample is not None:
                # The fade used a short continuation of the signal. Resume at
                # its starting position so the fade does not consume any media.
                if self._wav is not None:
                    self._wav.setpos(self._pauseSample)
                else:
                    self._session_sample = self._pauseSample
                self._session_position = self._pauseSample / self._output_rate
                self._session_finished = False
            self._set_state(EngineState.PAUSED)

    def resume(self):
        """Resume playback from silence."""
        if self.state == EngineState.PAUSED:
            self._arm_output_start()
            if self._stream:
                self._stream.start()
            self._set_state(EngineState.PLAYING)

    def finish_playback(self):
        """Drain the final block before resetting a completed session or WAV."""
        stream = self._stream
        if stream is not None and not self.audio_fault:
            try:
                stream.stop()
            except Exception as error:
                self._set_audio_fault(f"Audioausgabe konnte nicht beendet werden ({type(error).__name__})")
            else:
                self._stop_fade_samples = 0
        self.stop()
        return not self.audio_fault

    def stop(self, *, fade=False):
        """Fade out an active stream and close it."""
        if self._stream:
            stream, self._stream = self._stream, None
            if (self.state == EngineState.PLAYING and self._stop_fade_samples is None
                    and (fade or not getattr(stream, "abort_on_stop", False))):
                self._drain_output(stream)
            try:
                stream.close()
            except Exception:
                pass

        with self._cleanup_lock:
            if self._callback_lock.acquire(blocking=False):
                try:
                    self._reset_transport()
                finally:
                    self._callback_lock.release()
            else:
                self._cleanup_pending = True
        self._set_state(EngineState.STOPPED)

    def _require_clean_transport(self):
        with self._cleanup_lock:
            if self._cleanup_pending:
                raise RuntimeError("Der vorherige Audioblock ist noch aktiv")

    def _reset_transport(self):
        if self._wav is not None:
            self._wav.close()
            self._wav = None
        self._session_position = 0.0
        self._current_segment_idx = 0
        self._session_renderer = None
        self._prev_tail = None
        self._stop_fade_samples = None

    def toggle_play_pause(self):
        """Toggle between play and pause."""
        if self.state == EngineState.PLAYING:
            self.pause()
        elif self.state == EngineState.PAUSED:
            self.resume()

    # ─── Live Parameter Modification ────────────────────────────────

    def set_frequency(self, channel: str, frequency: float):
        """Set frequency for a channel ('a' or 'b')."""
        if channel.lower() == 'a':
            self.live_params.update(frequency_a=frequency)
        else:
            self.live_params.update(frequency_b=frequency)

    def set_amplitude(self, channel: str, amplitude: float):
        """Set amplitude for a channel."""
        amplitude = max(0.0, min(1.0, amplitude))
        if channel.lower() == 'a':
            self.live_params.update(amplitude_a=amplitude)
        else:
            self.live_params.update(amplitude_b=amplitude)

    def set_waveform(self, channel: str, waveform: WaveformType):
        """Set waveform type for a channel."""
        if channel.lower() == 'a':
            self.live_params.update(waveform_a=waveform)
        else:
            self.live_params.update(waveform_b=waveform)

    def set_modulation(self, channel: str, mod_type: ModulationType, rate: float = None, depth: float = None):
        """Set modulation for a channel."""
        if channel.lower() == 'a':
            updates = {'mod_type_a': mod_type}
            if rate is not None:
                updates['mod_rate_a'] = rate
            if depth is not None:
                updates['mod_depth_a'] = depth
            self.live_params.update(**updates)
        else:
            updates = {'mod_type_b': mod_type}
            if rate is not None:
                updates['mod_rate_b'] = rate
            if depth is not None:
                updates['mod_depth_b'] = depth
            self.live_params.update(**updates)

    def set_master_volume(self, volume: float):
        """Set master volume [0.0, 1.0]."""
        self.live_params.update(master_volume=max(0.0, min(1.0, volume)))

    def set_balance(self, balance: float):
        """Set channel balance [-1.0 = A only, 0.0 = center, 1.0 = B only]."""
        self.live_params.update(balance=max(-1.0, min(1.0, balance)))

    # ─── Audio Stream ────────────────────────────────────────────────

    def _start_stream(self):
        """Initialize and start the audio output stream."""
        if self._stream:
            try:
                self._stream.close()
            except Exception:
                pass

        self.audio_fault = None
        if self._playbackSettings:
            self.BUFFER_SIZE = self._playbackSettings.buffer_size
        self._configure_output_rate(self._wav.getframerate() if self._wav else self.sample_rate)
        self._arm_output_start()
        self.output_preview = None
        # Use platform-abstracted audio stream (sounddevice on Desktop, AudioTrack on Android)
        factory = self._stream_factory or create_audio_stream
        self._stream = factory(
            samplerate=self._output_rate,
            channels=2,
            blocksize=self.BUFFER_SIZE,
            dtype='float32',
            callback=self._audio_callback, on_error=self._set_audio_fault,
        )
        try:
            self._stream.start()
        except Exception:
            stream, self._stream = self._stream, None
            stream.close()
            raise

    def _params_changed(self, params, channel):
        """Check whether this channel needs a crossfade."""
        prev = self._prev_params
        if prev is None:
            return False  # first buffer – nothing to crossfade against
        # Only waveform type and amplitude jumps create audible clicks;
        # frequency changes are handled smoothly by the phase accumulator.
        return (prev[f'waveform_{channel}'] != params[f'waveform_{channel}']
                or abs(prev[f'amplitude_{channel}'] - params[f'amplitude_{channel}']) > 0.05
                or abs(prev['master_volume'] - params['master_volume']) > 0.05
                or prev[f'mod_type_{channel}'] != params[f'mod_type_{channel}'])

    def _live_modulation_block(self, column, elapsed, easing, rate, depth):
        """Continue oscillator phase and ease toward the latest control targets."""
        phase, previous_rate, previous_depth = self._free_modulation[column] or (0.0, rate, depth)
        tau = self.MODULATION_SMOOTHING_SECONDS
        # Integrate the smoothed rate to get phase. The first sample uses
        # the previous phase and depth exactly, even if both targets changed.
        cycles = phase + rate * elapsed + (previous_rate - rate) * tau * easing
        depths = previous_depth + (depth - previous_depth) * easing
        next_rate = previous_rate + (rate - previous_rate) * easing[-1]
        self._free_modulation[column] = (cycles[-1], next_rate, depths[-1])
        return cycles[:-1], depths[:-1]

    def _set_audio_fault(self, message):
        if self.audio_fault is None:
            self.audio_fault = message
        self._output_silent.set()

    def _audio_callback(self, outdata, frames, time_info, status):
        self._callback_lock.acquire()
        try:
            if self._cleanup_pending:
                outdata.fill(0)
            else:
                self._render_callback(outdata, frames, time_info, status)
        finally:
            with self._cleanup_lock:
                try:
                    if self._cleanup_pending:
                        outdata.fill(0)
                        self._reset_transport()
                        self._cleanup_pending = False
                finally:
                    self._callback_lock.release()

    def _render_callback(self, outdata, frames, time_info, status):
        """Latch a fault before submitting any further signal to the backend."""
        if getattr(status, "output_underflow", False) or getattr(status, "output_overflow", False):
            self._set_audio_fault(f"Audioausgabe unterbrochen ({status})")
        if self.audio_fault:
            outdata.fill(0)
            self.output_preview = None
            return
        started = perf_counter()
        faded_out = False
        try:
            faded_out = self._render_output(outdata, frames)
            if not np.isfinite(outdata).all():
                self._set_audio_fault("Ungültige Werte im Audiosignal")
            # AudioTrack checks its actual underrun count before submitting the block.
            elif (time_info is not BUFFERED_AUDIO_TRACK and frames
                  and perf_counter() - started > frames / self._output_rate):
                self._set_audio_fault("Zeitlimit der Audioberechnung überschritten")
        except Exception as error:
            self._set_audio_fault(f"Fehler in der Audioberechnung ({type(error).__name__})")
        if self.audio_fault:
            outdata.fill(0)
        elif self._playbackSettings:
            limit = self._playbackSettings.max_amplitude
            np.clip(outdata, -limit, limit, out=outdata)
        if frames:
            self.output_preview = outdata.copy()
        if faded_out:
            self._output_silent.set()

    def _render_output(self, outdata, frames):
        stopping = self._stop_fade_samples
        if stopping is not None and self._outputFadeOut is None:
            length = stopping
            if self._pauseFade and self._session_renderer is not None:
                self._pauseSample = self._session_sample
                if not self._session_renderer.continuous:
                    end = self._session_renderer.nextSegmentStart(self._session_sample)
                    length = min(length, end - self._session_sample)
            elif self._pauseFade and self._wav is not None:
                self._pauseSample = self._wav.tell()
                length = min(length, self._wav.getnframes() - self._pauseSample)
            self._outputFadeOut = self._transport_fade
            if length < stopping:
                indices = np.linspace(0, stopping - 1, length, dtype=int)
                self._outputFadeOut = self._transport_fade[indices]
                stopping = length
        if stopping == 0 or (stopping is not None and self._start_silence_samples):
            self._stop_fade_samples = 0
            outdata.fill(0)
            return True

        silent = min(frames, self._start_silence_samples)
        outdata[:silent] = 0
        self._start_silence_samples -= silent
        if silent == frames:
            return False
        signal = outdata[silent:]
        count = len(signal) if stopping is None else min(len(signal), stopping)
        self._render_audio(signal[:count], count)

        if stopping is not None:
            # Read the fade backwards from the current shutdown position.
            gain = self._outputFadeOut[stopping - count:stopping][::-1]
            if self._start_fade_samples:
                gain = gain * self._startFade[len(self._startFade) - self._start_fade_samples]
            signal[:count] *= gain[:, None]
            signal[count:] = 0
            self._stop_fade_samples = stopping - count
            return self._stop_fade_samples == 0
        if self._start_fade_samples:
            count = min(len(signal), self._start_fade_samples)
            start = len(self._startFade) - self._start_fade_samples
            signal[:count] *= self._startFade[start:start + count, None]
            self._start_fade_samples -= count
        return False

    def _render_audio(self, outdata, frames):
        if self._wav is not None:
            self._render_wav(outdata, frames)
            return
        if self._session_renderer is not None:
            with self._lock:
                self._render_session_callback(outdata, frames)
            return

        # Get current parameters (lock-free – see LiveParams.get_snapshot)
        params = self.live_params.get_snapshot()

        # Detect whether we need a crossfade this buffer
        needs_xfade = [self._params_changed(params, channel) for channel in ('a', 'b')]
        previous_params = self._prev_params
        self._prev_params = params

        elapsed = np.arange(frames + 1) / self.sample_rate
        easing = -np.expm1(-elapsed / self.MODULATION_SMOOTHING_SECONDS)
        stereo = np.empty((frames, 2), dtype=np.float32)
        for column, key, generator in (
            (0, 'a', self.generator.channel_a),
            (1, 'b', self.generator.channel_b),
        ):
            mode = params[f'mod_type_{key}']
            rate = params[f'mod_rate_{key}']
            depth = params[f'mod_depth_{key}']
            if mode in rampModulations and previous_params and mode != previous_params[f'mod_type_{key}']:
                self._free_modulation[column] = None
            cycles, depths = self._live_modulation_block(column, elapsed, easing, rate, depth)
            offset = fm_time_offset(cycles, 1.0, depths) if mode == ModulationType.FM else None
            amplitude = params[f'amplitude_{key}']
            signal = generator.generate(
                params[f'waveform_{key}'], params[f'frequency_{key}'], num_samples=frames,
                amplitude=1.0 if mode == ModulationType.PWM else amplitude,
                duty_cycle=params[f'duty_cycle_{key}'],
                continuous=True, time_offset=offset,
            )
            if mode not in (ModulationType.NONE, ModulationType.FM):
                signal = self.modulator.apply_at(signal, cycles, ModulationParams(mode, 1.0, depths))
            if mode == ModulationType.PWM:
                signal *= amplitude
            stereo[:, column] = signal

        # Apply balance (in-place)
        balance = params['balance']
        if balance != 0.0:
            if balance < 0:
                stereo[:, 1] *= (1.0 + balance)
            else:
                stereo[:, 0] *= (1.0 - balance)

        # Apply master volume (in-place)
        stereo *= params['master_volume']

        # Smooth discontinuities caused by a live parameter change.
        # Continue from the last output sample without replaying old samples.
        cf = min(self.CROSSFADE_SAMPLES, frames)
        if any(needs_xfade) and self._prev_tail is not None and cf > 0:
            weight = self._fade_out[:cf] * needs_xfade
            stereo[:cf] += (self._prev_tail - stereo[:cf]) * weight

        np.clip(stereo, -1.0, 1.0, out=stereo)
        self._prev_tail = stereo[-1].copy() if frames else None
        outdata[:frames] = stereo

    def _render_wav(self, outdata, frames):
        source = self._wav
        remaining = source.getnframes() - source.tell()
        count = min(frames, remaining)
        outdata.fill(0)
        if count == 0:
            self._session_finished = True
            return
        channels = source.getnchannels()
        samples = np.frombuffer(source.readframes(count), dtype="<i2")
        if samples.size != count * channels:
            raise ValueError("WAV-Datei unvollständig")
        audio = outdata[:count]
        audio[:] = samples.reshape(count, channels)
        audio *= 1 / 32768
        params = self.live_params.get_snapshot()
        previous_gain = self._session_gain(self._previous_session_mix)
        gain = self._session_gain(params)
        self._previous_session_mix = params
        fade_count = min(count, self.CROSSFADE_SAMPLES)
        audio[:fade_count] *= gain + (previous_gain - gain) * self._fade_out[:fade_count]
        audio[fade_count:] *= gain

        # A WAV from another source can end at a nonzero sample.
        ending = min(count, max(0, count + self._transport_fade_length - remaining))
        if ending:
            first = remaining - count
            audio[-ending:] *= self._transport_fade[first:first + ending][::-1, None]
        self._session_position = source.tell() / source.getframerate()

    def _load_session_segment(self, index):
        self._current_segment_idx = index
        segment = self._session.segments[index]
        if not segment.is_pause:
            self.live_params.load_from_segment(segment)
        self._session_overrides.pop(index, None)
        for column in (0, 1):
            self._sessionFrequencySlews.pop((index, column), None)
        if self._on_segment_change:
            self._on_segment_change(index, segment)

    def _capture_session_controls(self, params):
        index = self._current_segment_idx
        segment = self._session.segments[index]
        if segment.is_pause:
            return None
        channels = tuple(
            ChannelConfig(params[f'waveform_{key}'], params[f'frequency_{key}'],
                          params[f'amplitude_{key}'], params[f'duty_cycle_{key}'],
                          channel.phase_offset, channel.freq_min, channel.freq_max,
                          params[f'endFrequency{key.upper()}'])
            for key, channel in zip(('a', 'b'), (segment.channel_a, segment.channel_b))
        )
        modulations = tuple(
            ModulationParams(params[f'mod_type_{key}'], params[f'mod_rate_{key}'],
                             params[f'mod_depth_{key}'], modulation.envelope)
            for key, modulation in zip(('a', 'b'), (segment.modulation_a, segment.modulation_b))
        )
        previous = self._session_overrides.get(
            index, ((segment.channel_a, segment.channel_b), (segment.modulation_a, segment.modulation_b),
                    (segment.baseModulationA, segment.baseModulationB), (0, 0),
                    ((0, segment.duration, segment.duration),) * 2)
        )
        bases = (params['baseModulationA'], params['baseModulationB'])
        requestedDuration = params['sweepDuration'] or segment.duration
        if (channels, modulations, bases) == previous[:3] and all(
            channel.end_frequency is None or sweep[2] == requestedDuration
            for channel, sweep in zip(channels, previous[4])
        ):
            return None
        window = self._session_renderer.windowsBySegment[index]
        elapsed = max(0, self._session_sample - window.start)
        rampStarts = tuple(
            elapsed if new.mod_type in rampModulations and new != old else start
            for old, new, start in zip(previous[1], modulations, previous[3])
        )
        duration = requestedDuration
        if not self._session_renderer.continuous:
            duration = min(duration, max(1, window.length - elapsed) / self.sample_rate)
        sweeps = tuple(
            (elapsed, duration, requestedDuration)
            if new.end_frequency is not None
            and (new.frequency != old.frequency or new.end_frequency != old.end_frequency or sweep[2] != requestedDuration)
            else sweep
            for old, new, sweep in zip(previous[0], channels, previous[4])
        )
        current = (channels, modulations, bases, rampStarts, sweeps)
        previous_slews = self._sessionFrequencySlews.copy()
        self._smoothSessionFrequency(index, segment, previous, current)
        self._session_overrides[index] = current
        return index, previous, previous_slews

    def _smoothSessionFrequency(self, index, segment, previous, current):
        window = self._session_renderer.windowsBySegment[index]
        elapsed = (self._session_sample - window.start) / self.sample_rate
        if elapsed <= 0 or (not self._session_renderer.continuous and self._session_sample >= window.end):
            return
        for column, (old, new) in enumerate(zip(previous[0], current[0])):
            oldSweep, newSweep = previous[4][column], current[4][column]
            if old.frequency == new.frequency and old.end_frequency == new.end_frequency and oldSweep == newSweep:
                continue
            carrier_time = elapsed
            mod = segment.signalModulation(column, previous[1][column], previous[2])
            if mod.mod_type == ModulationType.FM:
                carrier_time += fm_time_offset(elapsed, mod.rate, mod.depth)
            oldTime = carrier_time - oldSweep[0] / self.sample_rate
            newTime = carrier_time - newSweep[0] / self.sample_rate
            phase = 2 * np.pi * (
                sweepCycles(oldTime, old.frequency, old.end_frequency, oldSweep[1])
                - sweepCycles(newTime, new.frequency, new.end_frequency, newSweep[1])
            )
            delta = (
                sweepFrequency(oldTime, old.frequency, old.end_frequency, oldSweep[1])
                - sweepFrequency(newTime, new.frequency, new.end_frequency, newSweep[1])
            )
            previous_slew = self._sessionFrequencySlews.get((index, column))
            if previous_slew is not None:
                phase += previous_slew.phaseShift(elapsed)
                delta += previous_slew.remainingFrequency(elapsed)
            self._sessionFrequencySlews[index, column] = FrequencySlew(elapsed, phase % (2 * np.pi), delta)

    @staticmethod
    def _session_gain(params):
        balance = params['balance']
        return np.array([1.0 - max(balance, 0.0), 1.0 + min(balance, 0.0)],
                        dtype=np.float32) * params['master_volume']

    def _render_session_callback(self, outdata, frames):
        renderer = self._session_renderer
        outdata[:] = 0
        end = None if renderer.continuous else renderer.sample_count
        if end is not None and self._session_sample >= end and not self._session.loop:
            self._session_finished = True
            return

        params = self.live_params.get_snapshot()
        changed = self._capture_session_controls(params)
        old_gain = self._session_gain(self._previous_session_mix)
        gain = self._session_gain(params)
        self._previous_session_mix = params
        offset = 0
        while offset < frames:
            if end is not None and self._session_sample >= end:
                if not self._session.loop:
                    break
                self._session_sample = 0
                self._session_overrides.clear()
                self._sessionFrequencySlews.clear()
                self._load_session_segment(renderer.segment_index(0))

            index = renderer.segment_index(self._session_sample)
            if index != self._current_segment_idx:
                self._load_session_segment(index)

            count = frames - offset
            if end is not None:
                count = min(count, end - self._session_sample)
            stereo = renderer.render(self._session_sample, count, self._session_overrides,
                                     self._sessionFrequencySlews)
            fade_count = min(count, self.CROSSFADE_SAMPLES)
            if offset == 0 and changed:
                index, previous, previous_slews = changed
                old_overrides = {**self._session_overrides, index: previous}
                old = renderer.render(self._session_sample, fade_count, old_overrides, previous_slews)
                weight = self._fade_out[:fade_count]
                stereo[:fade_count] += (old - stereo[:fade_count]) * weight
            if offset == 0 and not np.array_equal(old_gain, gain):
                stereo[:fade_count] *= gain + (old_gain - gain) * self._fade_out[:fade_count]
                stereo[fade_count:] *= gain
            else:
                stereo *= gain
            if self._seek_fade_remaining:
                fade_length = max(2, round(self.sample_rate * 0.01))
                fade_count = min(count, self._seek_fade_remaining)
                start = fade_length - self._seek_fade_remaining
                stereo[:fade_count] *= (np.arange(start, start + fade_count) / (fade_length - 1))[:, None]
                self._seek_fade_remaining -= fade_count
            np.clip(stereo, -1.0, 1.0, out=stereo)
            outdata[offset:offset + count] = stereo
            self._session_sample += count
            offset += count

        self._session_position = self._session_sample / self.sample_rate
        self._position_cb_counter += 1
        if self._on_position_update and self._position_cb_counter >= self._POSITION_CB_EVERY:
            self._position_cb_counter = 0
            self._on_position_update(self._session_position, self._current_segment_idx)

    # ─── Properties ─────────────────────────────────────────────────

    @property
    def session_duration(self) -> float:
        if self._wav is not None:
            return self._wav.getnframes() / self._wav.getframerate()
        if self._session_renderer is None or self._session_renderer.continuous:
            return 0.0
        return self._session_renderer.sample_count / self.sample_rate

    @property
    def position(self) -> float:
        """Current playback position in seconds."""
        return self._session_position

    @property
    def current_segment(self) -> Optional[PatternSegment]:
        """Currently playing segment."""
        if self._session and self._session.segments:
            if self._current_segment_idx < len(self._session.segments):
                return self._session.segments[self._current_segment_idx]
        return None

    @property
    def playback_finished(self) -> bool:
        return self._session_finished

    @property
    def is_playing(self) -> bool:
        return self.state == EngineState.PLAYING

    @property
    def is_paused(self) -> bool:
        return self.state == EngineState.PAUSED

    @property
    def is_stopped(self) -> bool:
        return self.state == EngineState.STOPPED
