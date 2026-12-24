"""Run on the actual Android app process in the emulator test APK."""

from time import monotonic
import wave
import numpy as np

from application import EStimSoundGeneratorApp
from kivy.clock import Clock
from kivy.core.window import Window
from kivymd.uix.dialog import MDDialog
from kivymd.uix.menu import MDDropdownMenu
from kivymd.uix.textfield import MDTextField

from core.modulation import ModulationType
from core.session import SessionLibrary
from ui.i18n import tr
from ui.signal_labels import modulation_name, waveform_name
from core.waveforms import WaveformType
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
        from jnius import autoclass

        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        installed = activity.getPackageManager().getPackageInfo(activity.getPackageName(), 0).versionName
        self._toggle_nav()
        yield 0.4
        assert self.nav_drawer.status == "opened"
        assert any(getattr(widget, "text", "") == f"Sound Generator v{installed}"
                   for widget in self.nav_drawer.walk(restrict=True)), installed
        self._toggle_nav()
        yield 0.4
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
            if name == "settings":
                assert any(f"E-Stim 2B Sound Generator {installed}" in getattr(widget, "text", "")
                           for widget in self.sm.current_screen.walk(restrict=True))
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
        builder._preview_btn.dispatch("on_release")
        yield .7
        assert builder._engine.is_playing, builder._preview_status.text
        builder._stopPreviewButton.dispatch("on_release")
        assert builder._engine.is_stopped and builder._session.segments == [segment]
        builder._edit_segment(segment)
        yield 0.4
        editor = next(widget for widget in Window.children if isinstance(widget, MDDialog))
        form = editor.content_cls
        channelA = form.channels["a"]
        channelA.frequencySweep.buttons[-1].dispatch("on_release")
        channelA.frequencySweep.first.text = "222"
        channelA.frequencySweep.endpoint.text = "400"
        assert channelA.frequencySweep.summary.text == "400 Hz → 222 Hz"
        channelA.modulationButton.dispatch("on_release")
        yield 0.3
        modulationMenu = next(widget for widget in Window.children if isinstance(widget, MDDropdownMenu))
        tremolo = next(item for item in modulationMenu.items if item["text"] == modulation_name(ModulationType.TREMOLO))
        tremolo["on_release"]()
        channelA.modulationRate.text = "3.5"
        channelA.modulationDepth.text = "65"
        channelA.modeButtons[ModulationType.RAMP_UP].dispatch("on_release")
        form.tabs["b"].dispatch("on_release")
        form.channels["b"].modeButtons[ModulationType.RAMP_DOWN].dispatch("on_release")
        form.playButton.dispatch("on_release")
        yield 1
        assert builder._engine.is_playing and not builder._engine.audio_fault, builder._preview_status.text
        channelA.modulationRate.text = "4.5"
        assert builder._engine.live_params.baseModulationA.rate == 4.5
        original_amplitude = segment.channel_a.amplitude
        form.channels["a"].amplitude.value = 0
        yield .3
        output = builder._engine.output_preview
        assert output is not None and not output[:, 0].any() and output[:, 1].any()
        assert segment.channel_a.amplitude == original_amplitude
        form.tabs["segment"].dispatch("on_release")
        form.nameField.text = "Android E2E Segment"
        editor.buttons[1].dispatch("on_release")
        yield 0.25
        assert editor not in Window.children and segment.name == "Android E2E Segment"
        assert builder._engine.is_stopped and not builder._engine.audio_fault
        assert segment.channel_a.amplitude == 0
        assert (segment.channel_a.frequency, segment.channel_a.end_frequency) == (400, 222)
        assert segment.modulation_a.mod_type is ModulationType.RAMP_UP
        assert segment.modulation_b.mod_type is ModulationType.RAMP_DOWN
        assert segment.baseModulationA.mod_type is ModulationType.TREMOLO
        assert segment.baseModulationA.rate == 4.5 and segment.baseModulationA.depth == .65
        self.navigate_back()
        yield 0.25

        generator = self.sm.get_screen("generator")
        cards["generator"].dispatch("on_release")
        yield 0.25
        assert self.sm.current_screen is generator
        generator._link_switch.active = False
        generator._freq_slider_a.value = 345
        generator._amp_slider_a.value = 31
        generator._amp_slider_b.value = 0
        generator._dur_slider.value = 1
        generator._wf_btn_a.dispatch("on_release")
        yield .2
        menu = generator._wf_menu_a
        square = next(item for item in menu.items if item["text"] == waveform_name(WaveformType.SQUARE))
        square["on_release"]()
        assert menu not in Window.children
        x, y = generator._play_btn.to_window(*generator._play_btn.center)
        print(f"ESTIM_E2E_WAITING_FOR_GENERATOR_TAP {round(x)} {round(Window.height - y)}", flush=True)
        deadline = monotonic() + 15
        while (generator._engine is None or not generator._engine.is_playing) and monotonic() < deadline:
            yield .15
        assert generator._engine is not None and generator._engine.is_playing, generator._audio_status.text
        generator._play_btn.dispatch("on_release")
        assert generator._engine.is_playing, "A second Play event stopped the already running preview"
        deadline = monotonic() + 8
        while generator._engine.position < 1.5 and generator._engine.is_playing and monotonic() < deadline:
            yield .15
        assert generator._engine.position >= 1.5, "Manual preview ended at the WAV duration"
        assert generator._engine.is_playing and not generator._engine.audio_fault, generator._audio_status.text
        output = generator._engine.output_preview
        assert output is not None and not output[:, 1].any()
        assert .30 < np.max(np.abs(output[:, 0])) < .32
        assert np.min(np.abs(output[:, 0])) > .3
        rising = np.flatnonzero((output[:-1, 0] <= 0) & (output[1:, 0] > 0))
        assert abs(generator._engine.sample_rate / np.mean(np.diff(rising)) - 345) < 3

        generator._freq_slider_a.value = 197
        yield .5
        output = generator._engine.output_preview
        rising = np.flatnonzero((output[:-1, 0] <= 0) & (output[1:, 0] > 0))
        assert abs(generator._engine.sample_rate / np.mean(np.diff(rising)) - 197) < 3

        generator._mdepth_slider_a.value = 50
        generator._mod_btn_a.dispatch("on_release")
        yield .2
        rampMenu = generator._mod_menu_a
        rampUp = next(item for item in rampMenu.items if item["text"] == modulation_name(ModulationType.RAMP_UP))
        rampUp["on_release"]()
        generator._mrate_slider_a.value = 15
        assert generator._mrate_label_a.text.startswith(("1.50", "1,50"))
        assert "15" in generator._rampLevelsA.text and "31" in generator._rampLevelsA.text
        yield .35
        initial = np.max(np.abs(generator._engine.output_preview[:, 0]))
        yield 1.65
        final = np.max(np.abs(generator._engine.output_preview[:, 0]))
        assert .14 < initial < .26 and .30 < final < .32, (initial, final)
        generator._mod_btn_a.dispatch("on_release")
        yield .2
        rampDown = next(item for item in rampMenu.items if item["text"] == modulation_name(ModulationType.RAMP_DOWN))
        rampDown["on_release"]()
        yield .35
        initial = np.max(np.abs(generator._engine.output_preview[:, 0]))
        yield 1.65
        final = np.max(np.abs(generator._engine.output_preview[:, 0]))
        assert .22 < initial < .32 and .15 < final < .16, (initial, final)

        sweep = generator._frequencySweepA
        sweep.buttons[-1].dispatch("on_release")
        assert sweep.limits() is None
        sweep.first.text = "222"
        sweep.endpoint.text = "400"
        assert sweep.summary.text == "400 Hz → 222 Hz"
        yield .4
        output = generator._engine.output_preview
        crossings = np.flatnonzero((output[:-1, 0] <= 0) & (output[1:, 0] > 0))
        earlyFrequency = generator._engine.sample_rate / np.mean(np.diff(crossings))
        yield 1.1
        output = generator._engine.output_preview
        crossings = np.flatnonzero((output[:-1, 0] <= 0) & (output[1:, 0] > 0))
        finalFrequency = generator._engine.sample_rate / np.mean(np.diff(crossings))
        assert earlyFrequency > finalFrequency + 35 and abs(finalFrequency - 222) < 3, (earlyFrequency, finalFrequency)

        generator._stopButton.dispatch("on_release")
        assert generator._engine.is_stopped
        generator._play_btn.dispatch("on_release")
        yield .5
        print("ESTIM_E2E_WAITING_FOR_BACKGROUND", flush=True)
        deadline = monotonic() + 15
        while generator._engine.is_playing and monotonic() < deadline:
            yield .15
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
        auto_generator._play_btn.dispatch("on_release")
        yield 1
        assert self.sm.current_screen is auto_generator
        assert auto_generator._engine.is_playing and not auto_generator._engine.audio_fault
        auto_generator._play_btn.dispatch("on_release")
        assert auto_generator._engine.is_stopped and not auto_generator._engine.audio_fault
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
        player._play_btn.dispatch("on_release")
        assert player._engine.is_paused, player._audio_status.text
        position = player._engine.position
        yield .3
        assert player._engine.position == position
        player._play_btn.dispatch("on_release")
        assert player._engine.is_playing and player._engine.position >= position
        player._stop()
        assert not player._engine.is_playing


if __name__ == "__main__":
    AndroidScenario().run()
