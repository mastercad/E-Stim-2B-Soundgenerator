"""
Generator Screen - Manual waveform creation with real-time preview.

Allows users to:
- Select waveform type for each channel
- Adjust frequency, amplitude, duty cycle
- Add modulation effects
- Preview and export the sound
"""

from kivy.clock import Clock
from kivy.logger import Logger
from kivy.metrics import dp

from ui.widgets.action_button import CompactIconButton
from ui.widgets.slider_scrollview import FrequencySlider, SliderFriendlyScrollView

from kivymd.uix.screen import MDScreen
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.label import MDLabel
from kivymd.uix.button import MDFlatButton, MDIconButton, MDFillRoundFlatButton
from ui.widgets.icon_label import with_icon
from ui.widgets.card_container import CardBox
from ui.widgets.icon_switch import IconSwitch
from kivymd.uix.slider import MDSlider
from kivymd.uix.menu import MDDropdownMenu


from core.save_names import named_path, suggest_name
from ui.widgets.save_dialog import ask_save_name
from core.waveforms import WaveformType
from core.modulation import ModulationParams, ModulationType, rampModulations
from core.patterns import PatternSegment, ChannelConfig
from core.session import Session, session_storage_dir
from core.session_render import SessionRenderer
from core.audio_engine import AudioEngine
from core.export import AudioExporter
from ui.widgets.waveform_display import WaveformDisplay
from ui.i18n import decimal, tr
from ui.signal_labels import levelRampLabel, modulation_name, waveform_name
from ui.widgets.frequencySweep import FrequencySweep


class GeneratorScreen(MDScreen):
    """Screen for manually creating waveforms."""

    def __init__(self, stream_factory=None, playback_settings=None, **kwargs):
        super().__init__(**kwargs)
        self.name = "generator"
        self._engine = None
        self._stream_factory = stream_factory
        self._playbackSettings = playback_settings
        self._syncingChannels = False
        self._exporter = AudioExporter(44100)
        self._audio_status_event = None
        self._preview_pending = None  # Throttled preview update
        self._built = False

        # Current settings
        self._settings = {
            'waveform_a': WaveformType.SINE,
            'waveform_b': WaveformType.SINE,
            'frequency_a': 80.0,
            'frequency_b': 80.0,
            'amplitude_a': 0.7,
            'amplitude_b': 0.7,
            'duty_cycle_a': 0.5,
            'duty_cycle_b': 0.5,
            'mod_type_a': ModulationType.NONE,
            'mod_type_b': ModulationType.NONE,
            'mod_rate_a': 1.0,
            'mod_rate_b': 1.0,
            'mod_depth_a': 0.5,
            'mod_depth_b': 0.5,
            'link_channels': True,
            'duration': 10.0,
        }
        self._rampRates = {'a': 1 / 3, 'b': 1 / 3}
        self._modulationRates = {'a': 1.0, 'b': 1.0}

    def _open_nav(self):
        from kivymd.app import MDApp
        MDApp.get_running_app().nav_drawer.set_state("toggle")

    def on_enter(self):
        if not self._built:
            self._build_ui()
            self._built = True
        self._update_preview()

    def on_leave(self):
        if self._engine and self._engine.is_playing:
            self._stop_playback(reason="screen closed")

    def _build_ui(self):
        root = MDBoxLayout(orientation="vertical")

        # Toolbar
        toolbar = MDBoxLayout(
            size_hint_y=None, height=dp(56),
            md_bg_color=[0.12, 0.12, 0.15, 1],
            padding=[dp(8), 0],
        )
        back_btn = MDIconButton(
            icon="arrow-left",
            on_release=lambda x: setattr(self.manager, 'current', 'home'),
            theme_icon_color="Custom",
            icon_color=[1, 1, 1, 1],
        )
        toolbar.add_widget(back_btn)
        toolbar.add_widget(MDLabel(
            text=tr("Wellenform Generator"),
            font_style="H6",
            halign="center",
        ))
        menu_btn = MDIconButton(
            icon="menu",
            on_release=lambda x: self._open_nav(),
            theme_icon_color="Custom",
            icon_color=[1, 1, 1, 1],
        )
        toolbar.add_widget(menu_btn)
        root.add_widget(toolbar)

        # Scrollable content
        scroll = SliderFriendlyScrollView()
        content = MDBoxLayout(
            orientation="vertical",
            padding=dp(12),
            spacing=dp(12),
            size_hint_y=None,
            adaptive_height=True,
        )

        # Waveform Preview
        preview_card = CardBox(
            orientation="vertical",
            padding=dp(8),
            size_hint_y=None,
            height=dp(180),
            md_bg_color=[0.12, 0.12, 0.15, 1],
            radius=[dp(8)],
        )
        self._preview_label = MDLabel(
            text=tr("Vorschau"),
            font_style="Caption",
            size_hint_y=None,
            height=dp(20),
        )
        preview_card.add_widget(self._preview_label)
        self._waveform_display = WaveformDisplay(
            size_hint_y=None,
            height=dp(140),
        )
        preview_card.add_widget(self._waveform_display)
        content.add_widget(preview_card)

        # Link channels toggle
        link_box = MDBoxLayout(
            size_hint_y=None, height=dp(40),
            spacing=dp(8), padding=[0, 0, dp(24), 0],
        )
        link_box.add_widget(MDLabel(
            text=tr("Kanäle verknüpfen"),
            font_style="Body2",
        ))
        from kivy.clock import Clock
        self._link_switch = IconSwitch(icon_active="link", icon_inactive="link-off")
        link_box.add_widget(self._link_switch)
        # Set active after widget is fully built (avoids ids.thumb crash)
        Clock.schedule_once(lambda dt: setattr(self._link_switch, 'active', True), 0)
        self._link_switch.bind(active=self._on_link_toggle)
        content.add_widget(link_box)

        # Channel A controls
        content.add_widget(self._build_channel_card("a"))

        # Channel B controls
        self._channel_b_card = self._build_channel_card("b")
        self._channel_b_card.disabled = True
        self._channel_b_card.opacity = 0.5
        content.add_widget(self._channel_b_card)

        # WAV export duration
        dur_card = CardBox(
            orientation="vertical",
            padding=dp(12),
            size_hint_y=None,
            height=dp(80),
            md_bg_color=[0.15, 0.15, 0.18, 1],
            radius=[dp(8)],
        )
        dur_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        dur_box.add_widget(MDLabel(text=tr("WAV-/Verlaufdauer"), size_hint_x=0.42, font_style="Body2"))
        self._dur_slider = MDSlider(min=1, max=1800, value=10, size_hint_x=0.38)
        self._dur_slider.bind(value=self._on_duration_change)
        dur_box.add_widget(self._dur_slider)
        self._dur_label = MDLabel(text=f'10 {tr("Sek")}', size_hint_x=0.2, font_style="Caption", halign="right")
        dur_box.add_widget(self._dur_label)
        dur_card.add_widget(dur_box)
        content.add_widget(dur_card)

        # Keep playback and export available while editing either channel.
        actions = MDBoxLayout(
            size_hint_y=None, height=dp(64),
            padding=dp(12), spacing=dp(8),
            md_bg_color=[0.12, 0.12, 0.15, 1],
        )
        self._play_btn = CompactIconButton(
            text=tr("Abspielen"), icon="play", theme_icon_color="Custom", icon_color=(1, 1, 1, 1),
            size_hint_x=None, padding=[dp(12), 0],
            md_bg_color=[0.2, 0.6, 0.2, 1],
            on_release=self._startPlayback,
        )
        actions.add_widget(self._play_btn)

        self._stopButton = MDIconButton(
            icon="stop", disabled=True, theme_icon_color="Custom", icon_color=(1, 1, 1, 1),
            md_bg_color=[0.8, 0.2, 0.2, 1], on_release=self._stop_playback,
        )
        actions.add_widget(self._stopButton)

        export_btn = CompactIconButton(
            text="WAV", icon="content-save", theme_icon_color="Custom", icon_color=(1, 1, 1, 1),
            size_hint_x=None, padding=[dp(12), 0],
            md_bg_color=[0.2, 0.4, 0.8, 1],
            on_release=self._export_wav,
        )
        actions.add_widget(export_btn)
        scroll.add_widget(content)
        root.add_widget(scroll)
        self._audio_status = MDLabel(
            size_hint_y=None, height=0, opacity=0, halign="center",
            theme_text_color="Custom", text_color=(1, .62, .55, 1),
            font_style="Body2",
        )
        root.add_widget(self._audio_status)
        root.add_widget(actions)
        self.add_widget(root)

    def _build_channel_card(self, channel_id: str) -> CardBox:
        """Build a channel control card."""
        color = [0.2, 0.5, 1.0, 1.0] if channel_id == "a" else [1.0, 0.3, 0.3, 1.0]

        card = CardBox(
            orientation="vertical",
            padding=dp(12),
            spacing=dp(6),
            size_hint_y=None,
            md_bg_color=[0.15, 0.15, 0.18, 1],
            radius=[dp(8)],
        )

        card.bind(minimum_height=card.setter("height"))
        title = tr("Kanal A (Links)") if channel_id == "a" else tr("Kanal B (Rechts)")
        card.add_widget(with_icon("arrow-right", MDLabel(
            text=title,
            font_style="Subtitle1",
            theme_text_color="Custom",
            text_color=color,
        ), size_hint_y=None, height=dp(30)))

        # Waveform selector
        wf_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        wf_box.add_widget(MDLabel(text=tr("Wellenform"), size_hint_x=0.3, font_style="Body2"))
        wf_btn = MDFillRoundFlatButton(
            text=tr("Sinus"),
            size_hint_x=0.7,
            md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        wf_items = [
            {"text": waveform_name(wf), "viewclass": "OneLineListItem",
             "on_release": lambda x=wf, b=wf_btn, c=channel_id: self._set_waveform(x, b, c)}
            for wf in WaveformType if wf not in [WaveformType.CHIRP, WaveformType.BURST]
        ]
        wf_menu = MDDropdownMenu(caller=wf_btn, items=wf_items, width_mult=3)
        wf_btn.bind(on_release=lambda x: wf_menu.open())
        setattr(self, f'_wf_btn_{channel_id}', wf_btn)
        setattr(self, f'_wf_menu_{channel_id}', wf_menu)
        wf_box.add_widget(wf_btn)
        card.add_widget(wf_box)

        # Frequency
        freq_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        freq_box.add_widget(MDLabel(text=tr("Frequenz"), size_hint_x=0.34, font_style="Body2"))
        freq_slider = FrequencySlider(min=1, max=1000, value=80, size_hint_x=0.46)
        freq_label = MDLabel(text="80 Hz", size_hint_x=0.2, font_style="Caption", halign="right")
        freq_slider.bind(value=lambda inst, val, c=channel_id, l=freq_label: self._on_freq_change(c, val, l))
        freq_box.add_widget(freq_slider)
        freq_box.add_widget(freq_label)
        setattr(self, f'_freq_slider_{channel_id}', freq_slider)
        setattr(self, f'_freq_label_{channel_id}', freq_label)
        card.add_widget(freq_box)
        frequencySweep = FrequencySweep(freq_slider, None, lambda: self._applyCurrentSettings(channel_id))
        setattr(self, f'_frequencySweep{channel_id.upper()}', frequencySweep)
        card.add_widget(frequencySweep)

        # Amplitude
        amp_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        amp_box.add_widget(MDLabel(text=tr("Amplitude"), size_hint_x=0.34, font_style="Body2"))
        amp_slider = MDSlider(min=0, max=100, value=70, size_hint_x=0.46)
        amp_label = MDLabel(text="70%", size_hint_x=0.2, font_style="Caption", halign="right")
        amp_slider.bind(value=lambda inst, val, c=channel_id, l=amp_label: self._on_amp_change(c, val, l))
        amp_box.add_widget(amp_slider)
        amp_box.add_widget(amp_label)
        setattr(self, f'_amp_slider_{channel_id}', amp_slider)
        setattr(self, f'_amp_label_{channel_id}', amp_label)
        card.add_widget(amp_box)

        # Modulation
        card.add_widget(MDLabel(
            text=tr("Modulation"),
            font_style="Caption",
            size_hint_y=None,
            height=dp(20),
            theme_text_color="Custom",
            text_color=[0.6, 0.6, 0.6, 1],
        ))

        # Mod type selector
        mod_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        mod_box.add_widget(MDLabel(text=tr("Typ"), size_hint_x=0.3, font_style="Body2"))
        mod_btn = MDFillRoundFlatButton(
            text=tr("Keine"),
            size_hint_x=0.7,
            md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        mod_items = [
            {"text": modulation_name(mt),
             "viewclass": "OneLineListItem",
             "on_release": lambda x=mt, b=mod_btn, c=channel_id: self._set_modulation(x, b, c)}
            for mt in ModulationType
        ]
        mod_menu = MDDropdownMenu(caller=mod_btn, items=mod_items, width_mult=3)
        mod_btn.bind(on_release=lambda x: mod_menu.open())
        setattr(self, f'_mod_btn_{channel_id}', mod_btn)
        setattr(self, f'_mod_menu_{channel_id}', mod_menu)
        mod_box.add_widget(mod_btn)
        card.add_widget(mod_box)

        # Mod rate
        mrate_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        rate_title = MDLabel(text=tr("Rate"), size_hint_x=0.34, font_style="Caption")
        mrate_box.add_widget(rate_title)
        mrate_slider = MDSlider(min=1, max=100, value=10, size_hint_x=0.46)
        mrate_label = MDLabel(text="1.0 Hz", size_hint_x=0.2, font_style="Caption", halign="right")
        mrate_slider.bind(value=lambda inst, val, c=channel_id, l=mrate_label: self._on_mod_rate_change(c, val, l))
        mrate_box.add_widget(mrate_slider)
        mrate_box.add_widget(mrate_label)
        setattr(self, f'_mrate_slider_{channel_id}', mrate_slider)
        setattr(self, f'_mrate_label_{channel_id}', mrate_label)
        setattr(self, f'_mrate_title_{channel_id}', rate_title)
        card.add_widget(mrate_box)

        # Mod depth
        mdepth_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        mdepth_box.add_widget(MDLabel(text=tr("Tiefe"), size_hint_x=0.34, font_style="Caption"))
        mdepth_slider = MDSlider(min=0, max=100, value=50, size_hint_x=0.46)
        mdepth_label = MDLabel(text="50%", size_hint_x=0.2, font_style="Caption", halign="right")
        mdepth_slider.bind(value=lambda inst, val, c=channel_id, l=mdepth_label: self._on_mod_depth_change(c, val, l))
        mdepth_box.add_widget(mdepth_slider)
        mdepth_box.add_widget(mdepth_label)
        setattr(self, f'_mdepth_slider_{channel_id}', mdepth_slider)
        card.add_widget(mdepth_box)

        rampLevels = MDLabel(font_style="Caption", size_hint_y=None, height=0, opacity=0)
        setattr(self, f'_rampLevels{channel_id.upper()}', rampLevels)
        card.add_widget(rampLevels)

        return card

    # ─── Event Handlers ─────────────────────────────────────────────

    def _on_link_toggle(self, instance, value):
        self._settings['link_channels'] = value
        self._channel_b_card.disabled = value
        self._channel_b_card.opacity = 0.5 if value else 1.0

        self._applyCurrentSettings('a')

    def _applyCurrentSettings(self, channel):
        if self._syncingChannels:
            return
        if channel == 'a' and self._settings['link_channels']:
            self._syncingChannels = True
            try:
                self._sync_channel_b_to_a()
            finally:
                self._syncingChannels = False
        self._updateRampLevels(channel)
        if self._engine and self._engine.is_playing:
            try:
                segment = self._current_segment()
            except ValueError as error:
                self._show_audio_status(str(error))
                return
            self._show_audio_status("")
            self._engine.live_params.load_from_segment(segment)
        self._schedule_preview()

    def _sync_channel_b_to_a(self):
        """Copy all Channel A settings to Channel B and update B slider widgets."""
        s = self._settings
        s['waveform_b'] = s['waveform_a']
        s['frequency_b'] = s['frequency_a']
        s['amplitude_b'] = s['amplitude_a']
        s['duty_cycle_b'] = s['duty_cycle_a']
        s['mod_type_b'] = s['mod_type_a']
        s['mod_rate_b'] = s['mod_rate_a']
        s['mod_depth_b'] = s['mod_depth_a']
        self._rampRates['b'] = self._rampRates['a']
        self._modulationRates['b'] = self._modulationRates['a']
        self._sync_b_sliders_to_settings()

    def _sync_b_sliders_to_settings(self):
        """Update Channel B slider widgets to match the current B settings."""
        s = self._settings
        self._freq_slider_b.value = s['frequency_b']
        self._frequencySweepB.copyFrom(self._frequencySweepA)
        self._freq_label_b.text = f"{int(s['frequency_b'])} Hz"
        self._amp_slider_b.value = s['amplitude_b'] * 100
        self._amp_label_b.text = f"{int(s['amplitude_b'] * 100)}%"
        self._mrate_slider_b.value = self._modulationSliderValue('b')
        self._mdepth_slider_b.value = s['mod_depth_b'] * 100
        if hasattr(self, '_wf_btn_b'):
            self._wf_btn_b.text = waveform_name(s['waveform_b'])
        if hasattr(self, '_mod_btn_b'):
            mt = s['mod_type_b']
            self._mod_btn_b.text = modulation_name(mt)
            self._update_mod_rate_label('b')
            self._updateRampLevels('b')

    def _set_waveform(self, waveform, button, channel):
        button.text = waveform_name(waveform)
        self._settings[f'waveform_{channel}'] = waveform
        getattr(self, f'_wf_menu_{channel}').dismiss()
        self._applyCurrentSettings(channel)

    def _on_freq_change(self, channel, value, label):
        label.text = f"{int(value)} Hz"
        self._settings[f'frequency_{channel}'] = value

    def _on_amp_change(self, channel, value, label):
        label.text = f"{int(value)}%"
        self._settings[f'amplitude_{channel}'] = value / 100.0
        self._applyCurrentSettings(channel)

    def _update_mod_rate_label(self, channel):
        rate = self._settings[f'mod_rate_{channel}']
        ramp = self._settings[f'mod_type_{channel}'] in rampModulations
        getattr(self, f'_mrate_title_{channel}').text = tr("Dauer") if ramp else tr("Rate")
        value = f"{1 / rate:.2f} s" if ramp else f"{rate:.1f} Hz"
        getattr(self, f'_mrate_label_{channel}').text = decimal(value)

    def _modulationSliderValue(self, channel):
        rate = self._settings[f'mod_rate_{channel}']
        return 10 / rate if self._settings[f'mod_type_{channel}'] in rampModulations else rate * 10

    def _updateRampLevels(self, channel):
        label = getattr(self, f'_rampLevels{channel.upper()}', None)
        if label is None:
            return
        mode = self._settings[f'mod_type_{channel}']
        isRamp = mode in rampModulations
        label.height = dp(26) if isRamp else 0
        label.opacity = int(isRamp)
        if isRamp:
            label.text = levelRampLabel(mode, self._settings[f'amplitude_{channel}'] * 100,
                                        self._settings[f'mod_depth_{channel}'])

    def _set_modulation(self, mod_type, button, channel):
        button.text = modulation_name(mod_type)
        getattr(self, f'_mod_menu_{channel}').dismiss()
        wasRamp = self._settings[f'mod_type_{channel}'] in rampModulations
        isRamp = mod_type in rampModulations
        if isRamp != wasRamp:
            self._settings[f'mod_type_{channel}'] = mod_type
            rates = self._rampRates if isRamp else self._modulationRates
            self._settings[f'mod_rate_{channel}'] = rates[channel]
            self._syncingChannels = True
            try:
                getattr(self, f'_mrate_slider_{channel}').value = self._modulationSliderValue(channel)
            finally:
                self._syncingChannels = False
        self._change_modulation(channel, 'type', mod_type)

    def _on_mod_rate_change(self, channel, value, _label):
        if self._syncingChannels:
            return
        isRamp = self._settings[f'mod_type_{channel}'] in rampModulations
        rates = self._rampRates if isRamp else self._modulationRates
        rates[channel] = 10 / value if isRamp else value / 10
        self._change_modulation(channel, 'rate', rates[channel])

    def _on_mod_depth_change(self, channel, value, label):
        label.text = f"{int(value)}%"
        self._change_modulation(channel, 'depth', value / 100.0)

    def _change_modulation(self, channel, parameter, value):
        self._settings[f'mod_{parameter}_{channel}'] = value
        if parameter in ('type', 'rate'):
            self._update_mod_rate_label(channel)
        self._applyCurrentSettings(channel)

    def _on_duration_change(self, instance, value):
        self._settings['duration'] = value
        if value >= 60:
            mins = int(value) // 60
            secs = int(value) % 60
            self._dur_label.text = f'{mins}:{secs:02d} {tr("Min")}' if secs else f'{mins} {tr("Min")}'
        else:
            self._dur_label.text = f'{int(value)} {tr("Sek")}'
        self._applyCurrentSettings('a')

    def _schedule_preview(self):
        """Schedule a throttled preview update (~8 FPS max during slider drag)."""
        if self._preview_pending is not None:
            self._preview_pending.cancel()
        self._preview_pending = Clock.schedule_once(lambda dt: self._update_preview(), 0.12)

    def _update_preview(self):
        """Update the waveform preview display."""
        self._preview_pending = None
        try:
            segment = self._current_segment()
            rates = [
                mod.rate for mod in (segment.modulation_a, segment.modulation_b)
                if mod.mod_type != ModulationType.NONE and mod.rate > 0
            ]
            hasRamp = any(mod.mod_type in rampModulations for mod in (segment.modulation_a, segment.modulation_b))
            span = min(15.0 if hasRamp else 5.0, max(.12, 1.5 / min(rates))) if rates else 500 / 44100
            hasSweep = any(channel.end_frequency is not None for channel in (segment.channel_a, segment.channel_b))
            if hasSweep:
                span = max(span, min(15.0, segment.duration))
            # A visual preview needs fewer samples than the audio output.
            carrier = max(segment.channel_a.frequency, segment.channel_b.frequency)
            preview_rate = min(44100, max(2400, round(carrier * 16)))
            renderer = SessionRenderer(Session(segments=[segment]), preview_rate, continuous=True)
            stereo = renderer.render(round(.01 * preview_rate), max(2, round(span * preview_rate)))
            self._preview_label.text = f'{tr("Vorschau")} · {decimal(f"{span:.2f}")} s' if rates or hasSweep else tr("Vorschau")
            self._waveform_display.set_data(stereo[:, 0], stereo[:, 1])
        except ValueError:
            self._preview_label.text = tr("Zwei unterschiedliche Frequenzen eingeben")
        except Exception as e:
            print(f"Preview-Fehler: {e}")

    def _show_audio_status(self, message):
        self._audio_status.text = message
        self._audio_status.opacity = 1 if message else 0
        self._audio_status.height = dp(44) if message else 0

    def _poll_audio_fault(self, _dt):
        if self._engine.audio_fault:
            message = self._engine.audio_fault
            self._stop_playback(reason=message)
            self._show_audio_status(tr("Wiedergabe gestoppt") + f"\n{message}")

    def _stop_playback(self, *_args, reason="stop requested"):
        if self._engine and not self._engine.is_stopped:
            Logger.info("Generator: Stopping playback (%s)", reason)
        if self._audio_status_event is not None:
            self._audio_status_event.cancel()
            self._audio_status_event = None
        if self._engine:
            self._engine.stop(fade=True)
        self._play_btn.disabled = False
        self._stopButton.disabled = True

    def _startPlayback(self, *args):
        if self._engine and self._engine.is_playing:
            return

        self._show_audio_status("")
        try:
            segment = self._current_segment()
        except ValueError as error:
            self._show_audio_status(str(error))
            return
        try:
            if not self._engine:
                self._engine = AudioEngine(stream_factory=self._stream_factory,
                                           playback_settings=self._playbackSettings)

            from kivymd.app import MDApp
            MDApp.get_running_app().stop_other_audio(self._engine)
            session = Session(segments=[segment], master_volume=1.0)
            self._engine.play_session(session, continuous=True)
            Logger.info("Generator: Started continuous playback")
            self._audio_status_event = Clock.schedule_interval(self._poll_audio_fault, .1)
            self._play_btn.disabled = True
            self._stopButton.disabled = False
        except Exception as error:
            Logger.warning("Generator: Could not start playback (%s)", error)
            self._show_audio_status(tr("Audioausgabe konnte nicht gestartet werden") + f"\n{error}")

    def _current_segment(self):
        """Collect the settings used for preview and export."""

        s = self._settings
        limitsA = self._frequencySweepA.limits()
        limitsB = limitsA if s['link_channels'] else self._frequencySweepB.limits()
        if limitsA is None or limitsB is None:
            raise ValueError(tr("Zwei unterschiedliche Frequenzen eingeben"))
        return PatternSegment(
            name=tr("Generator Export"),
            duration=s['duration'],
            channel_a=ChannelConfig(
                waveform=s['waveform_a'],
                frequency=limitsA[0],
                end_frequency=limitsA[1],
                amplitude=s['amplitude_a'],
                duty_cycle=s['duty_cycle_a'],
            ),
            channel_b=ChannelConfig(
                waveform=s['waveform_b'] if not s['link_channels'] else s['waveform_a'],
                frequency=limitsB[0],
                end_frequency=limitsB[1],
                amplitude=s['amplitude_b'] if not s['link_channels'] else s['amplitude_a'],
                duty_cycle=s['duty_cycle_b'] if not s['link_channels'] else s['duty_cycle_a'],
            ),
            modulation_a=ModulationParams(
                mod_type=s['mod_type_a'],
                rate=s['mod_rate_a'],
                depth=s['mod_depth_a'],
            ),
            modulation_b=ModulationParams(
                mod_type=s['mod_type_b'] if not s['link_channels'] else s['mod_type_a'],
                rate=s['mod_rate_b'] if not s['link_channels'] else s['mod_rate_a'],
                depth=s['mod_depth_b'] if not s['link_channels'] else s['mod_depth_a'],
            ),
        )

    def _export_wav(self, *args):
        """Export current settings as WAV file."""
        try:
            segment = self._current_segment()
        except ValueError as error:
            self._show_audio_status(str(error))
            return
        def write_file(name):
            path = named_path(session_storage_dir(), name, ".wav")
            self._exporter.export_segment(segment, path)
            return path

        ask_save_name(tr("WAV speichern"), suggest_name([segment], translate=tr), write_file)
