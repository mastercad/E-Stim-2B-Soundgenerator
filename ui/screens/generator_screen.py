"""
Generator Screen - Manual waveform creation with real-time preview.

Allows users to:
- Select waveform type for each channel
- Adjust frequency, amplitude, duty cycle
- Add modulation effects
- Preview and export the sound
"""

from kivy.clock import Clock
from kivy.metrics import dp

from ui.widgets.action_button import CompactIconButton
from ui.widgets.slider_scrollview import SliderFriendlyScrollView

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
from core.modulation import ModulationParams, ModulationType, RAMP_MODULATIONS
from core.patterns import PatternSegment, ChannelConfig
from core.session import Session
from core.session_render import SessionRenderer
from core.audio_engine import AudioEngine
from core.export import AudioExporter
from ui.widgets.waveform_display import WaveformDisplay


class GeneratorScreen(MDScreen):
    """Screen for manually creating waveforms."""

    def __init__(self, stream_factory=None, **kwargs):
        super().__init__(**kwargs)
        self.name = "generator"
        self._engine = None
        self._stream_factory = stream_factory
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
            self._stop_playback()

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
            text="Wellenform Generator",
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
            text="Vorschau",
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
            text="Kanäle verknüpfen",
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
        content.add_widget(self._build_channel_card("A", "a"))

        # Channel B controls
        self._channel_b_card = self._build_channel_card("B", "b")
        self._channel_b_card.disabled = True
        self._channel_b_card.opacity = 0.5
        content.add_widget(self._channel_b_card)

        # Duration control
        dur_card = CardBox(
            orientation="vertical",
            padding=dp(12),
            size_hint_y=None,
            height=dp(80),
            md_bg_color=[0.15, 0.15, 0.18, 1],
            radius=[dp(8)],
        )
        dur_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        dur_box.add_widget(MDLabel(text="Dauer", size_hint_x=0.2, font_style="Body2"))
        self._dur_slider = MDSlider(min=1, max=1800, value=10, size_hint_x=0.6)
        self._dur_slider.bind(value=self._on_duration_change)
        dur_box.add_widget(self._dur_slider)
        self._dur_label = MDLabel(text="10 Sek", size_hint_x=0.2, font_style="Caption", halign="right")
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
            text="Abspielen", icon="play", theme_icon_color="Custom", icon_color=(1, 1, 1, 1),
            size_hint_x=None, padding=[dp(12), 0],
            md_bg_color=[0.2, 0.6, 0.2, 1],
            on_release=self._toggle_play,
        )
        actions.add_widget(self._play_btn)

        export_btn = CompactIconButton(
            text="WAV speichern", icon="content-save", theme_icon_color="Custom", icon_color=(1, 1, 1, 1),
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

    def _build_channel_card(self, label: str, channel_id: str) -> CardBox:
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
        side = "linker" if channel_id == "a" else "rechter"
        card.add_widget(with_icon("arrow-right", MDLabel(
            text=f"Kanal {label} ({side} Audioeingang)",
            font_style="Subtitle1",
            theme_text_color="Custom",
            text_color=color,
        ), size_hint_y=None, height=dp(30)))

        # Waveform selector
        wf_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        wf_box.add_widget(MDLabel(text="Wellenform", size_hint_x=0.3, font_style="Body2"))
        wf_btn = MDFillRoundFlatButton(
            text="Sinus",
            size_hint_x=0.7,
            md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        wf_items = [
            {"text": wf.value.capitalize(), "viewclass": "OneLineListItem",
             "on_release": lambda x=wf, b=wf_btn, c=channel_id: self._set_waveform(x, b, c)}
            for wf in WaveformType if wf not in [WaveformType.CHIRP, WaveformType.BURST]
        ]
        wf_menu = MDDropdownMenu(caller=wf_btn, items=wf_items, width_mult=3)
        wf_btn.bind(on_release=lambda x: wf_menu.open())
        setattr(self, f'_wf_btn_{channel_id}', wf_btn)
        wf_box.add_widget(wf_btn)
        card.add_widget(wf_box)

        # Frequency
        freq_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        freq_box.add_widget(MDLabel(text="Frequenz", size_hint_x=0.2, font_style="Body2"))
        freq_slider = MDSlider(min=1, max=1000, value=80, size_hint_x=0.6)
        freq_label = MDLabel(text="80 Hz", size_hint_x=0.2, font_style="Caption", halign="right")
        freq_slider.bind(value=lambda inst, val, c=channel_id, l=freq_label: self._on_freq_change(c, val, l))
        freq_box.add_widget(freq_slider)
        freq_box.add_widget(freq_label)
        setattr(self, f'_freq_slider_{channel_id}', freq_slider)
        setattr(self, f'_freq_label_{channel_id}', freq_label)
        card.add_widget(freq_box)

        # Amplitude
        amp_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        amp_box.add_widget(MDLabel(text="Amplitude", size_hint_x=0.2, font_style="Body2"))
        amp_slider = MDSlider(min=0, max=100, value=70, size_hint_x=0.6)
        amp_label = MDLabel(text="70%", size_hint_x=0.2, font_style="Caption", halign="right")
        amp_slider.bind(value=lambda inst, val, c=channel_id, l=amp_label: self._on_amp_change(c, val, l))
        amp_box.add_widget(amp_slider)
        amp_box.add_widget(amp_label)
        setattr(self, f'_amp_slider_{channel_id}', amp_slider)
        setattr(self, f'_amp_label_{channel_id}', amp_label)
        card.add_widget(amp_box)

        # Modulation
        card.add_widget(MDLabel(
            text="Modulation",
            font_style="Caption",
            size_hint_y=None,
            height=dp(20),
            theme_text_color="Custom",
            text_color=[0.6, 0.6, 0.6, 1],
        ))

        # Mod type selector
        mod_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        mod_box.add_widget(MDLabel(text="Typ", size_hint_x=0.3, font_style="Body2"))
        mod_btn = MDFillRoundFlatButton(
            text="Keine",
            size_hint_x=0.7,
            md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        mod_items = [
            {"text": self._modulation_name(mt),
             "viewclass": "OneLineListItem",
             "on_release": lambda x=mt, b=mod_btn, c=channel_id: self._set_modulation(x, b, c)}
            for mt in ModulationType
        ]
        mod_menu = MDDropdownMenu(caller=mod_btn, items=mod_items, width_mult=3)
        mod_btn.bind(on_release=lambda x: mod_menu.open())
        setattr(self, f'_mod_btn_{channel_id}', mod_btn)
        mod_box.add_widget(mod_btn)
        card.add_widget(mod_box)

        # Mod rate
        mrate_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        rate_title = MDLabel(text="Rate", size_hint_x=0.2, font_style="Caption")
        mrate_box.add_widget(rate_title)
        mrate_slider = MDSlider(min=1, max=100, value=10, size_hint_x=0.6)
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
        mdepth_box.add_widget(MDLabel(text="Tiefe", size_hint_x=0.2, font_style="Caption"))
        mdepth_slider = MDSlider(min=0, max=100, value=50, size_hint_x=0.6)
        mdepth_label = MDLabel(text="50%", size_hint_x=0.2, font_style="Caption", halign="right")
        mdepth_slider.bind(value=lambda inst, val, c=channel_id, l=mdepth_label: self._on_mod_depth_change(c, val, l))
        mdepth_box.add_widget(mdepth_slider)
        mdepth_box.add_widget(mdepth_label)
        setattr(self, f'_mdepth_slider_{channel_id}', mdepth_slider)
        card.add_widget(mdepth_box)

        return card

    # ─── Event Handlers ─────────────────────────────────────────────

    def _on_link_toggle(self, instance, value):
        self._settings['link_channels'] = value
        self._channel_b_card.disabled = value
        self._channel_b_card.opacity = 0.5 if value else 1.0

        if value:
            # Linking: sync B to A values (both settings and slider widgets)
            self._sync_channel_b_to_a()
        else:
            # Unlinking: update B sliders to show current B settings
            self._sync_b_sliders_to_settings()

        self._schedule_preview()

    def _sync_channel_b_to_a(self):
        """Copy all Channel A settings to Channel B and update B slider widgets."""
        s = self._settings
        s['waveform_b'] = s['waveform_a']
        s['frequency_b'] = s['frequency_a']
        s['amplitude_b'] = s['amplitude_a']
        s['mod_type_b'] = s['mod_type_a']
        s['mod_rate_b'] = s['mod_rate_a']
        s['mod_depth_b'] = s['mod_depth_a']
        self._sync_b_sliders_to_settings()

    def _sync_b_sliders_to_settings(self):
        """Update Channel B slider widgets to match the current B settings."""
        s = self._settings
        self._freq_slider_b.value = s['frequency_b']
        self._freq_label_b.text = f"{int(s['frequency_b'])} Hz"
        self._amp_slider_b.value = s['amplitude_b'] * 100
        self._amp_label_b.text = f"{int(s['amplitude_b'] * 100)}%"
        self._mrate_slider_b.value = s['mod_rate_b'] * 10
        self._mdepth_slider_b.value = s['mod_depth_b'] * 100
        if hasattr(self, '_wf_btn_b'):
            self._wf_btn_b.text = s['waveform_b'].value.capitalize()
        if hasattr(self, '_mod_btn_b'):
            mt = s['mod_type_b']
            self._mod_btn_b.text = self._modulation_name(mt)
            self._update_mod_rate_label('b')

    def _set_waveform(self, waveform, button, channel):
        button.text = waveform.value.capitalize()
        self._settings[f'waveform_{channel}'] = waveform
        if self._settings['link_channels'] and channel == 'a':
            self._settings['waveform_b'] = waveform
        self._schedule_preview()
        # Update live engine
        if self._engine and self._engine.is_playing:
            self._engine.set_waveform(channel, waveform)
            if self._settings['link_channels']:
                self._engine.set_waveform('b', waveform)

    def _on_freq_change(self, channel, value, label):
        label.text = f"{int(value)} Hz"
        self._settings[f'frequency_{channel}'] = value
        if self._settings['link_channels'] and channel == 'a':
            self._settings['frequency_b'] = value
        self._schedule_preview()  # throttled
        if self._engine and self._engine.is_playing:
            self._engine.set_frequency(channel, value)
            if self._settings['link_channels']:
                self._engine.set_frequency('b', value)

    def _on_amp_change(self, channel, value, label):
        label.text = f"{int(value)}%"
        self._settings[f'amplitude_{channel}'] = value / 100.0
        if self._settings['link_channels'] and channel == 'a':
            self._settings['amplitude_b'] = value / 100.0
        self._schedule_preview()  # throttled
        if self._engine and self._engine.is_playing:
            self._engine.set_amplitude(channel, value / 100.0)
            if self._settings['link_channels']:
                self._engine.set_amplitude('b', value / 100.0)

    @staticmethod
    def _modulation_name(mode):
        return {
            ModulationType.NONE: "Keine",
            ModulationType.RAMP_UP: "Einmal ansteigen",
            ModulationType.RAMP_DOWN: "Einmal abfallen",
        }.get(mode, mode.value.upper())

    def _update_mod_rate_label(self, channel):
        rate = self._settings[f'mod_rate_{channel}']
        ramp = self._settings[f'mod_type_{channel}'] in RAMP_MODULATIONS
        getattr(self, f'_mrate_title_{channel}').text = "Dauer" if ramp else "Rate"
        value = f"{1 / rate:.2f} s" if ramp else f"{rate:.1f} Hz"
        getattr(self, f'_mrate_label_{channel}').text = value.replace(".", ",")

    def _set_modulation(self, mod_type, button, channel):
        button.text = self._modulation_name(mod_type)
        self._change_modulation(channel, 'type', mod_type)

    def _on_mod_rate_change(self, channel, value, _label):
        self._change_modulation(channel, 'rate', value / 10.0)

    def _on_mod_depth_change(self, channel, value, label):
        label.text = f"{int(value)}%"
        self._change_modulation(channel, 'depth', value / 100.0)

    def _change_modulation(self, channel, parameter, value):
        updates = {f'mod_{parameter}_{channel}': value}
        if channel == 'a' and self._settings['link_channels']:
            updates[f'mod_{parameter}_b'] = value
        self._settings.update(updates)
        if f'mod_{parameter}_b' in updates and channel == 'a':
            if parameter == 'type':
                self._mod_btn_b.text = self._modulation_name(value)
            elif parameter == 'rate':
                self._mrate_slider_b.value = value * 10
            else:
                self._mdepth_slider_b.value = value * 100
            if parameter in ('type', 'rate'):
                self._update_mod_rate_label('b')
        if parameter in ('type', 'rate'):
            self._update_mod_rate_label(channel)
        if self._engine and self._engine.is_playing:
            self._engine.live_params.update(**updates)
        self._schedule_preview()

    def _on_duration_change(self, instance, value):
        self._settings['duration'] = value
        if value >= 60:
            mins = int(value) // 60
            secs = int(value) % 60
            self._dur_label.text = f"{mins}:{secs:02d} Min" if secs else f"{mins} Min"
        else:
            self._dur_label.text = f"{int(value)} Sek"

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
            span = min(5.0, max(.12, 1.5 / min(rates))) if rates else 500 / 44100
            segment.duration = span + .02
            # A visual preview needs fewer samples than the audio output.
            carrier = max(segment.channel_a.frequency, segment.channel_b.frequency)
            preview_rate = min(44100, max(2400, round(carrier * 16)))
            renderer = SessionRenderer(Session(segments=[segment]), preview_rate)
            stereo = renderer.render(round(.01 * preview_rate), max(2, round(span * preview_rate)))
            self._preview_label.text = f"Vorschau · {span:.2f} s".replace(".", ",") if rates else "Vorschau"
            self._waveform_display.set_data(stereo[:, 0], stereo[:, 1])
        except Exception as e:
            print(f"Preview-Fehler: {e}")

    def _show_audio_status(self, message):
        self._audio_status.text = message
        self._audio_status.opacity = 1 if message else 0
        self._audio_status.height = dp(44) if message else 0

    def _poll_audio_fault(self, _dt):
        if self._engine.audio_fault:
            message = self._engine.audio_fault
            self._stop_playback()
            self._show_audio_status(f"Wiedergabe gestoppt\n{message}")

    def _stop_playback(self):
        if self._audio_status_event is not None:
            self._audio_status_event.cancel()
            self._audio_status_event = None
        self._engine.stop()
        self._play_btn.text = "Abspielen"
        self._play_btn.icon = "play"
        self._play_btn.md_bg_color = [0.2, 0.6, 0.2, 1]

    def _toggle_play(self, *args):
        """Toggle audio playback."""
        if self._engine and self._engine.is_playing:
            self._stop_playback()
            return

        self._show_audio_status("")
        try:
            if not self._engine:
                self._engine = AudioEngine(stream_factory=self._stream_factory)

            s = self._settings
            self._engine.live_params.update(
                waveform_a=s['waveform_a'],
                frequency_a=s['frequency_a'],
                amplitude_a=s['amplitude_a'],
                duty_cycle_a=s['duty_cycle_a'],
                waveform_b=s['waveform_b'] if not s['link_channels'] else s['waveform_a'],
                frequency_b=s['frequency_b'] if not s['link_channels'] else s['frequency_a'],
                amplitude_b=s['amplitude_b'] if not s['link_channels'] else s['amplitude_a'],
                mod_type_a=s['mod_type_a'],
                mod_rate_a=s['mod_rate_a'],
                mod_depth_a=s['mod_depth_a'],
                mod_type_b=s['mod_type_b'] if not s['link_channels'] else s['mod_type_a'],
                mod_rate_b=s['mod_rate_b'] if not s['link_channels'] else s['mod_rate_a'],
                mod_depth_b=s['mod_depth_b'] if not s['link_channels'] else s['mod_depth_a'],
            )
            from kivymd.app import MDApp
            MDApp.get_running_app().stop_other_audio(self._engine)
            self._engine.play_free()
            self._audio_status_event = Clock.schedule_interval(self._poll_audio_fault, .1)
            self._play_btn.text = "Stoppen"
            self._play_btn.icon = "stop"
            self._play_btn.md_bg_color = [0.8, 0.2, 0.2, 1]
        except Exception as e:
            self._show_audio_status("Audioausgabe konnte nicht gestartet werden")
            print(f"Wiedergabe-Fehler: {e}")

    def _current_segment(self):
        """Collect the settings used for preview and export."""

        s = self._settings
        return PatternSegment(
            name="Generator Export",
            duration=s['duration'],
            channel_a=ChannelConfig(
                waveform=s['waveform_a'],
                frequency=s['frequency_a'],
                amplitude=s['amplitude_a'],
                duty_cycle=s['duty_cycle_a'],
            ),
            channel_b=ChannelConfig(
                waveform=s['waveform_b'] if not s['link_channels'] else s['waveform_a'],
                frequency=s['frequency_b'] if not s['link_channels'] else s['frequency_a'],
                amplitude=s['amplitude_b'] if not s['link_channels'] else s['amplitude_a'],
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
        segment = self._current_segment()
        def write_file(name):
            path = named_path("sessions", name, ".wav")
            self._exporter.export_segment(segment, path)
            return path

        ask_save_name("WAV speichern", suggest_name([segment]), write_file)
