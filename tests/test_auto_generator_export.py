import tempfile
import unittest
import wave
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch


class AutoGeneratorExportTests(unittest.TestCase):
    def test_save_dialog_reuses_open_prompt_and_only_dismisses_after_success(self):
        from kivy.clock import Clock
        from kivy.core.window import Window
        from kivymd.app import MDApp
        from kivymd.uix.textfield import MDTextField

        from ui.widgets.save_dialog import ask_save_name

        app = MDApp()
        self.addCleanup(app.stop)
        write = Mock(side_effect=[OSError("Schreibfehler"), None])
        with patch("ui.widgets.save_dialog.Snackbar") as feedback:
            dialog = ask_save_name("Session speichern", "Mein Name", write)
            self.addCleanup(dialog.dismiss, animation=False)
            self.assertIs(ask_save_name("Session speichern", "Zweiter Dialog", Mock()), dialog)
            field = next(widget for widget in dialog.walk() if isinstance(widget, MDTextField))
            save = dialog.buttons[1]
            save.dispatch("on_release")
            deadline = monotonic() + 2
            while save.disabled and monotonic() < deadline:
                Clock.tick()
            self.assertIn(dialog, Window.children)
            self.assertEqual(field.text, "Mein Name")
            self.assertIn("Schreibfehler", dialog.content_cls.children[0].text)
            feedback.assert_not_called()
            save.dispatch("on_release")
            deadline = monotonic() + 2
            while dialog in Window.children and monotonic() < deadline:
                Clock.tick()
            self.assertNotIn(dialog, Window.children)
            feedback.return_value.open.assert_called_once_with()
            self.assertEqual(write.call_count, 2)

    def test_android_back_keeps_navigation_inside_the_app(self):
        from kivy.clock import Clock
        from kivy.uix.modalview import ModalView
        from kivy.uix.screenmanager import NoTransition, Screen, ScreenManager

        from main import EStimSoundGeneratorApp
        from ui.screens.player_screen import PlayerScreen

        app = EStimSoundGeneratorApp()
        self.addCleanup(app._audio_output.close)
        app.nav_drawer = Mock(status="closed")
        app.sm = ScreenManager(transition=NoTransition())
        pages = ("generator", "session_builder", "auto_generator", "library", "settings")
        for name in ("home", *pages):
            app.sm.add_widget(Screen(name=name))
        player = PlayerScreen()
        app.sm.add_widget(player)

        for name in pages:
            app.sm.current = name
            self.assertTrue(app._on_android_keyboard(None, 27))
            self.assertEqual(app.sm.current, "home")

        app.sm.current = "auto_generator"
        dialog = ModalView(auto_dismiss=False)
        with patch("main.Window", SimpleNamespace(children=[dialog])), patch.object(dialog, "dismiss") as dismiss:
            app.navigate_back()
            dismiss.assert_not_called()
            dialog.auto_dismiss = True
            app.navigate_back()
            dismiss.assert_called_once()
            self.assertEqual(app.sm.current, "auto_generator")

        app.sm.current = "player"
        Clock.tick()
        self.assertTrue(player._built)
        app.navigate_back()
        self.assertEqual(app.sm.current, "auto_generator")
        app.nav_drawer.status = "opened"
        app.navigate_back()
        app.nav_drawer.set_state.assert_called_once_with("close")
        self.assertEqual(app.sm.current, "auto_generator")

    def test_android_back_on_home_requires_exit_confirmation(self):
        from kivy.core.window import Window
        from kivy.uix.modalview import ModalView

        from main import EStimSoundGeneratorApp

        app = EStimSoundGeneratorApp()
        self.addCleanup(app._audio_output.close)
        app.sm = SimpleNamespace(current="home")
        app.nav_drawer = SimpleNamespace(status="closed")
        with patch.object(app, "stop") as stop:
            self.assertTrue(app._on_android_keyboard(None, 27))
            dialog = next(widget for widget in Window.children if isinstance(widget, ModalView))
            self.addCleanup(dialog.dismiss, animation=False)
            self.assertTrue(app._on_android_keyboard(None, 27))
            dialog._handle_keyboard(Window, 27)
            self.assertIn(dialog, Window.children)
            stop.assert_not_called()

            with patch.object(dialog, "dismiss", wraps=lambda: ModalView.dismiss(dialog, animation=False)):
                dialog.buttons[0].dispatch("on_release")
            self.assertNotIn(dialog, Window.children)
            stop.assert_not_called()

            app._on_android_keyboard(None, 27)
            dialog = next(widget for widget in Window.children if isinstance(widget, ModalView))
            self.addCleanup(dialog.dismiss, animation=False)
            dialog.buttons[1].dispatch("on_release")
            stop.assert_called_once()

    def test_android_back_delivered_by_both_paths_only_navigates_once(self):
        from main import EStimSoundGeneratorApp

        for first, duplicate, next_press in (
            ("system", "keyboard", "system"),
            ("system", "keyboard", "keyboard"),
            ("keyboard", "system", "keyboard"),
            ("keyboard", "system", "system"),
        ):
            with self.subTest(first=first, next_press=next_press):
                app = EStimSoundGeneratorApp()
                self.addCleanup(app._audio_output.close)
                app.nav_drawer = SimpleNamespace(status="closed")
                app.sm = SimpleNamespace(current="generator")
                back = {
                    "system": app._on_android_system_back,
                    "keyboard": lambda: app._on_android_keyboard(None, 27),
                }
                with patch("main.monotonic", side_effect=[1.0, 1.04, 1.15]), patch.object(
                    app, "_confirm_exit"
                ) as confirm:
                    back[first]()
                    back[duplicate]()
                    self.assertEqual(app.sm.current, "home")
                    confirm.assert_not_called()
                    back[next_press]()
                    confirm.assert_called_once_with()

    def test_grouped_android_back_callbacks_preserve_both_button_presses(self):
        from main import EStimSoundGeneratorApp

        app = EStimSoundGeneratorApp()
        self.addCleanup(app._audio_output.close)
        with patch("main.monotonic", side_effect=[1.0, 1.04, 1.10, 1.14]), patch.object(
            app, "navigate_back"
        ) as navigate:
            app._on_android_system_back()
            app._on_android_system_back()
            app._on_android_keyboard(None, 27)
            app._on_android_keyboard(None, 27)
            self.assertEqual(navigate.call_count, 2)

    def test_player_defers_autoplay_until_after_layout_and_cancels_on_stop(self):
        from kivy.clock import Clock
        from kivy.uix.screenmanager import NoTransition, ScreenManager
        from kivymd.app import MDApp

        from core.patterns import PatternSegment
        from core.session import Session
        from ui.screens.player_screen import PlayerScreen

        app = MDApp()
        self.addCleanup(app.stop)
        manager = ScreenManager(transition=NoTransition())
        player = PlayerScreen()
        manager.add_widget(player)
        session = Session(segments=[PatternSegment(duration=1)])
        self.addCleanup(player.dispatch, 'on_leave')

        with patch.object(player, '_toggle_play') as start:
            player.load_and_play(session)
            Clock.tick()
            start.assert_not_called()
            Clock.tick()
            start.assert_called_once_with()

            start.reset_mock()
            player.load_and_play(session)
            Clock.tick()
            player._stop()
            Clock.tick()
            start.assert_not_called()

    def test_auto_generator_plays_samples_without_leaving_its_screen(self):
        import numpy as np
        from kivy.uix.screenmanager import ScreenManager
        from kivymd.app import MDApp

        from core import audio_engine
        from core.android_audio import BUFFERED_AUDIO_TRACK
        from core.session import Session
        from core.session_generator import SessionStyle
        from core.session_render import SessionRenderer
        from ui.screens.auto_generator_screen import AutoGeneratorScreen

        app = MDApp()
        self.addCleanup(app.stop)
        manager = ScreenManager()
        stream = Mock(abort_on_stop=False)
        factory = Mock(return_value=stream)
        screen = AutoGeneratorScreen(stream_factory=factory)
        manager.add_widget(screen)
        screen._config.total_duration = 5
        screen._config.style = SessionStyle.TEASING
        screen._generate()
        stored = Session.from_dict(screen._last_session.to_dict())
        self.assertIsNotNone(SessionRenderer(stored, stored.sample_rate).level_ceiling)
        output = np.empty((2048, 2), dtype=np.float32)

        with patch.object(audio_engine, "HAS_AUDIO", True), patch.object(
            app, "stop_other_audio", create=True
        ):
            screen._play_btn.dispatch("on_release")
        self.addCleanup(screen._stop_playback)
        callback = factory.call_args.kwargs["callback"]
        for _ in range(10):
            callback(output, len(output), BUFFERED_AUDIO_TRACK, None)
            if np.any(output):
                break
        self.assertIs(manager.current_screen, screen)
        self.assertTrue(screen._engine.is_playing)
        self.assertIsNone(screen._engine.audio_fault)
        self.assertTrue(np.any(output))

        def finish_fade(_timeout):
            callback(output, len(output), BUFFERED_AUDIO_TRACK, None)
            return screen._engine._output_silent.is_set()

        with patch.object(screen._engine._output_silent, "wait", side_effect=finish_fade):
            screen._play_btn.dispatch("on_release")
        self.assertTrue(screen._engine.is_stopped)
        self.assertIsNone(screen._engine.audio_fault)

    def test_generated_session_exports_named_stereo_wav_to_library(self):
        from kivy.clock import Clock
        from kivy.core.window import Window
        from kivy.metrics import dp
        from kivymd.app import MDApp
        from kivymd.uix.dialog import MDDialog
        from kivymd.uix.textfield import MDTextField

        from core.session import SessionLibrary
        from ui.screens import auto_generator_screen

        app = MDApp()
        self.addCleanup(app.stop)
        with tempfile.TemporaryDirectory() as directory:
            library = SessionLibrary(directory)
            with patch.object(auto_generator_screen, 'SessionLibrary', return_value=library):
                screen = auto_generator_screen.AutoGeneratorScreen(size=(dp(320), dp(700)))
            screen.dispatch('on_enter')
            actions = screen._gen_btn.parent
            Clock.tick()
            Clock.tick_draw()
            self.assertEqual(actions.width, dp(320))
            for button in (screen._gen_btn, screen._save_btn, screen._play_btn):
                self.assertGreaterEqual(button.x, actions.x)
                self.assertLessEqual(button.right, actions.right)
            screen._config.total_duration = 5
            screen._gen_btn.dispatch('on_release')
            export = next(widget for widget in screen._result_card.children
                          if getattr(widget, 'text', None) == "WAV exportieren")
            export.dispatch('on_release')

            dialog = next(widget for widget in Window.children if isinstance(widget, MDDialog))
            self.addCleanup(dialog.dismiss, animation=False)
            field = next(widget for widget in dialog.walk() if isinstance(widget, MDTextField))
            field.text = "Automatischer Export"
            save = next(button for button in dialog.buttons if button.text == "Speichern")
            save.dispatch('on_release')

            deadline = monotonic() + 10
            while dialog in Window.children and monotonic() < deadline:
                Clock.tick()

            info, = library.list_wav_files()
            self.assertEqual(info["name"], "Automatischer Export")
            self.assertEqual(library.list_sessions(), [])
            with wave.open(str(Path(info["filepath"])), "rb") as wav:
                self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()),
                                 (2, 2, screen._last_session.sample_rate))
                self.assertGreater(wav.getnframes(), 0)
                self.assertTrue(any(wav.readframes(wav.getnframes())))
            self.assertNotIn(dialog, Window.children)
            self.assertFalse(any(isinstance(widget, MDDialog) for widget in Window.children))
