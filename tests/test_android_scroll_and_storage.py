import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core.session import Session, SessionLibrary


class AndroidStorageTests(unittest.TestCase):
    def test_sessions_and_wavs_survive_replacement_of_the_android_payload(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"ANDROID_PRIVATE": directory}
        ):
            root = Path(directory)
            payload = root / "app"
            payload.mkdir()
            library = SessionLibrary()
            library.save_session(Session(name="Gespeichert"), "saved.json")
            persistent = root / "sessions"
            (persistent / "saved.wav").write_bytes(b"existing WAV")

            shutil.rmtree(payload)
            payload.mkdir()
            library = SessionLibrary()
            self.assertEqual(Path(library.sessions_dir), persistent)
            self.assertEqual([item["name"] for item in library.list_sessions()], ["Gespeichert"])
            self.assertEqual((persistent / "saved.wav").read_bytes(), b"existing WAV")
            self.assertEqual([item["filename"] for item in library.list_wav_files()], ["saved.wav"])


class AndroidScrollTests(unittest.TestCase):
    def test_builder_stop_preserves_segment_and_delete_requires_confirmation(self):
        from kivy.core.window import Window
        from kivy.uix.screenmanager import ScreenManager
        from kivymd.app import MDApp
        from kivymd.uix.dialog import MDDialog

        from core import audio_engine
        from core.patterns import PatternSegment
        from ui.screens.session_builder_screen import SessionBuilderScreen

        app = MDApp()
        self.addCleanup(app.stop)
        manager = ScreenManager()
        builder = SessionBuilderScreen(stream_factory=Mock(return_value=Mock(abort_on_stop=False)))
        manager.add_widget(builder)
        segment = PatternSegment(duration=1)
        session = Session(segments=[segment])
        builder.load_session(session)
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            app, "stop_other_audio", create=True
        ), patch.object(builder._engine, "_drain_output", return_value=True):
            builder._preview_btn.dispatch("on_release")
            self.assertTrue(builder._engine.is_playing)
            builder._stopPreviewButton.dispatch("on_release")
        self.assertTrue(builder._engine.is_stopped)
        self.assertEqual(session.segments, [segment])

        confirmation = builder._confirmDeleteSegment(segment.id)
        self.addCleanup(confirmation.dismiss, animation=False)
        self.assertIsInstance(confirmation, MDDialog)
        self.assertIn(confirmation, Window.children)
        self.assertEqual(session.segments, [segment])
        confirmation.buttons[0].dispatch("on_release")
        self.assertEqual(session.segments, [segment])

    def test_frequency_drag_starts_at_the_current_value(self):
        from kivy.input.motionevent import MotionEvent
        from kivymd.app import MDApp
        from ui.widgets.slider_scrollview import FrequencySlider

        class Touch(MotionEvent):
            def depack(self, args):
                self.sx, self.sy = args
                self.profile = ["pos"]
                super().depack(args)

        app = MDApp()
        self.addCleanup(app.stop)
        slider = FrequencySlider(min=0, max=1000, value=200, pos=(0, 0), size=(260, 40))
        touch = Touch("test", 0, (.5, .5), is_touch=True)
        touch.scale_for_screen(260, 40)
        self.assertTrue(slider.on_touch_down(touch))
        self.assertEqual(slider.value, 200)
        touch.move((.6, .5))
        touch.scale_for_screen(260, 40)
        touch.grab_current = slider
        self.assertTrue(slider.on_touch_move(touch))
        self.assertAlmostEqual(slider.value, 200 + 259 * .1 * 1000 / (260 - 2 * slider.padding))
        self.assertTrue(slider.on_touch_up(touch))

    def test_segment_editor_slider_changes_playback_and_cancel_keeps_original(self):
        import numpy as np
        from kivy.core.window import Window
        from kivy.uix.screenmanager import ScreenManager
        from kivymd.app import MDApp
        from kivymd.uix.dialog import MDDialog

        from core import audio_engine
        from core.android_audio import BUFFERED_AUDIO_TRACK
        from core.modulation import ModulationType
        from core.patterns import PatternSegment
        from ui.screens.session_builder_screen import SessionBuilderScreen

        app = MDApp()
        self.addCleanup(app.stop)
        manager = ScreenManager()
        stream = Mock(abort_on_stop=False)
        factory = Mock(return_value=stream)
        builder = SessionBuilderScreen(stream_factory=factory)
        manager.add_widget(builder)
        segment = PatternSegment(duration=3)
        original_amplitude = segment.channel_a.amplitude
        builder.load_session(Session(segments=[segment]))
        builder._edit_segment(segment)
        dialog = next(widget for widget in Window.children if isinstance(widget, MDDialog))
        self.addCleanup(dialog.dismiss, animation=False)
        form = dialog.content_cls
        play = form.playButton
        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            app, "stop_other_audio", create=True
        ):
            play.dispatch("on_release")
        self.assertTrue(builder._engine.is_playing)
        callback = factory.call_args.kwargs["callback"]
        form.tabs["a"].dispatch("on_release")
        sweepA = form.channels["a"].frequencySweep
        sweepA.buttons[-1].dispatch("on_release")
        self.assertIsNone(sweepA.limits())
        sweepA.first.text = "2200"
        sweepA.endpoint.text = "2400"
        self.assertEqual(sweepA.limits(), (2400, 2200))
        sweepA.first.text = "222"
        sweepA.endpoint.text = "400"
        self.assertEqual(sweepA.summary.text, "400 Hz → 222 Hz")
        form.channels["a"].modeButtons[ModulationType.RAMP_UP].dispatch("on_release")
        form.tabs["b"].dispatch("on_release")
        sweepB = form.channels["b"].frequencySweep
        sweepB.buttons[1].dispatch("on_release")
        sweepB.endpoint.text = "70"
        form.channels["b"].modeButtons[ModulationType.RAMP_DOWN].dispatch("on_release")
        self.assertIs(form.channels["b"].parent, form.viewport)
        self.assertIsNone(form.channels["a"].parent)
        self.assertEqual(builder._engine.live_params.mod_type_a, ModulationType.RAMP_UP)
        self.assertEqual(builder._engine.live_params.mod_type_b, ModulationType.RAMP_DOWN)
        self.assertEqual(builder._engine.live_params.frequency_a, 400)
        self.assertEqual(builder._engine.live_params.endFrequencyA, 222)
        self.assertEqual(builder._engine.live_params.frequency_b, 70)
        self.assertEqual(builder._engine.live_params.endFrequencyB, 80)
        draft = form.read()
        self.assertEqual(draft.modulation_a.mod_type, ModulationType.RAMP_UP)
        self.assertEqual(draft.modulation_b.mod_type, ModulationType.RAMP_DOWN)
        self.assertEqual(draft.modulation_a.rate, 1 / segment.duration)
        self.assertEqual(segment.modulation_a.mod_type, ModulationType.NONE)
        self.assertIsNone(segment.channel_a.end_frequency)
        self.assertIsNone(segment.channel_b.end_frequency)
        form.channels["a"].rampDuration.text = ".5"
        form.channels["b"].rampDuration.text = ".5"
        form.channels["a"].rampDepth.text = "50"
        form.channels["b"].rampDepth.text = "50"
        self.assertIn("35 % → 70 %", form.channels["a"].levels.text)
        self.assertIn("70 % → 35 %", form.channels["b"].levels.text)
        output = np.empty((2048, 2), dtype=np.float32)
        for _ in range(4):
            callback(output, len(output), BUFFERED_AUDIO_TRACK, None)
        early = np.max(np.abs(output), axis=0)
        for _ in range(5):
            callback(output, len(output), BUFFERED_AUDIO_TRACK, None)
        late = np.max(np.abs(output), axis=0)
        self.assertGreater(late[0] - early[0], .08)
        self.assertGreater(early[1] - late[1], .08)

        form.tabs["a"].dispatch("on_release")
        sweepA.buttons[0].dispatch("on_release")
        self.assertIsNone(builder._engine.live_params.endFrequencyA)
        self.assertEqual(sweepA.summary.text, "222 Hz")
        form.channels["a"].modeButtons[ModulationType.NONE].dispatch("on_release")
        self.assertIn("70 % → 70 %", form.channels["a"].levels.text)
        callback(output, len(output), BUFFERED_AUDIO_TRACK, None)
        np.testing.assert_allclose(np.max(np.abs(output[256:, 0].reshape(7, 256)), axis=1), .56, atol=.006)
        form.channels["a"].amplitude.value = 0
        callback(output, len(output), BUFFERED_AUDIO_TRACK, None)
        self.assertTrue(np.any(output[:, 1]))
        np.testing.assert_array_equal(output[builder._engine.CROSSFADE_SAMPLES:, 0], 0)
        self.assertEqual(segment.channel_a.amplitude, original_amplitude)

        def finish_fade(_timeout):
            callback(output, len(output), BUFFERED_AUDIO_TRACK, None)
            return builder._engine._output_silent.is_set()

        with patch.object(builder._engine._output_silent, "wait", side_effect=finish_fade):
            dialog.buttons[0].dispatch("on_release")
        self.assertTrue(builder._engine.is_stopped)
        self.assertEqual(segment.channel_a.amplitude, original_amplitude)

    def test_slow_vertical_drag_over_slider_or_button_never_reaches_the_control(self):
        from kivy.clock import Clock
        from kivy.input.motionevent import MotionEvent
        from kivy.uix.floatlayout import FloatLayout
        from kivymd.app import MDApp
        from kivymd.uix.button import MDFlatButton
        from kivymd.uix.slider import MDSlider

        from ui.widgets.slider_scrollview import SliderFriendlyScrollView

        class Touch(MotionEvent):
            def depack(self, args):
                self.sx, self.sy = args
                self.profile = ["pos"]
                super().depack(args)

        app = MDApp()
        self.addCleanup(app.stop)

        def place(control):
            scroll = SliderFriendlyScrollView(size=(300, 240))
            content = FloatLayout(size_hint=(None, None), size=(300, 600))
            scroll.add_widget(content)
            control.size_hint = None, None
            control.size = 220, 40
            control.pos = 20, 450
            content.add_widget(control)
            Clock.tick()
            scroll.update_from_scroll()
            return scroll

        with patch("ui.widgets.slider_scrollview.platform", "android"):
            for kind, params in ((MDSlider, {"value": 40}), (MDFlatButton, {"text": "Wellenform"})):
                with self.subTest(control=kind.__name__):
                    control = kind(**params)
                    scroll = place(control)
                    x, y = control.to_window(*control.center)
                    touch = Touch("test", 0, (x / 299, y / 239), is_touch=True)
                    touch.scale_for_screen(300, 240)
                    with patch.object(scroll, "simulate_touch_down", wraps=scroll.simulate_touch_down) as dispatch:
                        self.assertTrue(scroll.on_touch_down(touch))
                        touch.dispatch_done()
                        scroll._change_touch_mode(0)
                        touch.move((x / 299, (y - 35) / 239))
                        touch.scale_for_screen(300, 240)
                        touch.grab_current = scroll
                        scroll.on_touch_move(touch)
                        self.assertEqual(touch.ud[scroll._get_uid()]["mode"], "scroll")
                        scroll.on_touch_up(touch)
                        dispatch.assert_not_called()
                    if isinstance(control, MDSlider):
                        self.assertEqual(control.value, 40)

                        slider = kind(**params)
                        tap_scroll = place(slider)
                        sx, sy = slider.to_window(slider.right - 20, slider.center_y)
                        tap = Touch("test", 3, (sx / 299, sy / 239), is_touch=True)
                        tap.scale_for_screen(300, 240)
                        self.assertTrue(tap_scroll.on_touch_down(tap))
                        with patch.object(tap_scroll, "simulate_touch_down", wraps=tap_scroll.simulate_touch_down) as dispatch:
                            second = Touch("test", 4, (sx / 299, sy / 239), is_touch=True)
                            second.scale_for_screen(300, 240)
                            self.assertTrue(tap_scroll.on_touch_down(second))
                            tap_scroll.on_touch_up(second)
                            tap_scroll.on_touch_up(tap)
                            dispatch.assert_not_called()
                        self.assertEqual(slider.value, 40)

                    control = kind(**params)
                    scroll = place(control)
                    x, y = control.to_window(*control.center)
                    touch = Touch("test", 1, (x / 299, y / 239), is_touch=True)
                    touch.scale_for_screen(300, 240)
                    self.assertTrue(scroll.on_touch_down(touch))
                    touch.dispatch_done()
                    if isinstance(control, MDSlider):
                        touch.move(((x + 36) / 299, y / 239))
                        touch.scale_for_screen(300, 240)
                        touch.grab_current = scroll
                        scroll.on_touch_move(touch)
                        self.assertTrue(any(ref() is control for ref in touch.grab_list))
                        self.assertGreater(control.value, 40)
                    else:
                        with patch.object(scroll, "simulate_touch_down", wraps=scroll.simulate_touch_down) as dispatch:
                            scroll.on_touch_up(touch)
                            dispatch.assert_called_once_with(touch)

            control = MDFlatButton(text="Wellenform")
            scroll = place(control)
            x, y = control.to_window(*control.center)
            touch = Touch("test", 2, (x / 299, y / 239), is_touch=True)
            touch.scale_for_screen(300, 240)
            self.assertTrue(scroll.on_touch_down(touch))
            touch.dispatch_done()
            for dx in (36, 0):
                touch.move(((x + dx) / 299, y / 239))
                touch.scale_for_screen(300, 240)
                touch.grab_current = scroll
                scroll.on_touch_move(touch)
                touch.dispatch_done()
            with patch.object(scroll, "simulate_touch_down", wraps=scroll.simulate_touch_down) as dispatch:
                scroll.on_touch_up(touch)
                dispatch.assert_not_called()
