import random
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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
from core.waveforms import WaveformType


# Keep the digital tests independent of PortAudio and installed audio devices.
with patch.dict('sys.modules', {'sounddevice': None}):
    from core import audio_engine


class SessionAudioTests(unittest.TestCase):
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

    def test_android_underrun_is_detected_before_writing_another_signal_block(self):
        backend = AndroidAudioStream.__new__(AndroidAudioStream)
        backend.blocksize = 32
        backend.channels = 2
        backend._running = True
        backend._aborting = False
        backend._underruns = 0
        calls = []
        backend.callback = lambda out, *_: out.fill(.5)
        backend.on_error = lambda message: calls.append(message)
        backend._track = SimpleNamespace(
            getUnderrunCount=lambda: 1,
            write=lambda *_: self.fail("Audio was submitted after an underrun"),
            pause=lambda: calls.append("pause"),
            flush=lambda: calls.append("flush"),
        )
        backend._audio_loop()
        self.assertFalse(backend._running)
        self.assertIn("Pufferaussetzer", calls[0])
        self.assertEqual(calls[1:], ["pause", "flush"])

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

    def test_android_stop_waits_until_queued_samples_have_played(self):
        backend = AndroidAudioStream.__new__(AndroidAudioStream)
        backend.channels = 2
        backend.samplerate = 8000
        backend._buffer_size = 512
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
        with patch.object(android_audio, "sleep") as wait:
            backend.stop()
        wait.assert_called_once()
        self.assertEqual(calls, ["stop"])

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
        modes = {segment.modulation_a.mod_type for segment in restored.segments}
        self.assertIn(ModulationType.GROUPED, modes)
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
