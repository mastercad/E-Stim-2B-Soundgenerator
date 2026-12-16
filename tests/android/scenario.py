"""Run on the actual Android app process in the emulator test APK."""

from time import monotonic
import wave

from application import EStimSoundGeneratorApp
from kivy.clock import Clock
from kivy.core.window import Window
from kivymd.uix.dialog import MDDialog
from kivymd.uix.textfield import MDTextField

from core.session import SessionLibrary
from ui.screens.home_screen import MenuCard


class AndroidScenario(EStimSoundGeneratorApp):
    def on_start(self):
        super().on_start()
        self.steps = self.exercise_app()
        Clock.schedule_once(self.advance, 1)

    def advance(self, _dt):
        try:
            delay = next(self.steps)
        except StopIteration:
            print("ESTIM_E2E_PASS", flush=True)
        else:
            Clock.schedule_once(self.advance, delay)

    def exercise_app(self):
        home = self.sm.get_screen("home")
        cards = {card.screen_name: card for card in home.walk(restrict=True) if isinstance(card, MenuCard)}
        assert len(cards) == 6, "The home grid must expose all six pages"
        for name in cards:
            if name == "generator":
                tile = cards[name]
                deadline = monotonic() + 30
                while tile.width < Window.width / 3 and monotonic() < deadline:
                    yield 0.15
                assert tile.width >= Window.width / 3, "The home grid did not reach its final width"
                x, y = tile.to_window(*tile.center)
                print(f"ESTIM_E2E_WAITING_FOR_TAP {round(x)} {round(Window.height - y)}", flush=True)
                deadline = monotonic() + 15
                while self.sm.current == "home" and monotonic() < deadline:
                    yield 0.15
            else:
                cards[name].dispatch("on_release")
            yield 0.25
            assert self.sm.current == name and self.sm.current_screen.children, name
            print(f"ESTIM_E2E_SCREEN {name}", flush=True)
            if name == "generator":
                # Let Android deliver the hardware/synthetic back action to the app.
                print("ESTIM_E2E_WAITING_FOR_BACK", flush=True)
                deadline = monotonic() + 15
                while self.sm.current != "home" and monotonic() < deadline:
                    yield 0.15
                assert self.sm.current == "home", "Android back did not return to home"
            else:
                self.navigate_back()
                if self.sm.current != "home":
                    self.sm.current = "home"
            yield 0.15

        builder = self.sm.get_screen("session_builder")
        cards["session_builder"].dispatch("on_release")
        yield 0.25
        assert self.sm.current_screen is builder
        builder._add_segment()
        assert len(builder._session.segments) == 1
        segment = builder._session.segments[0]
        builder._edit_segment(segment)
        yield 0.4
        editor = next(widget for widget in Window.children if isinstance(widget, MDDialog))
        name_field = next(widget for widget in editor.walk(restrict=True)
                          if isinstance(widget, MDTextField) and widget.text == segment.name)
        name_field.text = "Android E2E Segment"
        editor.buttons[1].dispatch("on_release")
        yield 0.25
        assert editor not in Window.children and segment.name == "Android E2E Segment"
        self.navigate_back()
        yield 0.25

        generator = self.sm.get_screen("generator")
        cards["generator"].dispatch("on_release")
        yield 0.25
        assert self.sm.current_screen is generator
        generator._play_btn.dispatch("on_release")
        yield 1
        assert generator._engine.is_playing and not generator._engine.audio_fault, generator._audio_status.text
        generator._play_btn.dispatch("on_release")
        assert not generator._engine.is_playing
        self.navigate_back()
        yield 0.25

        auto_generator = self.sm.get_screen("auto_generator")
        cards["auto_generator"].dispatch("on_release")
        yield 0.25
        assert self.sm.current_screen is auto_generator
        auto_generator._config.total_duration = 5
        auto_generator._gen_btn.dispatch("on_release")
        assert auto_generator._last_session.segments
        auto_generator._export_wav()
        yield 0.3
        dialog = next(widget for widget in Window.children if isinstance(widget, MDDialog))
        next(widget for widget in dialog.walk(restrict=True) if isinstance(widget, MDTextField)).text = "Android E2E"
        dialog.buttons[1].dispatch("on_release")
        deadline = monotonic() + 20
        while dialog in Window.children and monotonic() < deadline:
            yield 0.15
        assert dialog not in Window.children, "The WAV export dialog did not close"
        library = SessionLibrary()
        saved, = [info for info in library.list_wav_files() if info["name"] == "Android E2E"]
        with wave.open(str(saved["filepath"]), "rb") as wav:
            assert wav.getnchannels() == 2 and wav.getsampwidth() == 2
            assert wav.getnframes() > 0 and any(wav.readframes(wav.getnframes()))

        self.navigate_back()
        yield 0.25
        library_screen = self.sm.get_screen("library")
        cards["library"].dispatch("on_release")
        yield 0.25
        assert self.sm.current_screen is library_screen
        library_screen._play_session(saved)
        deadline = monotonic() + 10
        player = self.sm.get_screen("player")
        while not player._engine.is_playing and monotonic() < deadline:
            yield 0.1
        assert self.sm.current == "player" and player._engine.is_playing, player._audio_status.text
        assert not player._engine.audio_fault, player._engine.audio_fault
        player._stop()
        assert not player._engine.is_playing


if __name__ == "__main__":
    AndroidScenario().run()
