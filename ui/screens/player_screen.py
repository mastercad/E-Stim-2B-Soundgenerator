"""
Player Screen - Session playback with real-time controls.

The heart of the app: plays sessions and allows real-time modification
of all parameters to shape the stimulation experience live.
"""

from kivy.clock import Clock
from kivy.metrics import dp

from ui.widgets.slider_scrollview import SliderFriendlyScrollView

from ui.widgets.icon_label import with_icon
from kivymd.uix.screen import MDScreen
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.label import MDLabel
from kivymd.uix.button import MDFlatButton, MDIconButton
from ui.widgets.card_container import CardBox
from kivymd.uix.slider import MDSlider
from kivymd.uix.menu import MDDropdownMenu
from kivymd.uix.progressbar import MDProgressBar

import numpy as np

from core.waveforms import WaveformType
from core.modulation import ModulationType
from core.audio_engine import AudioEngine, EngineState
from core.session import Session
from ui.widgets.waveform_display import WaveformDisplay
from ui.i18n import tr
from ui.signal_labels import modulation_name, waveform_name


class PlayerScreen(MDScreen):
    """Session player with real-time modification controls."""

    def __init__(self, stream_factory=None, playback_settings=None, **kwargs):
        super().__init__(**kwargs)
        self.name = "player"
        self._engine = AudioEngine(stream_factory=stream_factory, playback_settings=playback_settings)
        self._session = None
        self._wav_info = None
        self._update_event = None
        self._autoplay = None
        self._return_screen = "home"
        self._built = False
        self._waveform_tick = 0  # Counter to throttle waveform display updates
        self._shown_segment = None
        self._showing_live_params = False

        # Set up engine callbacks
        self._engine.set_callbacks(
            on_position_update=self._on_position_update,
            on_state_change=self._on_state_change,
            on_segment_change=self._on_segment_change,
        )

    def _open_nav(self):
        from kivymd.app import MDApp
        MDApp.get_running_app().nav_drawer.set_state("toggle")

    def on_pre_enter(self):
        previous = self.manager.transition.screen_out
        self._return_screen = previous.name if previous is not None else "home"

    def on_enter(self):
        if not self._built:
            self._build_ui()
            self._built = True
        # Start UI update timer (10 FPS is enough for transport controls)
        self._update_event = Clock.schedule_interval(self._update_ui, 1.0 / 10)

    def on_leave(self):
        self._cancel_autoplay()
        if not self._engine.is_stopped:
            self._engine.stop()
        if self._update_event:
            self._update_event.cancel()
            self._update_event = None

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
            on_release=lambda x: self.go_back(),
            theme_icon_color="Custom", icon_color=[1, 1, 1, 1],
        )
        toolbar.add_widget(back_btn)
        toolbar.add_widget(MDLabel(
            text=tr("Player"), font_style="H6", halign="center",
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
            spacing=dp(10),
            size_hint_y=None,
            adaptive_height=True,
        )

        # ─── Session Info ────────────────────────────────
        self._info_card = CardBox(
            orientation="vertical",
            padding=dp(12),
            size_hint_y=None,
            height=dp(70),
            md_bg_color=[0.12, 0.12, 0.18, 1],
            radius=[dp(8)],
        )
        self._session_name_label = MDLabel(
            text=self._session.name if self._session else tr("Keine Session geladen"),
            font_style="Subtitle1",
            size_hint_y=None, height=dp(25), max_lines=1, shorten=True,
        )
        self._info_card.add_widget(self._session_name_label)
        self._segment_label = MDLabel(
            text="",
            font_style="Caption",
            theme_text_color="Custom",
            text_color=[0.5, 0.5, 0.5, 1],
            size_hint_y=None, height=dp(20), max_lines=1, shorten=True,
        )
        self._info_card.add_widget(self._segment_label)
        content.add_widget(self._info_card)

        # ─── Waveform Display ────────────────────────────
        display_card = CardBox(
            orientation="vertical",
            padding=dp(4),
            size_hint_y=None,
            height=dp(150),
            md_bg_color=[0.1, 0.1, 0.12, 1],
            radius=[dp(8)],
        )
        self._waveform_display = WaveformDisplay(
            size_hint_y=None,
            height=dp(140),
        )
        display_card.add_widget(self._waveform_display)
        content.add_widget(display_card)

        # ─── Transport Controls ──────────────────────────
        transport = MDBoxLayout(
            size_hint_y=None, height=dp(64),
            padding=[dp(12), dp(8)], spacing=dp(12),
            md_bg_color=[0.12, 0.12, 0.15, 1],
        )

        # Progress bar + time
        progress_box = MDBoxLayout(orientation="vertical", padding=[0, dp(8), 0, 0], spacing=dp(4))
        self._progress_bar = MDProgressBar(
            value=0, max=100,
            size_hint_y=None, height=dp(8),
            color=[0.3, 0.7, 1.0, 1],
        )
        progress_box.add_widget(self._progress_bar)

        time_box = MDBoxLayout(size_hint_y=None, height=dp(20))
        self._time_current = MDLabel(
            text="00:00", font_style="Caption", halign="left",
        )
        time_box.add_widget(self._time_current)
        self._time_total = MDLabel(
            text="00:00", font_style="Caption", halign="right",
        )
        time_box.add_widget(self._time_total)
        progress_box.add_widget(time_box)
        transport.add_widget(progress_box)

        # Play/Pause/Stop buttons
        btn_box = MDBoxLayout(size_hint_x=None, width=dp(100), spacing=dp(4))
        self._play_btn = MDIconButton(
            icon="play",
            on_release=self._toggle_play,
            theme_icon_color="Custom",
            icon_color=[0.3, 0.8, 0.3, 1],
            icon_size=dp(24),
        )
        btn_box.add_widget(self._play_btn)
        self._stop_btn = MDIconButton(
            icon="stop",
            on_release=self._stop,
            theme_icon_color="Custom",
            icon_color=[0.8, 0.3, 0.3, 1],
            icon_size=dp(24),
        )
        btn_box.add_widget(self._stop_btn)
        transport.add_widget(btn_box)

        # ─── Master Controls ─────────────────────────────
        master_card = self._build_section(tr("Master"))

        # Volume
        vol_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        vol_box.add_widget(with_icon("volume-high", MDLabel(text=tr("Lautstärke"), font_style="Body2"),
                                     size_hint_x=None, width=dp(116)))
        self._vol_slider = MDSlider(min=0, max=100, value=80, size_hint_x=0.5)
        self._vol_label = MDLabel(text="80%", size_hint_x=0.2, halign="right", font_style="Caption")
        self._vol_slider.bind(value=self._on_volume_change)
        vol_box.add_widget(self._vol_slider)
        vol_box.add_widget(self._vol_label)
        master_card.add_widget(vol_box)

        # Balance
        bal_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        bal_box.add_widget(with_icon("scale-balance", MDLabel(text=tr("Balance A/B"), font_style="Body2"),
                                     size_hint_x=None, width=dp(116)))
        self._bal_slider = MDSlider(min=0, max=100, value=50, size_hint_x=0.5)
        self._bal_label = MDLabel(text=tr("Mitte"), size_hint_x=0.2, halign="right", font_style="Caption")
        self._bal_slider.bind(value=self._on_balance_change)
        bal_box.add_widget(self._bal_slider)
        bal_box.add_widget(self._bal_label)
        master_card.add_widget(bal_box)

        content.add_widget(master_card)

        # ─── Live Channel A Controls ─────────────────────
        ch_a_card = self._build_section(
            tr("Kanal A (Links)"), icon="arrow-right", title_color=(.3, .6, 1, 1),
        )

        # Frequency A
        fa_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        fa_box.add_widget(MDLabel(text=tr("Frequenz"), size_hint_x=0.34))
        self._freq_a_slider = MDSlider(min=1, max=1000, value=80, size_hint_x=0.46)
        self._freq_a_label = MDLabel(text="80 Hz", size_hint_x=0.2, halign="right", font_style="Caption")
        self._freq_a_slider.bind(value=lambda i, v: self._on_live_freq('a', v))
        fa_box.add_widget(self._freq_a_slider)
        fa_box.add_widget(self._freq_a_label)
        ch_a_card.add_widget(fa_box)

        # Amplitude A
        aa_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        aa_box.add_widget(MDLabel(text=tr("Amplitude"), size_hint_x=0.34))
        self._amp_a_slider = MDSlider(min=0, max=100, value=70, size_hint_x=0.46)
        self._amp_a_label = MDLabel(text="70%", size_hint_x=0.2, halign="right", font_style="Caption")
        self._amp_a_slider.bind(value=lambda i, v: self._on_live_amp('a', v))
        aa_box.add_widget(self._amp_a_slider)
        aa_box.add_widget(self._amp_a_label)
        ch_a_card.add_widget(aa_box)

        # Waveform A
        wa_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        wa_box.add_widget(MDLabel(text=tr("Wellenform"), size_hint_x=0.3))
        self._wf_a_btn = MDFlatButton(
            text=tr("Sinus"), size_hint_x=0.7, md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        wf_items_a = [
            {"text": waveform_name(wf), "viewclass": "OneLineListItem",
             "on_release": lambda x=wf: self._on_live_waveform('a', x)}
            for wf in [WaveformType.SINE, WaveformType.SQUARE, WaveformType.TRIANGLE,
                       WaveformType.SAWTOOTH, WaveformType.PULSE]
        ]
        self._wf_a_menu = MDDropdownMenu(caller=self._wf_a_btn, items=wf_items_a, width_mult=3)
        self._wf_a_btn.bind(on_release=lambda x: self._wf_a_menu.open())
        wa_box.add_widget(self._wf_a_btn)
        ch_a_card.add_widget(wa_box)

        # Modulation A
        ma_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        ma_box.add_widget(MDLabel(text=tr("Modulation"), size_hint_x=0.3))
        self._mod_a_btn = MDFlatButton(
            text=tr("Keine"), size_hint_x=0.7, md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        mod_items_a = [
            {"text": modulation_name(mt),
             "viewclass": "OneLineListItem",
             "on_release": lambda x=mt: self._on_live_mod('a', x)}
            for mt in ModulationType
        ]
        self._mod_a_menu = MDDropdownMenu(caller=self._mod_a_btn, items=mod_items_a, width_mult=3)
        self._mod_a_btn.bind(on_release=lambda x: self._mod_a_menu.open())
        ma_box.add_widget(self._mod_a_btn)
        ch_a_card.add_widget(ma_box)

        # Mod rate A
        mra_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        mra_box.add_widget(MDLabel(text=tr("Mod Rate"), size_hint_x=0.34, font_style="Caption"))
        self._mrate_a_slider = MDSlider(min=1, max=100, value=10, size_hint_x=0.46)
        self._mrate_a_label = MDLabel(text="1.0 Hz", size_hint_x=0.2, halign="right", font_style="Caption")
        self._mrate_a_slider.bind(value=lambda i, v: self._on_live_mod_rate('a', v))
        mra_box.add_widget(self._mrate_a_slider)
        mra_box.add_widget(self._mrate_a_label)
        ch_a_card.add_widget(mra_box)

        # Mod depth A
        mda_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        mda_box.add_widget(MDLabel(text=tr("Mod Tiefe"), size_hint_x=0.34, font_style="Caption"))
        self._mdepth_a_slider = MDSlider(min=0, max=100, value=50, size_hint_x=0.46)
        self._mdepth_a_label = MDLabel(text="50%", size_hint_x=0.2, halign="right", font_style="Caption")
        self._mdepth_a_slider.bind(value=lambda i, v: self._on_live_mod_depth('a', v))
        mda_box.add_widget(self._mdepth_a_slider)
        mda_box.add_widget(self._mdepth_a_label)
        ch_a_card.add_widget(mda_box)

        content.add_widget(ch_a_card)

        # ─── Live Channel B Controls ─────────────────────
        ch_b_card = self._build_section(
            tr("Kanal B (Rechts)"), icon="arrow-right", title_color=(1, .4, .4, 1),
        )

        # Frequency B
        fb_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        fb_box.add_widget(MDLabel(text=tr("Frequenz"), size_hint_x=0.34))
        self._freq_b_slider = MDSlider(min=1, max=1000, value=80, size_hint_x=0.46)
        self._freq_b_label = MDLabel(text="80 Hz", size_hint_x=0.2, halign="right", font_style="Caption")
        self._freq_b_slider.bind(value=lambda i, v: self._on_live_freq('b', v))
        fb_box.add_widget(self._freq_b_slider)
        fb_box.add_widget(self._freq_b_label)
        ch_b_card.add_widget(fb_box)

        # Amplitude B
        ab_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        ab_box.add_widget(MDLabel(text=tr("Amplitude"), size_hint_x=0.34))
        self._amp_b_slider = MDSlider(min=0, max=100, value=70, size_hint_x=0.46)
        self._amp_b_label = MDLabel(text="70%", size_hint_x=0.2, halign="right", font_style="Caption")
        self._amp_b_slider.bind(value=lambda i, v: self._on_live_amp('b', v))
        ab_box.add_widget(self._amp_b_slider)
        ab_box.add_widget(self._amp_b_label)
        ch_b_card.add_widget(ab_box)

        # Waveform B
        wb_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        wb_box.add_widget(MDLabel(text=tr("Wellenform"), size_hint_x=0.3))
        self._wf_b_btn = MDFlatButton(
            text=tr("Sinus"), size_hint_x=0.7, md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        wf_items_b = [
            {"text": waveform_name(wf), "viewclass": "OneLineListItem",
             "on_release": lambda x=wf: self._on_live_waveform('b', x)}
            for wf in [WaveformType.SINE, WaveformType.SQUARE, WaveformType.TRIANGLE,
                       WaveformType.SAWTOOTH, WaveformType.PULSE]
        ]
        self._wf_b_menu = MDDropdownMenu(caller=self._wf_b_btn, items=wf_items_b, width_mult=3)
        self._wf_b_btn.bind(on_release=lambda x: self._wf_b_menu.open())
        wb_box.add_widget(self._wf_b_btn)
        ch_b_card.add_widget(wb_box)

        # Modulation B
        mb_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        mb_box.add_widget(MDLabel(text=tr("Modulation"), size_hint_x=0.3))
        self._mod_b_btn = MDFlatButton(
            text=tr("Keine"), size_hint_x=0.7, md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        mod_items_b = [
            {"text": modulation_name(mt),
             "viewclass": "OneLineListItem",
             "on_release": lambda x=mt: self._on_live_mod('b', x)}
            for mt in ModulationType
        ]
        self._mod_b_menu = MDDropdownMenu(caller=self._mod_b_btn, items=mod_items_b, width_mult=3)
        self._mod_b_btn.bind(on_release=lambda x: self._mod_b_menu.open())
        mb_box.add_widget(self._mod_b_btn)
        ch_b_card.add_widget(mb_box)

        # Mod rate B
        mrb_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        mrb_box.add_widget(MDLabel(text=tr("Mod Rate"), size_hint_x=0.34, font_style="Caption"))
        self._mrate_b_slider = MDSlider(min=1, max=100, value=10, size_hint_x=0.46)
        self._mrate_b_label = MDLabel(text="1.0 Hz", size_hint_x=0.2, halign="right", font_style="Caption")
        self._mrate_b_slider.bind(value=lambda i, v: self._on_live_mod_rate('b', v))
        mrb_box.add_widget(self._mrate_b_slider)
        mrb_box.add_widget(self._mrate_b_label)
        ch_b_card.add_widget(mrb_box)

        # Mod depth B
        mdb_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        mdb_box.add_widget(MDLabel(text=tr("Mod Tiefe"), size_hint_x=0.34, font_style="Caption"))
        self._mdepth_b_slider = MDSlider(min=0, max=100, value=50, size_hint_x=0.46)
        self._mdepth_b_label = MDLabel(text="50%", size_hint_x=0.2, halign="right", font_style="Caption")
        self._mdepth_b_slider.bind(value=lambda i, v: self._on_live_mod_depth('b', v))
        mdb_box.add_widget(self._mdepth_b_slider)
        mdb_box.add_widget(self._mdepth_b_label)
        ch_b_card.add_widget(mdb_box)

        content.add_widget(ch_b_card)
        self._controls_content = content
        self._generator_controls = (ch_a_card, ch_b_card)

        scroll.add_widget(content)
        root.add_widget(scroll)
        self._audio_status = MDLabel(
            size_hint_y=None, height=0, opacity=0, halign="center",
            theme_text_color="Custom", text_color=(1, .62, .55, 1),
            font_style="Body2",
        )
        root.add_widget(self._audio_status)
        root.add_widget(transport)
        self.add_widget(root)

    def _build_section(self, title: str, *, icon=None, title_color=(.3, .7, 1, 1)) -> CardBox:
        card = CardBox(
            orientation="vertical",
            padding=dp(12),
            spacing=dp(4),
            size_hint_y=None,
            md_bg_color=[0.15, 0.15, 0.18, 1],
            radius=[dp(8)],
        )
        card.bind(minimum_height=card.setter('height'))
        label = MDLabel(
            text=title, font_style="Subtitle2",
            theme_text_color="Custom", text_color=title_color,
        )
        header = with_icon(icon, label) if icon else label
        header.size_hint_y = None
        header.height = dp(24)
        card.add_widget(header)
        return card

    # ─── Transport Controls ──────────────────────────────

    def _toggle_play(self, *args):
        self._cancel_autoplay()
        if self._engine.is_playing:
            self._engine.pause()
            if self._engine.audio_fault:
                self._show_audio_status(tr("Wiedergabe gestoppt") + f"\n{self._engine.audio_fault}")
            self._update_ui(0)
            return

        self._show_audio_status("")
        from kivymd.app import MDApp
        MDApp.get_running_app().stop_other_audio(self._engine)
        try:
            if self._engine.is_paused:
                self._engine.resume()
            elif self._wav_info:
                self._engine.play_wav(self._wav_info["filepath"])
            elif self._session:
                self._engine.play_session(self._session)
                self._vol_slider.value = self._engine.live_params.master_volume * 100
            else:
                self._engine.play_free()
            self._update_ui(0)
        except Exception as error:
            self._engine.stop()
            self._show_audio_status(tr("Audioausgabe konnte nicht gestartet werden") + f"\n{error}")

    def _stop(self, *args):
        self._cancel_autoplay()
        self._engine.stop()
        if not self._built:
            return
        self._show_audio_status("")
        self._progress_bar.value = 0
        self._time_current.text = "00:00"
        self._waveform_display.clear_data()

    def go_back(self):
        self._stop()
        self.manager.current = self._return_screen

    # ─── Live Parameter Controls ─────────────────────────

    def _on_volume_change(self, instance, value):
        self._vol_label.text = f"{int(value)}%"
        self._engine.set_master_volume(value / 100.0)

    def _on_balance_change(self, instance, value):
        balance = (value - 50) / 50.0  # Convert 0-100 to -1.0 to 1.0
        if abs(balance) < 0.05:
            self._bal_label.text = tr("Mitte")
        elif balance < 0:
            self._bal_label.text = f"A +{int(-balance * 100)}%"
        else:
            self._bal_label.text = f"B +{int(balance * 100)}%"
        self._engine.set_balance(balance)

    def _on_live_freq(self, channel, value):
        label = self._freq_a_label if channel == 'a' else self._freq_b_label
        label.text = f"{int(value)} Hz"
        if not self._showing_live_params:
            self._engine.set_frequency(channel, value)

    def _on_live_amp(self, channel, value):
        label = self._amp_a_label if channel == 'a' else self._amp_b_label
        label.text = f"{int(value)}%"
        if not self._showing_live_params:
            self._engine.set_amplitude(channel, value / 100.0)

    def _on_live_waveform(self, channel, waveform):
        btn = self._wf_a_btn if channel == 'a' else self._wf_b_btn
        menu = self._wf_a_menu if channel == 'a' else self._wf_b_menu
        btn.text = waveform_name(waveform)
        menu.dismiss()
        self._engine.set_waveform(channel, waveform)

    def _on_live_mod(self, channel, mod_type):
        btn = self._mod_a_btn if channel == 'a' else self._mod_b_btn
        menu = self._mod_a_menu if channel == 'a' else self._mod_b_menu
        btn.text = modulation_name(mod_type)
        menu.dismiss()
        self._engine.set_modulation(channel, mod_type)

    def _on_live_mod_rate(self, channel, value):
        rate = value / 10.0
        label = self._mrate_a_label if channel == 'a' else self._mrate_b_label
        label.text = f"{rate:.1f} Hz"
        if not self._showing_live_params:
            self._engine.set_modulation(
                channel,
                self._engine.live_params.mod_type_a if channel == 'a' else self._engine.live_params.mod_type_b,
                rate=rate,
            )

    def _on_live_mod_depth(self, channel, value):
        label = self._mdepth_a_label if channel == 'a' else self._mdepth_b_label
        label.text = f"{int(value)}%"
        if not self._showing_live_params:
            self._engine.set_modulation(
                channel,
                self._engine.live_params.mod_type_a if channel == 'a' else self._engine.live_params.mod_type_b,
                depth=value / 100.0,
            )

    # ─── Callbacks ──────────────────────────────────────

    def _on_position_update(self, position, segment_idx):
        """Called by engine on position update (from audio thread)."""
        pass  # UI update happens in _update_ui via Clock

    def _on_state_change(self, state):
        """Called by engine on state change."""
        pass  # Handled in _update_ui

    def _on_segment_change(self, index, segment):
        """Called when a new segment starts playing."""
        pass  # Handled in _update_ui

    def _show_audio_status(self, message):
        self._audio_status.text = message
        self._audio_status.opacity = 1 if message else 0
        self._audio_status.height = dp(44) if message else 0

    def _update_ui(self, dt):
        """Periodic UI update (called by Clock)."""
        if self._engine.is_playing and self._engine.audio_fault:
            self._engine.stop()
            self._play_btn.icon = "play"
            self._waveform_display.clear_data()
            self._show_audio_status(tr("Wiedergabe gestoppt") + f"\n{self._engine.audio_fault}")
            return
        if self._engine.is_playing and self._audio_status.height:
            self._show_audio_status("")

        # Detect session end (flag set by audio callback thread)
        if self._engine.is_playing and getattr(self._engine, '_session_finished', False):
            finished = self._engine.finish_playback()
            self._play_btn.icon = "play"
            self._waveform_display.clear_data()
            if not finished:
                self._show_audio_status(tr("Wiedergabe gestoppt") + f"\n{self._engine.audio_fault}")
                return
            self._progress_bar.value = 100
            self._time_current.text = self._time_total.text
            self._segment_label.text = tr("WAV beendet") if self._wav_info else tr("Session beendet")
            return

        # Update play button icon
        if self._engine.is_playing:
            self._play_btn.icon = "pause"
        else:
            self._play_btn.icon = "play"

        # Update progress
        if (self._session or self._wav_info) and not self._engine.is_stopped:
            total = self._engine.session_duration
            pos = self._engine.position
            if total > 0:
                self._progress_bar.value = (pos / total) * 100

            self._time_current.text = self._format_time(pos)
            self._time_total.text = self._format_time(total)
            if self._wav_info:
                self._segment_label.text = tr("WAV-Audio")

            # Update segment info
            seg = self._engine.current_segment
            if seg and seg is not self._shown_segment:
                self._shown_segment = seg
                self._sync_live_controls()
                idx = self._engine._current_segment_idx
                total_segs = len(self._session.segments)
                self._segment_label.text = (
                    tr("Segment {number}", number=f"{idx + 1}/{total_segs}") + f": {seg.name}"
                )

        # Update waveform display (only every 4th tick ≈ 2.5 FPS – visual only)
        if self._engine.is_playing:
            self._waveform_tick += 1
            if self._waveform_tick >= 4:
                self._waveform_tick = 0
                self._update_waveform_preview()

    def _sync_live_controls(self):
        params = self._engine.live_params.get_snapshot()
        self._showing_live_params = True
        try:
            for channel in ("a", "b"):
                frequency = params[f"frequency_{channel}"]
                freq_slider = getattr(self, f"_freq_{channel}_slider")
                freq_slider.max = max(1000, frequency)
                freq_slider.value = frequency
                getattr(self, f"_amp_{channel}_slider").value = params[f"amplitude_{channel}"] * 100
                getattr(self, f"_mrate_{channel}_slider").value = params[f"mod_rate_{channel}"] * 10
                getattr(self, f"_mdepth_{channel}_slider").value = params[f"mod_depth_{channel}"] * 100
                waveform = params[f"waveform_{channel}"]
                getattr(self, f"_wf_{channel}_btn").text = waveform_name(waveform)
                modulation = params[f"mod_type_{channel}"]
                getattr(self, f"_mod_{channel}_btn").text = modulation_name(modulation)
        finally:
            self._showing_live_params = False

    def _update_waveform_preview(self):
        """Show the samples submitted for playback, including channel routing."""
        stereo = self._engine.output_preview
        if stereo is not None:
            self._waveform_display.set_data(stereo[:, 0], stereo[:, 1])

    @staticmethod
    def _format_time(seconds: float) -> str:
        minutes = int(seconds // 60)
        secs = int(seconds % 60)
        return f"{minutes:02d}:{secs:02d}"

    # ─── Public API ─────────────────────────────────────

    def _cancel_autoplay(self):
        if self._autoplay is not None:
            self._autoplay.cancel()
            self._autoplay = None

    def _schedule_autoplay(self):
        self._cancel_autoplay()

        def after_layout(_):
            # Give Kivy a frame to lay out and draw the player before opening audio.
            self._autoplay = Clock.schedule_once(play_if_visible, 0)

        def play_if_visible(_):
            self._autoplay = None
            if self.manager is not None and self.manager.current_screen is self:
                self._toggle_play()

        self._autoplay = Clock.schedule_once(after_layout, 0)

    def _show_generator_controls(self, visible):
        if not self._built:
            return
        for card in self._generator_controls:
            if visible and card.parent is None:
                self._controls_content.add_widget(card)
            elif not visible and card.parent is not None:
                self._controls_content.remove_widget(card)

    def load_and_play_wav(self, info):
        """Load a saved WAV in the transport controls."""
        if not self._built:
            self._build_ui()
            self._built = True
        self._stop()
        self._session = None
        self._wav_info = info
        self._show_generator_controls(False)
        self._session_name_label.text = info["name"]
        self._segment_label.text = tr("WAV-Audio")
        self._time_total.text = info["duration"]
        self._waveform_display.clear_data()
        self._schedule_autoplay()

    def load_and_play(self, session: Session):
        """Load a session and start playing."""
        if not self._engine.is_stopped:
            self._engine.stop()
        self._session = session
        self._shown_segment = None
        self._wav_info = None
        self._show_generator_controls(True)

        if self._built:
            self._session_name_label.text = session.name
            self._time_total.text = self._format_time(session.rendered_duration)
            self._segment_label.text = f"{len(session.segments)} Segmente"

        self._schedule_autoplay()

    def load_session(self, session: Session):
        """Load a session without starting playback."""
        self._cancel_autoplay()
        if self._wav_info and not self._engine.is_stopped:
            self._engine.stop()
        self._wav_info = None
        self._show_generator_controls(True)
        self._session = session
        if self._built:
            self._session_name_label.text = session.name
            self._time_total.text = self._format_time(session.rendered_duration)
            self._segment_label.text = f"{len(session.segments)} Segmente"
