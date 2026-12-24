"""Segment editor with independent channel panels and persistent preview controls."""

from copy import deepcopy
from math import isfinite
from sys import maxsize

from kivy.metrics import dp
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.button import MDFlatButton, MDIconButton, MDRaisedButton
from kivymd.uix.label import MDLabel
from kivymd.uix.menu import MDDropdownMenu
from kivymd.uix.slider import MDSlider
from kivymd.uix.textfield import MDTextField

from core.modulation import ModulationParams, ModulationType, rampModulations
from core.patterns import TransitionType
from core.waveforms import WaveformType
from ui.i18n import tr
from ui.signal_labels import levelRampLabel, modulation_name, waveform_name
from ui.widgets.frequencySweep import FrequencySweep
from ui.widgets.slider_scrollview import FrequencySlider, SliderFriendlyScrollView


transitionNames = {
    TransitionType.INSTANT: "Direkt",
    TransitionType.CROSSFADE: "Überblenden",
    TransitionType.FADE_OUT_IN: "Aus- und einblenden",
}
_accent = (.13, .39, .68, 1)
_muted = (.20, .22, .28, 1)
_white = (1, 1, 1, 1)


def _panel():
    return MDBoxLayout(orientation="vertical", adaptive_height=True, spacing=dp(8),
                       padding=[dp(4), dp(6), dp(4), dp(10)])


def _textField(label, value):
    return MDTextField(text=str(value) if value is not None else "", hint_text=tr(label),
                       mode="rectangle", size_hint_y=None, height=dp(52))


def _number(field, minimum, maximum=float("inf"), *, optional=False):
    text = field.text.strip()
    if optional and not text:
        field.error = False
        return None
    try:
        value = float(text.replace(",", "."))
    except ValueError:
        value = float("nan")
    field.error = not (minimum <= value <= maximum and isfinite(value))
    return value


def _dropdown(choices, current, onSelect):
    button = MDFlatButton(text=choices[current], size_hint_x=1, theme_text_color="Custom",
                          text_color=_white, md_bg_color=_muted)

    def select(value):
        button.text = choices[value]
        menu.dismiss()
        onSelect(value)

    menu = MDDropdownMenu(
        caller=button, width_mult=4,
        items=[{"text": label, "viewclass": "OneLineListItem", "on_release": lambda value=key: select(value)}
               for key, label in choices.items()],
    )
    button.bind(on_release=lambda *_: menu.open())
    return button


def _adjustment(panel, title, slider, units):
    row = MDBoxLayout(size_hint_y=None, height=dp(22))
    row.add_widget(MDLabel(text=tr(title), font_style="Body2"))
    label = MDLabel(font_style="Body2", halign="right")
    row.add_widget(label)
    label.text = f"{slider.value:.0f}{units}"
    slider.bind(value=lambda _, value: setattr(label, "text", f"{value:.0f}{units}"))
    panel.add_widget(row)
    panel.add_widget(slider)


class ChannelPanel(MDBoxLayout):
    def __init__(self, channel, modulation, baseModulation, duration, onChange):
        super().__init__(orientation="vertical", adaptive_height=True, spacing=dp(6),
                         padding=[dp(4), dp(6), dp(4), dp(10)])
        self._onChange = onChange
        self._waveform = channel.waveform
        isRamp = modulation.mod_type in rampModulations
        self.mode = modulation.mod_type if isRamp else ModulationType.NONE
        self._baseModulation = baseModulation or (ModulationParams() if isRamp else modulation)
        self._modulationMode = self._baseModulation.mod_type
        shapes = {shape: waveform_name(shape) for shape in WaveformType}
        self.add_widget(MDLabel(text=tr("Wellenform"), font_style="Caption", size_hint_y=None, height=dp(18)))
        self.add_widget(_dropdown(shapes, self._waveform, self._selectWaveform))

        self.frequency = FrequencySlider(min=1, max=max(1000, channel.frequency), value=channel.frequency,
                                         hint=False, size_hint_y=None, height=dp(32))
        _adjustment(self, "Frequenz", self.frequency, " Hz")
        self.frequencySweep = FrequencySweep(self.frequency, channel.end_frequency, onChange)
        self.add_widget(self.frequencySweep)

        self.amplitude = MDSlider(min=0, max=100, value=channel.amplitude * 100,
                                  hint=False, size_hint_y=None, height=dp(32))
        _adjustment(self, "Pegel", self.amplitude, "%")
        self._dutyPanel = MDBoxLayout(orientation="vertical", size_hint_y=None)
        self.dutyCycle = MDSlider(min=0, max=100, value=channel.duty_cycle * 100,
                                 hint=False, size_hint_y=None, height=dp(32))
        _adjustment(self._dutyPanel, "Tastgrad", self.dutyCycle, "%")
        self.add_widget(self._dutyPanel)
        self._updateDutyCycle()

        self.add_widget(MDLabel(text=tr("Modulation"), font_style="Body2", size_hint_y=None, height=dp(24)))
        modulations = {mode: modulation_name(mode) for mode in ModulationType if mode not in rampModulations}
        self.modulationButton = _dropdown(modulations, self._modulationMode, self._selectModulation)
        self.add_widget(self.modulationButton)
        self._modulationRow = MDBoxLayout(size_hint_y=None, height=dp(55), spacing=dp(8))
        self.modulationRate = _textField("Rate (Hz)", self._baseModulation.rate)
        self.modulationDepth = _textField("Tiefe (%)", self._baseModulation.depth * 100)
        self._modulationRow.add_widget(self.modulationRate)
        self._modulationRow.add_widget(self.modulationDepth)
        self.add_widget(self._modulationRow)
        self._updateModulation()

        self.add_widget(MDLabel(text=tr("Pegelverlauf"), font_style="Body2", size_hint_y=None, height=dp(24)))

        choices = {
            ModulationType.NONE: tr("Konstant"),
            ModulationType.RAMP_UP: tr("Ansteigen"),
            ModulationType.RAMP_DOWN: tr("Abfallen"),
        }
        modes = MDBoxLayout(size_hint_y=None, height=dp(38), spacing=dp(4))
        self.modeButtons = {}
        for mode, label in choices.items():
            button = MDFlatButton(text=label, size_hint_x=1, padding=[dp(4), 0],
                                  font_size=dp(12), theme_text_color="Custom", text_color=_white,
                                  on_release=lambda _, selected=mode: self.selectMode(selected))
            self.modeButtons[mode] = button
            modes.add_widget(button)
        self.add_widget(modes)

        self._row = MDBoxLayout(size_hint_y=None, height=dp(55), spacing=dp(8))
        seconds = max(.1, 1 / modulation.rate) if isRamp and modulation.rate > 0 else max(.1, duration)
        self.rampDuration = _textField("Rampendauer (s)", f"{seconds:.8g}")
        self.rampDepth = _textField("Tiefe (%)", f"{modulation.depth * 100 if isRamp else 100:g}")
        self._row.add_widget(self.rampDuration)
        self._row.add_widget(self.rampDepth)

        self.levels = MDLabel(font_style="Caption", size_hint_y=None, height=dp(24))
        self.add_widget(self.levels)
        self._updateMode()
        self.amplitude.bind(value=self._updateRampLevels)
        self.rampDepth.bind(text=self._updateRampLevels)
        for slider in (self.amplitude, self.dutyCycle):
            slider.bind(value=onChange)
        for field in (self.modulationRate, self.modulationDepth, self.rampDuration, self.rampDepth):
            field.bind(text=onChange)

    def _selectWaveform(self, waveform):
        self._waveform = waveform
        self._updateDutyCycle()
        self._onChange()

    def _updateDutyCycle(self):
        visible = self._waveform in (WaveformType.PULSE, WaveformType.BURST)
        self._dutyPanel.height = dp(54) if visible else 0
        self._dutyPanel.opacity = int(visible)
        self._dutyPanel.disabled = not visible

    def _selectModulation(self, mode):
        self._modulationMode = mode
        self._updateModulation()
        self._onChange()

    def _updateModulation(self):
        visible = self._modulationMode is not ModulationType.NONE
        self._modulationRow.height = dp(55) if visible else 0
        self._modulationRow.opacity = int(visible)
        self._modulationRow.disabled = not visible

    def selectMode(self, mode):
        self.mode = mode
        self._updateMode()
        self._onChange()

    def _updateMode(self):
        for mode, button in self.modeButtons.items():
            button.md_bg_color = _accent if self.mode is mode else _muted
        if self.mode in rampModulations:
            if self._row.parent is None:
                self.add_widget(self._row, index=1)
        elif self._row.parent is self:
            self.remove_widget(self._row)
        self._updateRampLevels()

    def _updateRampLevels(self, *_):
        depth = 0
        if self.mode in rampModulations:
            depth = _number(self.rampDepth, 0, 100)
            if self.rampDepth.error:
                self.levels.text = ""
                return
        self.levels.text = levelRampLabel(self.mode, self.amplitude.value, depth / 100)

    def read(self, channel):
        limits = self.frequencySweep.limits()
        if limits is None:
            self.frequencySweep.endpoint.error = True
            return None
        base = deepcopy(self._baseModulation)
        base.mod_type = self._modulationMode
        if self._modulationMode is not ModulationType.NONE:
            rate = _number(self.modulationRate, 0)
            depth = _number(self.modulationDepth, 0, 100)
            if self.modulationRate.error or self.modulationDepth.error:
                return None
            base.rate = rate
            base.depth = depth / 100
        selected = base
        if self.mode in rampModulations:
            seconds = _number(self.rampDuration, .1)
            depth = _number(self.rampDepth, 0, 100)
            if self.rampDuration.error or self.rampDepth.error:
                return None
            selected = ModulationParams(self.mode, 1 / seconds, depth / 100)
        channel.waveform = self._waveform
        channel.frequency, channel.end_frequency = limits
        if channel.waveform is WaveformType.CHIRP and channel.end_frequency is None:
            channel.end_frequency = channel.frequency
        channel.amplitude = self.amplitude.value / 100
        channel.duty_cycle = self.dutyCycle.value / 100
        return selected, base if selected is not base else None


class SegmentEditorForm(MDBoxLayout):
    def __init__(self, segment, onPlay, onStop, onChange):
        super().__init__(orientation="vertical", adaptive_height=True, spacing=dp(8))
        self._segment = segment
        self.channels = {}
        self.tabs = {}
        self._transition = segment.transition
        self._sections = {}
        self.viewport = SliderFriendlyScrollView(size_hint_y=None, height=0)
        self._availableHeight = dp(440)

        if not segment.is_pause:
            tabs = MDBoxLayout(size_hint_y=None, height=dp(40), spacing=dp(4))
            for key, channel, modulation, base in (
                ("a", segment.channel_a, segment.modulation_a, segment.baseModulationA),
                ("b", segment.channel_b, segment.modulation_b, segment.baseModulationB),
            ):
                self.channels[key] = ChannelPanel(channel, modulation, base, segment.duration, onChange)
            self._sections.update(self.channels)
            for key, title in (("a", "Kanal A"), ("b", "Kanal B"), ("segment", "Segmentdaten")):
                button = MDFlatButton(text=tr(title), size_hint_x=1, padding=[dp(4), 0],
                                      theme_text_color="Custom", text_color=_white,
                                      on_release=lambda _, selected=key: self.selectTab(selected))
                self.tabs[key] = button
                tabs.add_widget(button)
            self.add_widget(tabs)

        self.add_widget(self.viewport)
        self._sections["segment"] = panel = _panel()
        self.nameField = _textField("Segmentname", segment.name)
        self.duration = _textField("Dauer (Sek)", segment.duration)
        panel.add_widget(self.nameField)
        panel.add_widget(self.duration)
        if not segment.is_pause:
            panel.add_widget(MDLabel(text=tr("Übergang"), font_style="Caption",
                                     size_hint_y=None, height=dp(20)))
            panel.add_widget(_dropdown({mode: tr(label) for mode, label in transitionNames.items()},
                                       segment.transition, self._selectTransition))
            self.transitionDuration = _textField("Blenddauer (s)", segment.transition_duration)
            panel.add_widget(self.transitionDuration)

            controls = MDBoxLayout(size_hint_y=None, height=dp(42), spacing=dp(8))
            self.playButton = MDRaisedButton(text=tr("Abspielen"), md_bg_color=_accent,
                                              theme_text_color="Custom", text_color=_white, on_release=onPlay)
            self.stopButton = MDIconButton(icon="stop", disabled=True, on_release=onStop)
            controls.add_widget(self.playButton)
            controls.add_widget(self.stopButton)
            self.add_widget(controls)
            self.status = MDLabel(size_hint_y=None, height=dp(30), font_style="Caption", shorten=True)
            self.add_widget(self.status)
        for panel in self._sections.values():
            panel.bind(height=lambda *_: self.resize())
        self.selectTab("segment" if segment.is_pause else "a")

    def _selectTransition(self, transition):
        self._transition = transition

    def selectTab(self, key):
        self.viewport.clear_widgets()
        self.viewport.add_widget(self._sections[key])
        self.viewport.scroll_y = 1
        for tab, button in self.tabs.items():
            button.md_bg_color = _accent if tab == key else _muted
        self.resize()

    def resize(self, height=None):
        if height is not None:
            controls = dp(130) if self.tabs else 0
            self._availableHeight = max(dp(80), height - dp(180) - controls)
        if self.viewport.children:
            panel = self.viewport.children[0]
            self.viewport.height = min(max(panel.height, dp(115)), self._availableHeight)

    def read(self, *, playback=False, revealError=False):
        result = deepcopy(self._segment)
        if not playback:
            maximumDuration = maxsize // 44100
            duration = _number(self.duration, .01, maximumDuration)
            blend = _number(self.transitionDuration, 0, maximumDuration) if self.tabs else 0
            if self.duration.error or self.tabs and self.transitionDuration.error:
                if revealError:
                    self.selectTab("segment")
                return None
            result.name = self.nameField.text
            result.duration = duration
            if self.tabs:
                result.transition = self._transition
                result.transition_duration = blend
        for key, panel in self.channels.items():
            values = panel.read(getattr(result, f"channel_{key}"))
            if values is None:
                if revealError:
                    self.selectTab(key)
                return None
            modulation, base = values
            setattr(result, f"modulation_{key}", modulation)
            setattr(result, f"baseModulation{key.upper()}", base)
        if (result.pulse_pattern and result.pulseRate is None and
                (result.modulation_a != self._segment.modulation_a or result.modulation_b != self._segment.modulation_b)):
            result.pulseRate = self._segment.modulation_a.rate
        return result

    def updatePreview(self, playing, message):
        self.playButton.disabled = playing
        self.stopButton.disabled = not playing
        self.status.text = message
