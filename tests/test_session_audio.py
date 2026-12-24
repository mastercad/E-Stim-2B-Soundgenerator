import json
import random
import tempfile
import unittest
import wave
from pathlib import Path
from threading import Event, Lock, Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from core import android_audio, audio_output
from core.android_audio import AndroidAudioStream
from core.export import AudioExporter
from core.modulation import ModulationParams, ModulationType, Modulator
from core.patterns import ChannelConfig, PatternSegment, TransitionType, create_preset_patterns
from core.session import Session, SessionLibrary
from core.save_names import named_path, suggest_name
from core.session_generator import (
    GeneratorConfig, IntensityCurve, SessionGenerator, SessionStyle, copy_with_continuous_phrases, quick_generate,
)
from core.session_render import SessionRenderer
from core.waveforms import WaveformGenerator, WaveformType


# Keep the digital tests independent of PortAudio and installed audio devices.
with patch.dict('sys.modules', {'sounddevice': None}):
    from core import audio_engine


class SessionAudioTests(unittest.TestCase):
    def test_live_frequency_range_restarts_then_holds_the_configured_endpoint(self):
        rate = 8000
        segment = PatternSegment(duration=1, channel_a=ChannelConfig(frequency=222))
        engine = audio_engine.AudioEngine(rate)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(engine, "_start_stream"):
            engine.play_session(Session(segments=[segment], master_volume=1), continuous=True)

        def render(frames):
            output = np.empty((frames, 2), dtype=np.float32)
            engine._audio_callback(output, frames, None, None)
            return output[:, 0]

        def frequency(signal):
            rising = np.flatnonzero((signal[:-1] <= 0) & (signal[1:] > 0))
            return rate / np.mean(np.diff(rising))

        render(3 * rate)
        engine.live_params.update(frequency_a=400, endFrequencyA=222)
        falling = render(2 * rate)
        self.assertGreater(frequency(falling[800:1600]), 365)
        self.assertLess(frequency(falling[6400:7200]), 265)
        self.assertAlmostEqual(frequency(falling[-2000:]), 222, delta=1)
        engine.live_params.update(frequency_a=222, endFrequencyA=400)
        rising = render(2 * rate)
        self.assertLess(frequency(rising[800:1600]), 255)
        self.assertGreater(frequency(rising[6400:7200]), 365)
        self.assertAlmostEqual(frequency(rising[-2000:]), 400, delta=1)

    def test_auto_generator_draws_each_channels_pitch_and_level_independently(self):
        state = np.random.get_state()
        random_state = random.getstate()
        try:
            random.seed(52)
            np.random.seed(52)
            config = GeneratorConfig(total_duration=60, num_phases=8, allow_pauses=False, freq_range=(299, 301))
            sessions = [SessionGenerator(config).generate() for _ in range(20)]
        finally:
            np.random.set_state(state)
            random.setstate(random_state)
        tones = set()
        levels = set()
        level_direction = {ModulationType.RAMP_UP: 1, ModulationType.RAMP_DOWN: -1}
        for session in sessions:
            for segment in session.segments:
                channel_a, channel_b = segment.channel_a, segment.channel_b
                ends = tuple(channel.frequency if channel.end_frequency is None else channel.end_frequency
                             for channel in (channel_a, channel_b))
                tones.add(tuple(int(np.sign(end - channel.frequency))
                                for end, channel in zip(ends, (channel_a, channel_b))))
                self.assertTrue(all(299 <= frequency <= 301 for frequency in (
                    channel_a.frequency, channel_b.frequency, *ends
                )))
                modulations = (segment.modulation_a, segment.modulation_b)
                levels.add(tuple(level_direction.get(mod.mod_type, 0) for mod in modulations))
                for modulation in modulations:
                    if modulation.mod_type in level_direction:
                        self.assertAlmostEqual(1 / modulation.rate, segment.duration)
        combinations = {(a, b) for a in (-1, 0, 1) for b in (-1, 0, 1)}
        self.assertEqual(tones, combinations)
        self.assertEqual(levels, combinations)

    def test_saved_opposite_level_ramps_also_shape_pulse_segments(self):
        rate = 8000
        base = PatternSegment(duration=4, pulse_pattern="double",
                              modulation_a=ModulationParams(rate=4),
                              modulation_b=ModulationParams(rate=4))
        ramped = PatternSegment.from_dict(base.to_dict())
        ramped.pulseRate = 4
        ramped.modulation_a = ModulationParams(ModulationType.RAMP_UP, .25, 1)
        ramped.modulation_b = ModulationParams(ModulationType.RAMP_DOWN, .25, 1)
        session = Session.from_dict(Session(segments=[ramped]).to_dict())
        rendered = SessionRenderer(session, rate).render(0, 4 * rate)
        reference = SessionRenderer(Session(segments=[base]), rate).render(0, 4 * rate)
        progress = np.arange(4 * rate) / (4 * rate)
        np.testing.assert_allclose(rendered[:, 0], reference[:, 0] * progress, atol=1e-7)
        np.testing.assert_allclose(rendered[:, 1], reference[:, 1] * (1 - progress), atol=1e-7)
        ramped.modulation_a.mod_type = ramped.modulation_b.mod_type = ModulationType.NONE
        flat = SessionRenderer(Session(segments=[ramped]), rate).render(0, 4 * rate)
        np.testing.assert_array_equal(flat, reference)

    def test_level_ramps_preserve_generated_modulation_and_envelope_after_reload(self):
        sampleRate = 8000
        base = PatternSegment(
            duration=2, use_envelope=True,
            modulation_a=ModulationParams(ModulationType.AM, 4, .75),
            modulation_b=ModulationParams(ModulationType.FM, 2, .5),
        )
        ramped = PatternSegment.from_dict(base.to_dict())
        ramped.baseModulationA = base.modulation_a
        ramped.baseModulationB = base.modulation_b
        ramped.modulation_a = ModulationParams(ModulationType.RAMP_UP, .5, 1)
        ramped.modulation_b = ModulationParams(ModulationType.RAMP_DOWN, .5, 1)
        restored = Session.from_dict(Session(segments=[ramped]).to_dict())
        frames = 2 * sampleRate
        progress = np.arange(frames) / frames
        reference = SessionRenderer(Session(segments=[base]), sampleRate).render(0, frames)
        rendered = SessionRenderer(restored, sampleRate).render(0, frames)
        np.testing.assert_allclose(rendered[:, 0], reference[:, 0] * progress, atol=1e-7)
        np.testing.assert_allclose(rendered[:, 1], reference[:, 1] * (1 - progress), atol=1e-7)
        restored.segments[0].modulation_a.mod_type = ModulationType.NONE
        flat = SessionRenderer(restored, sampleRate).render(0, frames)
        np.testing.assert_array_equal(flat[:, 0], reference[:, 0])

    def test_pulses_keep_audible_am_with_a_saved_ramp(self):
        segment = PatternSegment(duration=2, pulse_pattern="double", pulseRate=4,
                                 modulation_a=ModulationParams(ModulationType.RAMP_UP, .5, 1))
        rate = 8000
        rampOnly = SessionRenderer(Session(segments=[segment]), rate).render(0, rate)
        segment.baseModulationA = ModulationParams(ModulationType.AM, 2, .75)
        restored = Session.from_dict(Session(segments=[segment]).to_dict())
        layered = SessionRenderer(restored, rate).render(0, rate)
        self.assertGreater(float(np.max(np.abs(layered[:, 0] - rampOnly[:, 0]))), .05)
        np.testing.assert_array_equal(layered[:, 1], rampOnly[:, 1])

    def test_chirp_and_burst_honor_the_end_frequency(self):
        generator = WaveformGenerator(8000)
        times = np.arange(8000) / 8000
        for waveform in (WaveformType.CHIRP, WaveformType.BURST):
            with self.subTest(waveform=waveform):
                samples = generator.render_at(waveform, times, 100, 1, 1, 1, end_frequency=75)
                expected = np.sin(2 * np.pi * (100 * times - 12.5 * times ** 2))
                np.testing.assert_allclose(samples, expected, atol=1e-12)

    def test_independent_live_end_frequencies_allow_opposite_glides(self):
        rate = 8000
        original = PatternSegment(duration=1, channel_a=ChannelConfig(frequency=90),
                                  channel_b=ChannelConfig(frequency=360))
        engine = audio_engine.AudioEngine(rate)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(engine, "_start_stream"):
            engine.play_session(Session(segments=[original], master_volume=1))
        draft = PatternSegment.from_dict(original.to_dict())
        draft.channel_a.end_frequency = 360
        draft.channel_b.end_frequency = 90
        engine.live_params.load_from_segment(draft)
        output = np.empty((rate, 2), dtype=np.float32)
        engine._audio_callback(output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)

        saved = Session.from_dict(Session(segments=[draft]).to_dict())
        expected = SessionRenderer(saved, rate).render(0, rate)
        fade = engine.CROSSFADE_SAMPLES
        np.testing.assert_array_equal(output[fade:], expected[fade:])
        early = np.count_nonzero((output[800:1599] <= 0) & (output[801:1600] > 0), axis=0)
        late = np.count_nonzero((output[6400:7199] <= 0) & (output[6401:7200] > 0), axis=0)
        self.assertGreater(late[0], early[0])
        self.assertLess(late[1], early[1])

    def test_continuous_generator_plays_past_wav_duration_and_keeps_live_controls(self):
        rate = 8000
        segment = PatternSegment(duration=1, channel_a=ChannelConfig(frequency=79))
        session = Session(segments=[segment], master_volume=1)
        engine = audio_engine.AudioEngine(rate)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(engine, "_start_stream"):
            engine.play_session(session, continuous=True)
        callback = engine._audio_callback
        before = np.empty((4000, 2), dtype=np.float32)
        for _ in range(5):
            callback(before, len(before), android_audio.BUFFERED_AUDIO_TRACK, None)
        self.assertEqual(engine.position, 2.5)
        self.assertFalse(engine.playback_finished)
        self.assertGreater(float(np.max(np.abs(before))), .5)

        engine.set_frequency("a", 321)
        after = np.empty((2400, 2), dtype=np.float32)
        callback(after, len(after), android_audio.BUFFERED_AUDIO_TRACK, None)
        settled = after[-800:, 0]
        rising = np.flatnonzero((settled[:-1] <= 0) & (settled[1:] > 0))
        self.assertAlmostEqual(rate / np.mean(np.diff(rising)), 321, delta=2)
        self.assertTrue(engine.is_playing)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "generator.wav"
            AudioExporter(rate).export_segment(segment, path)
            with wave.open(str(path), "rb") as wav:
                self.assertEqual(wav.getnframes(), rate)

    def test_frequency_change_preserves_phase_and_eases_into_the_selected_pitch(self):
        rate = 8000
        segment = PatternSegment(duration=2, channel_a=ChannelConfig(frequency=79))
        session = Session(segments=[segment], master_volume=1)
        reference = SessionRenderer(session, rate)
        engine = audio_engine.AudioEngine(rate)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(engine, "_start_stream"):
            engine.play_session(session)
        warmup = np.empty((2771, 2), dtype=np.float32)
        engine._audio_callback(warmup, len(warmup), android_audio.BUFFERED_AUDIO_TRACK, None)
        engine.set_frequency("a", 321)
        output = np.empty((2400, 2), dtype=np.float32)
        engine._audio_callback(output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)

        old = reference.render(len(warmup), len(output))
        self.assertAlmostEqual(float(old[0, 0]), float(output[0, 0]), places=5)
        np.testing.assert_array_equal(output[:, 1], old[:, 1])
        settled = output[-800:, 0]
        rising = np.flatnonzero((settled[:-1] <= 0) & (settled[1:] > 0))
        self.assertAlmostEqual(rate / np.mean(np.diff(rising)), 321, delta=2)

    def test_playback_preferences_set_buffer_limit_and_start_ramp(self):
        settings = audio_engine.PlaybackSettings(buffer_size=768, max_amplitude=.15, soft_start=False)
        stream = Mock(abort_on_stop=False)
        engine = audio_engine.AudioEngine(8000, playback_settings=settings)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            audio_engine, "create_audio_stream", return_value=stream
        ) as factory:
            engine.play_free()
        self.assertEqual(factory.call_args.kwargs["blocksize"], 768)
        self.assertEqual(engine._start_fade_samples, 40)
        output = np.empty((768, 2), dtype=np.float32)
        factory.call_args.kwargs["callback"](output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)
        self.assertGreater(float(np.max(np.abs(output))), .14)
        self.assertLess(float(np.max(np.abs(output))), .151)

    def test_pulse_segment_responds_to_live_modulation_and_old_playful_labels(self):
        segment = PatternSegment(duration=2, pulse_pattern="double")
        session = Session(segments=[segment], master_volume=1, description="Auto-generated · Playful")
        renderer = SessionRenderer(session, 8000)
        self.assertIsNotNone(renderer.level_ceiling)
        engine = audio_engine.AudioEngine(8000)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(engine, "_start_stream"):
            engine.play_session(session)
        engine.set_modulation("a", ModulationType.AM, rate=4, depth=.9)
        output = np.empty((1500, 2), dtype=np.float32)
        engine._audio_callback(output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)
        self.assertFalse(np.array_equal(output[64:], renderer.render(64, len(output) - 64)))

    def test_live_modulation_rate_on_a_leaves_the_stored_pulse_rhythm_independent(self):
        stored = ModulationParams(ModulationType.AM, rate=4, depth=.9)
        segment = PatternSegment(duration=2, pulse_pattern="double", pulseRate=4, modulation_a=stored)
        renderer = SessionRenderer(Session(segments=[segment]), 8000)
        original = renderer.render(0, 8000)
        changed = ModulationParams(ModulationType.AM, rate=2, depth=.9)
        adjusted = renderer.render(0, 8000, overrides={
            0: ((segment.channel_a, segment.channel_b), (changed, segment.modulation_b))
        })
        self.assertFalse(np.array_equal(original[:, 0], adjusted[:, 0]))
        np.testing.assert_array_equal(original[:, 1], adjusted[:, 1])

    def test_corrupt_session_files_do_not_hide_other_saved_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            library = SessionLibrary(directory)
            session = Session(name="Funktioniert", segments=[PatternSegment()])
            library.save_session(session, "valid.json")
            segment = session.segments[0]
            data = segment.to_dict()
            data["channel_a"]["waveform"] = "unknown"
            Path(directory, "broken.json").write_text(json.dumps({"segments": [data]}))
            data = segment.to_dict()
            data["duration"] = 1e308
            Path(directory, "overflow.json").write_text(json.dumps({"segments": [data]}))
            self.assertEqual([entry["filename"] for entry in library.list_sessions()], ["valid.json"])

    def test_free_waveform_change_keeps_the_other_channel_and_output_limit(self):
        edited = audio_engine.AudioEngine(8000)
        reference = audio_engine.AudioEngine(8000)
        for engine in (edited, reference):
            engine.live_params.update(amplitude_a=.4, frequency_a=123, master_volume=1)
            output = np.empty((89, 2), dtype=np.float32)
            engine._audio_callback(output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)

        edited.set_waveform("a", WaveformType.SQUARE)
        changed = np.empty((128, 2), dtype=np.float32)
        unchanged = np.empty_like(changed)
        edited._audio_callback(changed, len(changed), android_audio.BUFFERED_AUDIO_TRACK, None)
        reference._audio_callback(unchanged, len(unchanged), android_audio.BUFFERED_AUDIO_TRACK, None)
        self.assertLess(float(np.max(np.abs(changed[:, 0]))), .400001)
        np.testing.assert_array_equal(changed[:, 1], unchanged[:, 1])

    def test_auto_generator_bounds_carrier_levels_by_the_requested_maximum(self):
        state = np.random.get_state()
        random_state = random.getstate()
        try:
            random.seed(0)
            np.random.seed(0)
            for minimum, maximum in ((.2, 0.), (0., .2)):
                config = GeneratorConfig(total_duration=60, style=SessionStyle.TEASING,
                                         min_intensity=minimum, max_intensity=maximum, randomness=1)
                session = SessionGenerator(config).generate()
                peak = max(channel.amplitude for segment in session.segments if not segment.is_pause
                           for channel in (segment.channel_a, segment.channel_b))
                self.assertLessEqual(peak, maximum)
        finally:
            np.random.set_state(state)
            random.setstate(random_state)

    def test_pwm_respects_channel_amplitudes_in_generator_and_session(self):
        segment = PatternSegment(
            duration=1,
            channel_a=ChannelConfig(amplitude=0),
            channel_b=ChannelConfig(amplitude=.2),
            modulation_a=ModulationParams(ModulationType.PWM),
            modulation_b=ModulationParams(ModulationType.PWM),
        )
        session = Session(segments=[segment], master_volume=1)
        renderer = SessionRenderer(session, 8000)
        rendered = renderer.render(800, 512)
        engine = audio_engine.AudioEngine(8000)
        engine.live_params.load_from_segment(segment)
        engine.set_master_volume(1)
        realtime = np.empty_like(rendered)
        engine._audio_callback(realtime, len(realtime), android_audio.BUFFERED_AUDIO_TRACK, None)

        for output in (rendered, realtime):
            np.testing.assert_array_equal(output[:, 0], 0)
            self.assertAlmostEqual(float(np.max(np.abs(output[:, 1]))), .2)

    def test_live_frequency_matches_saved_segment_with_a_glide(self):
        segment = PatternSegment(duration=2, channel_a=ChannelConfig(frequency=80, end_frequency=300))
        session = Session(segments=[segment], master_volume=1)
        engine = audio_engine.AudioEngine(8000)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(engine, "_start_stream"):
            engine.play_session(session)
        engine.set_frequency("a", 160)
        output = np.empty((512, 2), dtype=np.float32)
        engine._audio_callback(output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)

        saved = Session.from_dict(session.to_dict())
        saved.segments[0].channel_a.frequency = 160
        expected = SessionRenderer(saved, 8000).render(0, len(output))
        np.testing.assert_array_equal(output[engine.CROSSFADE_SAMPLES:], expected[engine.CROSSFADE_SAMPLES:])

    def test_teasing_level_control_only_attenuates_and_handles_overlaps(self):
        segments = [
            PatternSegment(duration=.5, transition=TransitionType.CROSSFADE,
                           transition_duration=.15,
                           channel_a=ChannelConfig(WaveformType.SQUARE, 180, .2),
                           channel_b=ChannelConfig(WaveformType.SINE, 160, .3)),
            PatternSegment(duration=.5,
                           channel_a=ChannelConfig(WaveformType.SQUARE, 180, .9),
                           channel_b=ChannelConfig(WaveformType.SINE, 160, .8)),
        ]
        session = Session(segments=segments, description="Auto-generiert | Stil: teasing | Kurve: automatic")
        renderer = SessionRenderer(session, 8000)
        reference = SessionRenderer(Session(segments=segments), 8000)
        output = renderer.render(0, renderer.sample_count)
        original = reference.render(0, reference.sample_count)
        self.assertEqual(renderer.sample_count, reference.sample_count)
        self.assertLess(float(np.max(np.abs(output))), .200001)
        self.assertGreater(float(np.max(np.abs(original))), .89)
        self.assertTrue(np.all(np.abs(output) <= np.abs(original) + 1e-7))
        streamed = np.concatenate([
            renderer.render(start, min(311, renderer.sample_count - start))
            for start in range(0, renderer.sample_count, 311)
        ])
        np.testing.assert_array_equal(streamed, output)

        session.master_volume = 2.0
        engine = audio_engine.AudioEngine(8000)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(engine, "_start_stream"):
            engine.play_session(session)
        playback = np.empty_like(output)
        engine._audio_callback(playback, len(playback), android_audio.BUFFERED_AUDIO_TRACK, None)
        self.assertLess(float(np.max(np.abs(playback))), .200001)
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "teasing.wav")
            AudioExporter(8000).export_session(session, path)
            with wave.open(path, "rb") as wav:
                pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
            self.assertLessEqual(int(np.max(np.abs(pcm))), int(.200001 * 32767))

        legacy = Session.from_dict({"description": None})
        self.assertEqual(SessionRenderer(legacy, 8000).sample_count, 0)

    def test_continuous_modulation_matches_one_shot_across_one_second(self):
        params = ModulationParams(ModulationType.AM, rate=1.25, depth=.5)
        signal = np.ones(24 * 2048)
        modulator = Modulator()
        streamed = np.concatenate([
            modulator.apply(block, params, continuous=True)
            for block in np.split(signal, 24)
        ])
        np.testing.assert_array_equal(streamed, Modulator().apply(signal, params))

    def test_wav_matches_player_callbacks_through_all_transition_types(self):
        rate = 44100
        segments = [
            PatternSegment(duration=.55, transition=transition, transition_duration=.21,
                           channel_a=ChannelConfig(waveform, 217),
                           modulation_b=ModulationParams(modulation, 1.3, .4),
                           use_envelope=index % 2 == 0,
                           pulse_pattern="reply" if index == 2 else "",
                           channel_sequence=["stereo", "a", "b"] if index == 2 else [])
            for index, (transition, waveform, modulation) in enumerate((
                (TransitionType.CROSSFADE, WaveformType.SINE, ModulationType.AM),
                (TransitionType.FADE_OUT_IN, WaveformType.TRIANGLE, ModulationType.FM),
                (TransitionType.INSTANT, WaveformType.NOISE, ModulationType.GROUPED),
                (TransitionType.CROSSFADE, WaveformType.CHIRP, ModulationType.WAVE),
            ))
        ]
        session = Session(segments=segments, sample_rate=rate)
        engine = audio_engine.AudioEngine(rate)
        with patch.object(audio_engine, 'HAS_AUDIO', True), patch.object(engine, '_start_stream'):
            engine.play_session(session)
        renderer = SessionRenderer(session, rate)
        blocks = []
        for _ in range((renderer.sample_count + 510) // 511):
            buffer = np.empty((511, 2), dtype=np.float32)
            engine._audio_callback(buffer, len(buffer), None, None)
            blocks.append(buffer)
        live = np.concatenate(blocks)
        self.assertTrue(np.all(live[renderer.sample_count:] == 0))
        self.assertTrue(np.all(live[[0, renderer.sample_count - 1]] == 0))
        live_pcm = (live[:renderer.sample_count] * 32767).astype('<i2')

        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'test.wav')
            AudioExporter(rate).export_session(session, path)
            with wave.open(path, 'rb') as wav:
                self.assertEqual(wav.getnframes(), renderer.sample_count)
                exported = np.frombuffer(wav.readframes(wav.getnframes()), '<i2').reshape(-1, 2)
        np.testing.assert_array_equal(live_pcm, exported)
        self.assertAlmostEqual(engine.session_duration, session.rendered_duration)

    def test_free_fm_matches_session_signal_across_callback_boundaries(self):
        rate = 44100
        segment = PatternSegment(
            duration=.75,
            channel_a=ChannelConfig(WaveformType.SINE, 80),
            channel_b=ChannelConfig(WaveformType.SINE, 80),
            modulation_a=ModulationParams(ModulationType.FM, 6.1, .56),
        )
        renderer = SessionRenderer(Session(segments=[segment]), rate)
        engine = audio_engine.AudioEngine(rate)
        engine.live_params.load_from_segment(segment)
        engine.live_params.update(master_volume=1)
        blocks = []
        for _ in range(10):
            buffer = np.empty((511, 2), dtype=np.float32)
            engine._audio_callback(buffer, len(buffer), None, None)
            blocks.append(buffer)
        live = np.concatenate(blocks)
        expected = renderer.render(0, len(live))
        np.testing.assert_allclose(live[441:], expected[441:], atol=1e-6)
        self.assertGreater(float(np.max(np.abs(live[441:, 0] - live[441:, 1]))), .1)

    def test_live_fm_rate_and_depth_changes_keep_phase_and_smooth_samples(self):
        for changed in ({"mod_rate_a": 8.2}, {"mod_depth_a": .20}):
            with self.subTest(changed=changed):
                engines = [audio_engine.AudioEngine() for _ in range(2)]
                for engine in engines:
                    engine.live_params.update(mod_type_a=ModulationType.FM, mod_rate_a=6.1,
                                              mod_depth_a=.56, master_volume=1)

                def render(engine, frames):
                    output = np.empty((frames, 2), dtype=np.float32)
                    engine._audio_callback(output, frames, None, None)
                    return output[:, 0]

                for engine in engines:
                    for _ in range(177):
                        previous = render(engine, 2048)
                engines[0].live_params.update(**changed)
                moved = render(engines[0], 2048)
                original = render(engines[1], 2048)
                self.assertAlmostEqual(float(moved[0]), float(original[0]), places=6)
                self.assertLess(float(np.max(np.abs(np.diff(np.r_[previous[-1], moved])))), .02)
                self.assertGreater(float(np.max(np.abs(moved - original))), .1)

    def test_selecting_a_live_ramp_starts_it_at_the_current_playback_position(self):
        for mode, expected in ((ModulationType.RAMP_UP, (0.25, 0.70)),
                               (ModulationType.RAMP_DOWN, (0.70, 0.25))):
            with self.subTest(mode=mode):
                engine = audio_engine.AudioEngine(sample_rate=8000)
                engine.live_params.update(master_volume=1, mod_depth_a=.65, mod_rate_a=1)
                before = np.empty((16000, 2), dtype=np.float32)
                engine._audio_callback(before, len(before), None, None)
                engine.set_modulation('a', mode)
                after = np.empty((8400, 2), dtype=np.float32)
                engine._audio_callback(after, len(after), None, None)
                peak_start = np.max(np.abs(after[70:170, 0]))
                peak_end = np.max(np.abs(after[8000:, 0]))
                self.assertAlmostEqual(float(peak_start), expected[0], delta=.015)
                self.assertAlmostEqual(float(peak_end), expected[1], delta=.015)

    def test_manual_preview_ramps_restart_independently_during_playback(self):
        rate = 8000
        segment = PatternSegment(duration=1)
        segment.channel_a.amplitude = segment.channel_b.amplitude = .6
        engine = audio_engine.AudioEngine(rate)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(engine, "_start_stream"):
            engine.play_session(Session(segments=[segment], master_volume=1), continuous=True)

        def read(frames):
            output = np.empty((frames, 2), dtype=np.float32)
            engine._audio_callback(output, frames, None, None)
            return output

        read(3 * rate)
        engine.set_modulation("a", ModulationType.RAMP_UP, rate=1, depth=.5)
        rising = read(rate // 2)
        engine.set_modulation("b", ModulationType.RAMP_DOWN, rate=1, depth=.5)
        simultaneous = read(rate + rate // 8)
        np.testing.assert_allclose(np.max(np.abs(rising[80:160]), axis=0), [.306, .6], atol=.01)
        np.testing.assert_allclose(np.max(np.abs(simultaneous[80:160]), axis=0), [.456, .596], atol=.01)
        np.testing.assert_allclose(np.max(np.abs(simultaneous[-800:]), axis=0), [.6, .3], atol=.01)
        engine.set_modulation("a", ModulationType.RAMP_UP, rate=.5, depth=.5)
        restarted = read(rate // 4)
        np.testing.assert_allclose(np.max(np.abs(restarted[80:160]), axis=0), [.303, .3], atol=.01)
        self.assertTrue(engine.is_playing)

    def test_live_waveform_change_crossfades_only_the_selected_channel(self):
        session = Session(segments=[PatternSegment(
            duration=3,
            channel_a=ChannelConfig(WaveformType.SINE, 323),
            channel_b=ChannelConfig(WaveformType.TRIANGLE, 667),
            modulation_a=ModulationParams(ModulationType.TREMOLO, 5.8, .4),
            modulation_b=ModulationParams(ModulationType.TREMOLO, 3.1, .48),
        )])
        for channel, index in (("a", 0), ("b", 1)):
            with self.subTest(channel=channel):
                changed, control = audio_engine.AudioEngine(), audio_engine.AudioEngine()
                for engine in (changed, control):
                    with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(engine, "_start_stream"):
                        engine.play_session(session)
                output = np.empty((changed.BUFFER_SIZE, 2), dtype=np.float32)
                reference = np.empty_like(output)
                for _ in range(10):
                    changed._audio_callback(output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)
                    control._audio_callback(reference, len(reference), android_audio.BUFFERED_AUDIO_TRACK, None)
                np.testing.assert_array_equal(output, reference)

                changed.set_waveform(channel, WaveformType.SAWTOOTH)
                changed._audio_callback(output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)
                control._audio_callback(reference, len(reference), android_audio.BUFFERED_AUDIO_TRACK, None)

                np.testing.assert_array_equal(output[:, 1 - index], reference[:, 1 - index])
                self.assertAlmostEqual(float(output[0, index]), float(reference[0, index]), places=6)
                self.assertGreater(float(np.max(np.abs(output[:, index] - reference[:, index]))), .1)
                self.assertEqual(changed.position, control.position)
                self.assertIsNone(changed.audio_fault)

    def test_audio_fault_stays_muted_after_underflow_or_late_callback(self):
        for fault in ("underflow", "deadline"):
            with self.subTest(fault=fault):
                engine = audio_engine.AudioEngine()
                output = np.empty((512, 2), dtype=np.float32)
                if fault == "underflow":
                    engine._audio_callback(output, len(output), None,
                                           SimpleNamespace(output_underflow=True))
                else:
                    with patch.object(audio_engine, 'perf_counter', side_effect=(1.0, 1.1)):
                        engine._audio_callback(output, len(output), None, None)
                self.assertIsNotNone(engine.audio_fault)
                self.assertTrue(np.all(output == 0))
                output.fill(.5)
                engine._audio_callback(output, len(output), None, None)
                self.assertTrue(np.all(output == 0))

    def test_android_propagates_an_underrun_from_the_native_writer(self):
        backend = AndroidAudioStream.__new__(AndroidAudioStream)
        backend.blocksize = 32
        backend.channels = 2
        backend._running = True
        backend._aborting = False
        backend._primed = Mock()
        calls = []
        backend.callback = lambda out, *_: out.fill(.5)
        backend.on_error = lambda message: calls.append(message)
        backend._writer = SimpleNamespace(
            submit=Mock(return_value=False), getFailure=lambda: "AudioTrack underrun",
            hadUnderrun=lambda: True, abort=lambda: calls.append("abort"),
            getLastWriteNanos=lambda: 1_000_000,
        )
        with self.assertLogs("core.android_audio", level="WARNING") as captured:
            backend._audio_loop()
        self.assertFalse(backend._running)
        self.assertIn("Pufferaussetzer", calls[0])
        self.assertEqual(calls[1:], ["abort"])
        backend._writer.submit.assert_called_once()
        self.assertIn("AudioTrack underrun", captured.output[0])

    def test_android_uses_track_underruns_instead_of_one_block_render_time(self):
        engine = audio_engine.AudioEngine()
        backend = AndroidAudioStream.__new__(AndroidAudioStream)
        backend.blocksize = 2048
        backend.channels = 2
        backend._running = True
        backend._aborting = False
        backend._primed = Mock()
        backend.callback = engine._audio_callback
        backend.on_error = engine._set_audio_fault
        backend._writer = SimpleNamespace(
            submit=Mock(side_effect=(True, False)), getFailure=lambda: "AudioTrack underrun",
            hadUnderrun=lambda: True, abort=lambda: None,
            getLastWriteNanos=lambda: 1_000_000,
        )

        with patch.object(engine, '_render_output', side_effect=lambda out, _: out.fill(.5)):
            with patch.object(audio_engine, 'perf_counter', side_effect=(1.0, 1.1, 1.2, 1.3)):
                with self.assertLogs("core.android_audio", level="WARNING"):
                    backend._audio_loop()

        first_block = backend._writer.submit.call_args_list[0].args[0]
        self.assertTrue(np.all(np.frombuffer(first_block, dtype='<i2') == 16383))
        self.assertIn("Pufferaussetzer", engine.audio_fault)

    def test_android_primes_the_track_with_silence_within_its_capacity(self):
        backend = AndroidAudioStream.__new__(AndroidAudioStream)
        backend.channels = 2
        backend._block_bytes = 128
        backend._buffer_size = 6 * backend._block_bytes
        backend._running = False
        backend._primed = android_audio.threading.Event()
        calls = []
        backend._write_pcm = calls.append
        backend._track = SimpleNamespace(
            getBufferSizeInFrames=lambda: 80,
            getUnderrunCount=lambda: 0,
            play=lambda: calls.append("play"),
        )
        def render_ahead(pcm):
            calls.append(pcm)
            if calls.count(bytes(128)) == 4:
                backend._running = False
            return True

        backend.blocksize = 32
        backend.callback = None
        backend.AudioTrackWriter = Mock(return_value=SimpleNamespace(
            start=lambda: calls.append("writer"), submit=render_ahead,
        ))
        with patch.object(android_audio.threading, 'Thread') as thread:
            thread.return_value.start.side_effect = backend._audio_loop
            backend.start()
        backend.AudioTrackWriter.assert_called_once_with(backend._track, 4, 0, 320, 4)
        self.assertEqual(calls, [bytes(320), *([bytes(128)] * 4), "play", "writer"])

    def test_android_allocates_six_blocks_even_if_track_minimum_is_smaller(self):
        track = Mock()
        track.getMinBufferSize.return_value = 4096
        track.MODE_STREAM = 1
        classes = {
            "android.media.AudioTrack": track,
            "android.media.AudioFormat": SimpleNamespace(
                CHANNEL_OUT_STEREO=12, ENCODING_PCM_16BIT=2
            ),
            "android.media.AudioManager": SimpleNamespace(STREAM_MUSIC=3),
            "org.estim2b.audio.AudioTrackWriter": Mock(),
        }
        with patch.dict('sys.modules', {'jnius': SimpleNamespace(autoclass=classes.__getitem__)}):
            AndroidAudioStream(samplerate=44100, channels=2, blocksize=2048)
        track.assert_called_once_with(3, 44100, 12, 2, 6 * 2048 * 2 * 2, 1)

    def test_transport_starts_silent_and_drains_fade_before_stop_or_pause(self):
        for session in (None, Session(segments=[PatternSegment(duration=2)])):
            with self.subTest(session=session is not None):
                engine = audio_engine.AudioEngine(sample_rate=8000, buffer_size=128)
                calls = []
                samples = []

                def callback():
                    block = np.full((128, 2), np.nan, dtype=np.float32)
                    engine._audio_callback(block, len(block), None, None)
                    samples.append(block)

                def wait_for_fade(_timeout):
                    while not engine._output_silent.is_set():
                        callback()
                    return True

                stream = SimpleNamespace(
                    start=lambda: calls.append("start"),
                    stop=lambda: calls.append("drain"),
                    close=lambda: calls.append("close"),
                )
                with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
                    audio_engine, "create_audio_stream", return_value=stream
                ), patch.object(engine._output_silent, "wait", side_effect=wait_for_fade):
                    if session is None:
                        engine.play_free()
                    else:
                        engine.play_session(session)
                    for _ in range(10):
                        callback()
                    first_output = np.concatenate(samples)
                    self.assertTrue(np.all(first_output[:481] == 0))
                    self.assertGreater(float(np.max(np.abs(first_output[700:]))), .1)
                    samples.clear()
                    engine.pause()
                    self.assertTrue(engine.is_paused)
                    self.assertEqual(calls, ["start", "drain"])
                    self.assertTrue(np.all(np.concatenate(samples)[319:] == 0))
                    samples.clear()
                    engine.resume()
                    for _ in range(10):
                        callback()
                    self.assertTrue(np.all(np.concatenate(samples)[:481] == 0))
                    samples.clear()
                    engine.stop()
                    self.assertEqual(calls, ["start", "drain", "start", "drain", "close"])
                    final_output = np.concatenate(samples)
                    self.assertGreater(float(np.max(np.abs(final_output[:100]))), .1)
                    self.assertTrue(np.all(final_output[319:] == 0))

    def test_shared_output_keeps_one_backend_open_and_silent_between_views(self):
        router = audio_output.SharedAudioOutput()
        calls = []
        rendered = []
        callback = None

        def pump():
            out = np.empty((512, 2), dtype=np.float32)
            callback(out, len(out), None, None)
            rendered.append(out)
            return out

        def create_stream(**kwargs):
            nonlocal callback
            callback = kwargs["callback"]

            def start():
                calls.append("start")
                self.assertTrue(np.all(pump() == 0))

            return SimpleNamespace(start=start, close=lambda: calls.append("close"))

        def drain(engine):
            def wait(_timeout):
                while not engine._output_silent.is_set():
                    pump()
                return True
            return patch.object(engine._output_silent, "wait", side_effect=wait)

        first = audio_engine.AudioEngine(stream_factory=router.open)
        second = audio_engine.AudioEngine(stream_factory=router.open)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            audio_output, "create_audio_stream", side_effect=create_stream
        ) as factory:
            first.play_free()
            for _ in range(12):
                pump()
            self.assertGreater(float(np.max(np.abs(rendered[-1]))), .1)
            with drain(first):
                first.pause()
            self.assertTrue(np.all(pump() == 0))
            first.resume()
            self.assertTrue(np.all(pump() == 0))
            with drain(first):
                first.stop()
            self.assertTrue(np.all(pump() == 0))
            second.play_free()
            self.assertTrue(np.all(pump() == 0))
            for _ in range(12):
                pump()
            self.assertGreater(float(np.max(np.abs(rendered[-1]))), .1)
            with drain(second):
                second.stop()
            self.assertTrue(np.all(pump() == 0))
            self.assertEqual(factory.call_count, 1)
            self.assertEqual(calls, ["start"])
            router.close()
            self.assertEqual(calls, ["start", "close"])

    def test_explicit_restart_replaces_the_track_after_an_android_underrun(self):
        router = audio_output.SharedAudioOutput()
        self.addCleanup(router.close)
        session = Session(segments=[PatternSegment(duration=2)])
        engine = audio_engine.AudioEngine(stream_factory=router.open)
        backends = []

        def create_stream(**kwargs):
            backend = SimpleNamespace(
                start=Mock(), close=Mock(), had_underrun=False, **kwargs
            )
            backends.append(backend)
            return backend

        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            audio_output, "create_audio_stream", side_effect=create_stream
        ):
            engine.play_session(session)
            backends[0].had_underrun = True
            backends[0].on_error("AudioTrack meldet einen Pufferaussetzer")
            engine.stop()
            self.assertEqual(len(backends), 1)

            engine.play_session(session)
            backends[0].close.assert_called_once()
            self.assertTrue(backends[1].recover_underrun)
            self.assertIsNone(engine.audio_fault)
            output = np.empty((2048, 2), dtype=np.float32)
            for _ in range(4):
                backends[1].callback(output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)
            self.assertTrue(np.any(output))

    def test_android_stop_discards_the_backend_and_ignores_its_late_faults(self):
        router = audio_output.SharedAudioOutput()
        self.addCleanup(router.close)
        connections = []
        configs = []

        def create_stream(**kwargs):
            configs.append(kwargs)
            backend = Mock(spec=AndroidAudioStream)
            backend.had_underrun = False
            connections.append(backend)
            return backend

        engine = audio_engine.AudioEngine(stream_factory=router.open)
        session = Session(segments=[PatternSegment(duration=2)])
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            audio_output, "create_audio_stream", side_effect=create_stream
        ):
            engine.play_session(session)
            with patch.object(engine, "_drain_output") as drain:
                engine.stop()
                drain.assert_not_called()
            connections[0].close.assert_called_once()

            engine.play_session(session)
            configs[0]["on_error"]("late error from the retired track")
            output = np.empty((2048, 2), dtype=np.float32)
            configs[0]["callback"](output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)
            self.assertTrue(np.all(output == 0))
            for _ in range(4):
                configs[1]["callback"](output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)
            self.assertTrue(np.any(output))
            self.assertIsNone(engine.audio_fault)

    def test_android_pause_drains_before_closing_and_resumes_at_the_rendered_position(self):
        router = audio_output.SharedAudioOutput()
        self.addCleanup(router.close)
        engine = audio_engine.AudioEngine(stream_factory=router.open)
        first = Mock(spec=AndroidAudioStream)
        second = Mock(spec=AndroidAudioStream)
        first.had_underrun = second.had_underrun = False
        configs = []
        output = np.empty((2048, 2), dtype=np.float32)

        def create_stream(**kwargs):
            configs.append(kwargs)
            return (first, second)[len(configs) - 1]

        def pump(stream_index):
            configs[stream_index]["callback"](output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)

        def finish_fade(_timeout):
            pump(0)
            return engine._output_silent.is_set()

        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            audio_output, "create_audio_stream", side_effect=create_stream
        ):
            engine.play_session(Session(segments=[PatternSegment(duration=2)]))
            for _ in range(4):
                pump(0)
            with patch.object(engine._output_silent, "wait", side_effect=finish_fade):
                engine.pause()
            self.assertTrue(engine.is_paused)
            self.assertEqual([call[0] for call in first.method_calls if call[0] in ("stop", "close")],
                             ["stop", "close"])
            paused_position = engine.position
            engine.resume()
            self.assertEqual(engine.position, paused_position)
            for _ in range(4):
                pump(1)
            self.assertGreater(engine.position, paused_position)

    def test_pause_fades_before_the_next_segment_and_resumes_at_the_same_position(self):
        rate = 8000
        engine = audio_engine.AudioEngine(rate)
        first = PatternSegment(duration=1, transition=TransitionType.INSTANT)
        next_segment = PatternSegment(duration=1, channel_a=ChannelConfig(frequency=310))
        stream = Mock(abort_on_stop=False)
        samples = np.zeros((512, 2), dtype=np.float32)

        def finish_fade(_timeout):
            engine._audio_callback(samples, len(samples), android_audio.BUFFERED_AUDIO_TRACK, None)
            return engine._output_silent.is_set()

        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            audio_engine, "create_audio_stream", return_value=stream
        ), patch.object(engine._output_silent, "wait", side_effect=finish_fade):
            engine.play_session(Session(segments=[first, next_segment]))
            engine.seek(.98)
            engine._start_silence_samples = engine._start_fade_samples = 0
            engine.pause()
            self.assertTrue(engine.is_paused)
            self.assertIs(engine.current_segment, first)
            self.assertEqual(engine.position, .98)
            self.assertTrue(np.any(samples[:159]))
            np.testing.assert_array_equal(samples[159:], 0)
            engine.resume()
            self.assertEqual(engine.position, .98)

    def test_segment_preview_stop_fades_before_closing_android_output(self):
        engine = audio_engine.AudioEngine(8000)
        stream = Mock(abort_on_stop=True)
        samples = np.empty((512, 2), dtype=np.float32)

        def finish_fade(_timeout):
            engine._audio_callback(samples, len(samples), android_audio.BUFFERED_AUDIO_TRACK, None)
            return engine._output_silent.is_set()

        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            audio_engine, "create_audio_stream", return_value=stream
        ), patch.object(engine._output_silent, "wait", side_effect=finish_fade):
            session = quick_generate(1, "rhythmic")
            session.segments = session.segments[:1]
            engine.play_session(session)
            engine.seek(1)
            engine._start_silence_samples = engine._start_fade_samples = 0
            engine.stop(fade=True)
        self.assertEqual([call[0] for call in stream.method_calls], ["start", "stop", "close"])
        self.assertTrue(np.any(samples[:319]))
        np.testing.assert_array_equal(samples[319:], 0)

    def test_stop_defers_closing_a_wav_still_used_by_an_audio_callback(self):
        engine = audio_engine.AudioEngine()
        entered = Event()
        finish = Event()
        source = Mock()
        engine._wav = source
        output = np.empty((128, 2), dtype=np.float32)

        def held_render(samples, _frames):
            entered.set()
            finish.wait(2)
            samples.fill(.5)
            return False

        thread = Thread(target=engine._audio_callback, args=(output, len(output), None, None))
        with patch.object(engine, "_render_output", side_effect=held_render), patch.object(
            audio_engine, "HAS_AUDIO", True
        ):
            thread.start()
            try:
                self.assertTrue(entered.wait(1))
                engine.stop()
                source.close.assert_not_called()
                with self.assertRaisesRegex(RuntimeError, "vorherige Audioblock"):
                    engine.play_free()
            finally:
                finish.set()
                thread.join(2)
        self.assertFalse(thread.is_alive())
        source.close.assert_called_once()
        self.assertTrue(np.all(output == 0))

    def test_android_natural_completion_drains_the_tail_before_closing(self):
        router = audio_output.SharedAudioOutput()
        self.addCleanup(router.close)
        engine = audio_engine.AudioEngine(stream_factory=router.open)
        backend = Mock(spec=AndroidAudioStream)
        backend.had_underrun = False
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            audio_output, "create_audio_stream", return_value=backend
        ) as create:
            engine.play_session(Session(segments=[PatternSegment(duration=1)]))
            callback = create.call_args.kwargs["callback"]
            output = np.empty((2048, 2), dtype=np.float32)
            for _ in range(32):
                callback(output, len(output), android_audio.BUFFERED_AUDIO_TRACK, None)
                if engine._session_finished:
                    break
            self.assertTrue(engine._session_finished)
            self.assertTrue(engine.finish_playback())
            self.assertFalse(engine.is_playing)
            self.assertEqual([call[0] for call in backend.method_calls if call[0] in ("stop", "close")],
                             ["stop", "close"])

    def test_desktop_drain_preserves_the_in_flight_final_block(self):
        router = audio_output.SharedAudioOutput()
        self.addCleanup(router.close)
        rendering = Event()
        draining = Event()
        release_render = Event()
        output = np.empty((128, 2), dtype=np.float32)

        class RenderBarrier:
            def __init__(self):
                self.lock = Lock()

            def __enter__(self):
                self.lock.acquire()

            def __exit__(self, *_error):
                self.release()

            def acquire(self, *, timeout):
                draining.set()
                return self.lock.acquire(timeout=timeout)

            def release(self):
                self.lock.release()

            def locked(self):
                return self.lock.locked()

        def render(samples, *_args):
            rendering.set()
            release_render.wait(1)
            samples.fill(.25)

        router._render_lock = RenderBarrier()
        stream = router.open(samplerate=44100, channels=2, blocksize=128, dtype="float32",
                             callback=render, on_error=Mock())
        with patch.object(audio_output, "create_audio_stream", return_value=Mock()) as create:
            stream.start()
        draining.clear()
        callback = create.call_args.kwargs["callback"]
        render_thread = Thread(target=callback, args=(output, len(output), None, None))
        drain_thread = Thread(target=stream.stop)
        render_thread.start()
        try:
            self.assertTrue(rendering.wait(1))
            drain_thread.start()
            self.assertTrue(draining.wait(1))
        finally:
            release_render.set()
            render_thread.join(1)
            if drain_thread.ident is not None:
                drain_thread.join(1)
        self.assertFalse(drain_thread.is_alive())
        np.testing.assert_array_equal(output, .25)
        callback(output, len(output), None, None)
        np.testing.assert_array_equal(output, 0)

    def test_android_stop_waits_until_queued_samples_have_played(self):
        backend = AndroidAudioStream.__new__(AndroidAudioStream)
        backend.channels = 2
        backend.samplerate = 8000
        backend._buffer_size = 512
        backend._block_bytes = 128
        backend._running = True
        backend._aborting = False
        backend._written_bytes = 512
        backend._thread = None
        positions = iter((100, 128))
        calls = []
        backend._track = SimpleNamespace(
            getPlaybackHeadPosition=lambda: next(positions),
            stop=lambda: calls.append("stop"),
        )
        backend._writer = SimpleNamespace(
            finish=lambda: calls.append("finish"),
            join=lambda _timeout: calls.append("join"),
            isAlive=lambda: False,
            getFailure=lambda: None,
            getWrittenBytes=lambda: 512,
        )
        with patch.object(android_audio, "sleep") as wait:
            backend.stop()
        wait.assert_called_once()
        self.assertEqual(calls, ["finish", "join", "stop"])

    def test_wav_export_is_listed_and_plays_at_its_native_sample_rate(self):
        rate = 8000
        segment = PatternSegment(duration=.5)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Eigener Export.wav"
            AudioExporter(rate).export_segment(segment, path)
            wav_info, = SessionLibrary(directory).list_wav_files()
            self.assertEqual(wav_info["name"], "Eigener Export")
            engine = audio_engine.AudioEngine()
            stream = SimpleNamespace(start=lambda: None, close=lambda: None)
            with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
                audio_engine, "create_audio_stream", return_value=stream
            ) as factory:
                engine.play_wav(wav_info["filepath"])
            self.assertEqual(factory.call_args.kwargs["samplerate"], rate)
            self.assertAlmostEqual(engine.session_duration, .5)
            blocks = []
            for _ in range(10):
                out = np.empty((512, 2), dtype=np.float32)
                engine._audio_callback(out, len(out), None, None)
                blocks.append(out)
            samples = np.concatenate(blocks)
            self.assertTrue(np.all(samples[:480] == 0))
            self.assertGreater(float(np.max(np.abs(samples[800:3000]))), .1)
            self.assertTrue(np.all(samples[4479:] == 0))
            self.assertTrue(engine._session_finished)
            engine._stream = None
            engine.stop()

    def test_save_name_uses_signal_settings_and_preserves_existing_export(self):
        segment = PatternSegment(
            channel_a=ChannelConfig(frequency=474, amplitude=.7),
            channel_b=ChannelConfig(frequency=474, amplitude=.7),
            modulation_a=ModulationParams(ModulationType.WAVE, .6, .56),
            modulation_b=ModulationParams(ModulationType.WAVE, .6, .56),
        )
        proposal = suggest_name([segment])
        for expected in ("Langsame Pegelwellen", "474 Hz", "Pegel 70 %", "Rate 0.6 Hz", "Tiefe 56 %"):
            self.assertIn(expected, proposal)
        with tempfile.TemporaryDirectory() as directory:
            first = named_path(directory, "Meine/Wellen.wav", ".wav")
            first.touch()
            second = named_path(directory, "Meine/Wellen.wav", ".wav")
            self.assertEqual(first.name, "Meine-Wellen.wav")
            self.assertEqual(second.name, "Meine-Wellen (2).wav")
            self.assertEqual(first.parent, second.parent)

    def test_generated_joins_keep_short_overlaps_and_channel_handoffs_keep_signal(self):
        random.seed(81)
        np.random.seed(81)
        session = quick_generate(1, "rhythmic")
        self.assertTrue(session.smooth_handoffs)
        self.assertTrue(all(0 < seg.transition_duration <= .018 for seg in session.segments[:-1]))
        self.assertAlmostEqual(session.rendered_duration, 60, places=2)

        segment = PatternSegment(duration=4, channel_sequence=["a", "b"])
        renderer = SessionRenderer(Session(segments=[segment], smooth_handoffs=True), 8000)
        handoff = renderer.render(2 * 8000 - 20, 40)
        self.assertTrue(np.all(np.max(np.abs(handoff), axis=0) > .05))
        self.assertTrue(np.any(np.all(handoff != 0, axis=1)))
        np.testing.assert_array_equal(renderer.render(8000, 100)[:, 1], 0)
        np.testing.assert_array_equal(renderer.render(24000, 100)[:, 0], 0)

    def test_intentional_pulse_rests_are_optional_in_generated_sessions(self):
        segment = PatternSegment(duration=5, pulse_pattern="rests")
        for allow in (True, False):
            with self.subTest(allow=allow):
                session = Session(segments=[segment], allow_pulse_rests=allow, smooth_handoffs=True)
                renderer = SessionRenderer(Session.from_dict(session.to_dict()), 8000)
                rest = renderer.render(16000, 1600)
                self.assertEqual(bool(np.all(rest == 0)), allow)

    def test_player_preview_contains_routed_output_samples(self):
        segment = PatternSegment(duration=1, channel_sequence=["a"])
        engine = audio_engine.AudioEngine()
        with patch.object(audio_engine, 'HAS_AUDIO', True), patch.object(engine, '_start_stream'):
            engine.play_session(Session(segments=[segment]))
        buffer = np.empty((2048, 2), dtype=np.float32)
        engine._audio_callback(buffer, len(buffer), None, None)
        np.testing.assert_array_equal(engine.output_preview, buffer)
        self.assertGreater(float(np.max(np.abs(engine.output_preview[:, 0]))), .1)
        self.assertTrue(np.all(engine.output_preview[:, 1] == 0))

    def test_generated_pauses_are_whole_segments_and_preserve_requested_duration(self):
        random.seed(81)
        np.random.seed(81)
        config = GeneratorConfig(total_duration=180, num_phases=18, allow_pauses=True)
        session = SessionGenerator(config).generate()
        restored = Session.from_dict(session.to_dict())
        self.assertAlmostEqual(restored.rendered_duration, 180, places=2)
        renderer = SessionRenderer(restored, 8000)
        pauses = [window for window in renderer.windows if restored.segments[window.index].is_pause]
        self.assertTrue(pauses)
        for window in pauses:
            pause = renderer.render(window.start, window.length)
            np.testing.assert_array_equal(pause, 0)
            self.assertGreater(float(np.max(np.abs(renderer.render(window.start - 800, 700)))), .01)
            self.assertGreater(float(np.max(np.abs(renderer.render(window.end + 100, 700)))), .01)

    def test_repair_keeps_original_and_silences_only_separate_pause_segments(self):
        original = Session(segments=[
            PatternSegment(duration=4, pulse_pattern="rests", transition_duration=.5)
            for _ in range(12)
        ])
        corrected = copy_with_continuous_phrases(original, "Kopie")
        self.assertTrue(any(seg.is_pause for seg in corrected.segments))
        self.assertFalse(any(seg.is_pause for seg in original.segments))
        self.assertNotEqual(original.id, corrected.id)
        self.assertAlmostEqual(original.rendered_duration, corrected.rendered_duration, places=2)
        renderer = SessionRenderer(corrected, 8000)
        self.assertGreater(float(np.max(np.abs(renderer.render(16000, 1600)))), .01)

    def test_peak_level_reaches_next_phrase_gradually_without_a_long_overlap(self):
        channels = (
            ChannelConfig(WaveformType.SINE, 100, amplitude=.8),
            ChannelConfig(WaveformType.SINE, 100, amplitude=.2),
        )
        segments = [
            PatternSegment(duration=1, transition_duration=.01, channel_a=channel, channel_b=channel)
            for channel in channels
        ]
        renderer = SessionRenderer(Session(segments=segments, smooth_handoffs=True), 8000)
        boundary = renderer.starts[1]
        peaks = [
            np.max(np.abs(renderer.render(boundary - offset, 80)))
            for offset in (1520, 1120, 720, 320)
        ]
        self.assertTrue(all(left > right for left, right in zip(peaks, peaks[1:])))
        self.assertGreater(peaks[0], .7)
        self.assertLess(peaks[-1], .35)
        self.assertEqual(renderer.windows[0].end - boundary, 80)

    def test_quiet_moods_never_use_pauses_or_mute_either_channel(self):
        for style in (SessionStyle.RELAXATION, SessionStyle.MEDITATION):
            for seed in range(3):
                with self.subTest(style=style, seed=seed):
                    random.seed(seed)
                    np.random.seed(seed)
                    config = GeneratorConfig(
                        style=style, total_duration=60, num_phases=18, allow_pauses=True,
                        min_intensity=0, intensity_curve=IntensityCurve.LINEAR_DOWN,
                    )
                    session = Session.from_dict(SessionGenerator(config).generate().to_dict())
                    self.assertFalse(any(seg.is_pause for seg in session.segments))
                    self.assertTrue(all(seg.channel_floor > 0 for seg in session.segments))
                    self.assertTrue(all(
                        ch.waveform in (WaveformType.SINE, WaveformType.TRIANGLE) and ch.amplitude > 0
                        for seg in session.segments for ch in (seg.channel_a, seg.channel_b)
                    ))
                    renderer = SessionRenderer(session, 8000)
                    for start in range(1600, renderer.sample_count - 3200, 1600):
                        audio = renderer.render(start, 1600).reshape(-1, 80, 2)
                        rms = np.sqrt(np.mean(audio**2, axis=1))
                        self.assertTrue(np.all(rms > .01))
                    tail = renderer.render(renderer.sample_count - 800, 800)
                    self.assertTrue(np.all(tail[-1] == 0))
                    self.assertLess(float(np.max(np.abs(tail[-40:]))),
                                    float(np.max(np.abs(tail[:40]))))

    def test_imported_segment_retains_rendering_options_of_source_session(self):
        segment = PatternSegment(duration=5, pulse_pattern="rests", channel_sequence=["a", "b"])
        source = Session(segments=[segment], smooth_handoffs=True, allow_pulse_rests=False)
        settings = segment.to_dict()
        settings["smooth_handoffs"] = source.smooth_handoffs
        settings["allow_pulse_rests"] = source.allow_pulse_rests
        destination = Session(segments=[PatternSegment.from_dict(settings)])
        origin = SessionRenderer(source, 8000)
        imported = SessionRenderer(destination, 8000)
        np.testing.assert_array_equal(origin.render(0, origin.sample_count),
                                      imported.render(0, imported.sample_count))

    def test_fade_out_in_uses_configured_duration_when_previewing_one_segment(self):
        channel = ChannelConfig(frequency=100, amplitude=.7)
        segment = PatternSegment(
            duration=2, channel_a=channel, channel_b=channel,
            transition=TransitionType.FADE_OUT_IN, transition_duration=1.0,
        )
        renderer = SessionRenderer(Session(segments=[segment]), 8000)
        window, = renderer.windows
        self.assertEqual((window.fade_in, window.fade_out), (4000, 4000))
        data = renderer.render(0, renderer.sample_count)
        self.assertLess(float(np.max(np.abs(data[400:800]))), .08)
        self.assertGreater(float(np.max(np.abs(data[4800:5200]))), .65)
        self.assertLess(float(np.max(np.abs(data[-800:-400]))), .08)

    def test_last_segment_fades_out_without_a_following_segment(self):
        first = PatternSegment(duration=1, transition=TransitionType.INSTANT)
        last = PatternSegment(duration=1, transition=TransitionType.FADE_OUT_IN, transition_duration=.6)
        renderer = SessionRenderer(Session(segments=[first, last]), 8000)
        self.assertEqual(renderer.windows[-1].fade_out, 2400)
        self.assertEqual(renderer.sample_count, 16000)

    def test_short_loop_and_seek(self):
        engine = audio_engine.AudioEngine(8000)
        session = Session(segments=[PatternSegment(duration=.05)], loop=True)
        with patch.object(audio_engine, 'HAS_AUDIO', True), patch.object(engine, '_start_stream'):
            engine.play_session(session)
        output = np.empty((1000, 2), dtype=np.float32)
        engine._audio_callback(output, len(output), None, None)
        self.assertGreater(float(np.max(np.abs(output))), 0.1)
        np.testing.assert_array_equal(output[:400], output[400:800])
        engine.seek(.02)
        engine._audio_callback(output, len(output), None, None)
        self.assertTrue(np.all(output[0] == 0))
        self.assertFalse(engine._session_finished)

    def test_mix_duration_and_grouped_pulse_survive_session_roundtrip(self):
        random.seed(81)
        np.random.seed(81)
        session = quick_generate(1, 'mix')
        restored = Session.from_dict(session.to_dict())
        modes = {segment.signalModulation(0, segment.modulation_a).mod_type for segment in restored.segments}
        self.assertTrue(any(segment.pulse_pattern == "double" and
                            segment.signalModulation(0, segment.modulation_a).mod_type is ModulationType.GROUPED
                            for segment in restored.segments))
        self.assertTrue(any(segment.pulseRate for segment in restored.segments if segment.pulse_pattern))
        self.assertGreater(len(modes), 1)
        self.assertAlmostEqual(restored.rendered_duration, 60, places=2)
        self.assertGreaterEqual(len({segment.pulse_pattern for segment in restored.segments}), 4)
        self.assertTrue(all(segment.gain_contour for segment in restored.segments))
        self.assertTrue(all(segment.channel_a.end_frequency is not None for segment in restored.segments))

    def test_selected_mood_and_carrier_limits_apply_to_both_ends_of_each_glide(self):
        for style, patterns in (
            (SessionStyle.MEDITATION, {"slow", ""}),
            (SessionStyle.RHYTHMIC, {"double", "reply", "syncopated"}),
        ):
            with self.subTest(style=style):
                config = GeneratorConfig(style=style, total_duration=40, num_phases=6,
                                         freq_range=(1150, 1200))
                session = SessionGenerator(config).generate()
                self.assertEqual({segment.pulse_pattern for segment in session.segments}, patterns)
                self.assertGreater(len({round(segment.duration, 1) for segment in session.segments}), 1)
                for segment in session.segments:
                    for channel in (segment.channel_a, segment.channel_b):
                        self.assertTrue(1150 <= channel.frequency <= 1200)
                        self.assertTrue(1150 <= channel.end_frequency <= 1200)

    def test_pulse_score_has_real_rests_and_stereo_replies_across_blocks(self):
        rate = 8000
        segment = PatternSegment(
            duration=5, pulse_pattern="rests",
            channel_a=ChannelConfig(WaveformType.SINE, 100, end_frequency=140),
            channel_b=ChannelConfig(WaveformType.SINE, 100, end_frequency=140),
        )
        renderer = SessionRenderer(Session(segments=[segment]), rate)
        whole = renderer.render(0, renderer.sample_count)
        split = np.concatenate([
            renderer.render(start, min(511, renderer.sample_count - start))
            for start in range(0, renderer.sample_count, 511)
        ])
        np.testing.assert_array_equal(whole, split)
        self.assertTrue(np.all(whole[int(rate * 1.75):int(rate * 2.5)] == 0))
        left_leads = np.max(np.abs(whole[:rate]), axis=0)
        right_leads = np.max(np.abs(whole[int(rate * 2.5):rate * 4]), axis=0)
        self.assertGreater(left_leads[0], left_leads[1])
        self.assertGreater(right_leads[1], right_leads[0])


    def test_auto_stores_stereo_and_both_alternating_channels(self):
        for style in SessionStyle:
            with self.subTest(style=style):
                config = GeneratorConfig(style=style, total_duration=15, num_phases=1)
                session = SessionGenerator(config).generate()
                restored = Session.from_dict(session.to_dict())
                sequence = restored.segments[0].channel_sequence
                self.assertEqual(set(sequence), {"stereo", "a", "b"})
                turns = [channel for channel in sequence if channel != "stereo"]
                self.assertTrue(all(a != b for a, b in zip(turns, turns[1:])))

    def test_alternating_preset_mutes_other_channel_even_during_overlap(self):
        rate = 8000
        preset = create_preset_patterns()["alternating_channels"]
        stereo = PatternSegment(duration=1, transition_duration=.5)
        renderer = SessionRenderer(Session(segments=[stereo, preset]), rate)
        offset = renderer.starts[1]
        samples = renderer.render(offset, renderer.sample_count - offset)
        self.assertFalse(np.any(np.all(samples != 0, axis=1)))
        for index in range(8):
            turn = samples[index * 3 * rate:(index + 1) * 3 * rate]
            self.assertGreater(float(np.max(np.abs(turn[:, index % 2]))), .05)
            self.assertTrue(np.all(turn[:, 1 - index % 2] == 0))


if __name__ == '__main__':
    unittest.main()
