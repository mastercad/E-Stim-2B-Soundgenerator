import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
