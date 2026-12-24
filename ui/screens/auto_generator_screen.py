"""
Auto-Generator Screen - Automatic session generation with parameter controls.

Allows users to:
- Set overall session parameters (duration, style, intensity curve)
- Configure frequency and waveform preferences
- Generate sessions automatically
- Preview and save generated sessions
"""

from kivy.clock import Clock
from kivy.metrics import dp

from ui.widgets.icon_switch import IconSwitch
from ui.widgets.slider_scrollview import SliderFriendlyScrollView

from kivymd.uix.screen import MDScreen
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.label import MDLabel
from kivymd.uix.button import MDIconButton, MDFillRoundFlatButton
from ui.widgets.card_container import CardBox
from kivymd.uix.slider import MDSlider
from kivymd.uix.menu import MDDropdownMenu
from kivymd.uix.chip import MDChip

from core.audio_engine import AudioEngine
from core.modulation import rampModulations
from core.session_generator import (
    SessionGenerator, GeneratorConfig, SessionStyle, IntensityCurve
)
from core.export import AudioExporter
from core.session import Session, SessionLibrary
from core.save_names import named_path, suggest_name
from ui.widgets.save_dialog import ask_save_name
from ui.i18n import segment_count, tr
from ui.signal_labels import modulation_name, waveform_name


_STYLE_LABELS = {
    SessionStyle.RELAXATION: "Entspannung",
    SessionStyle.RHYTHMIC: "Rhythmisch",
    SessionStyle.INTENSE: "Intensiv",
    SessionStyle.TEASING: "Spielerisch",
    SessionStyle.MEDITATION: "Meditation",
    SessionStyle.ADVENTURE: "Abenteuer",
    SessionStyle.MIX: "Mix",
}

_PATTERN_DESCRIPTIONS = {
    "slow": "Langsame, sanfte Pulse",
    "flow": "Fließende Wellen",
    "double": "Kurze und lange Pulse",
    "reply": "Versetzte Pulse",
    "syncopated": "Wechselnde Akzente",
    "rests": "Pulse mit klaren Pausen",
}


class AutoGeneratorScreen(MDScreen):
    """Screen for automatic session generation."""

    def __init__(self, stream_factory=None, playback_settings=None, **kwargs):
        super().__init__(**kwargs)
        self.name = "auto_generator"
        self._config = GeneratorConfig()
        self._generator = SessionGenerator()
        self._library = SessionLibrary()
        self._engine = AudioEngine(stream_factory=stream_factory, playback_settings=playback_settings)
        self._playbackEvent = None
        self._last_session = None
        self._built = False

    def _open_nav(self):
        from kivymd.app import MDApp
        MDApp.get_running_app().nav_drawer.set_state("toggle")

    def on_enter(self):
        if not self._built:
            self._build_ui()
            self._built = True

    def on_leave(self):
        if self._engine.is_playing:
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
            theme_icon_color="Custom", icon_color=[1, 1, 1, 1],
        )
        toolbar.add_widget(back_btn)
        toolbar.add_widget(MDLabel(
            text=tr("Auto-Generator"), font_style="H6", halign="center",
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
        self._scroll = SliderFriendlyScrollView()
        content = MDBoxLayout(
            orientation="vertical",
            padding=dp(12),
            spacing=dp(12),
            size_hint_y=None,
            adaptive_height=True,
        )

        # ─── Session Style ────────────────────────────────
        style_card = self._build_section(tr("Session-Stil"))

        style_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        style_box.add_widget(MDLabel(text=tr("Stil"), size_hint_x=0.3))
        self._style_btn = MDFillRoundFlatButton(
            text=tr("Rhythmisch"),
            size_hint_x=0.7,
            md_bg_color=[0.2, 0.2, 0.25, 1],
        )
        style_items = [
            {"text": tr(_STYLE_LABELS[s]), "viewclass": "OneLineListItem",
             "on_release": lambda x=s: self._set_style(x)}
            for s in SessionStyle
        ]
        self._style_menu = MDDropdownMenu(caller=self._style_btn, items=style_items, width_mult=3)
        self._style_btn.bind(on_release=lambda x: self._style_menu.open())
        style_box.add_widget(self._style_btn)
        style_card.add_widget(style_box)

        # Intensity curve
        curve_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        curve_box.add_widget(MDLabel(text=tr("Pegelverlauf"), size_hint_x=0.3))
        self._curve_btn = MDFillRoundFlatButton(
            text=tr("Automatisch"),
            size_hint_x=0.7,
            md_bg_color=[0.2, 0.2, 0.25, 1],
        )
        curve_items = [
            {"text": self._curve_label(c), "viewclass": "OneLineListItem",
             "on_release": lambda x=c: self._set_curve(x)}
            for c in IntensityCurve
        ]
        self._curve_menu = MDDropdownMenu(caller=self._curve_btn, items=curve_items, width_mult=4)
        self._curve_btn.bind(on_release=lambda x: self._curve_menu.open())
        curve_box.add_widget(self._curve_btn)
        style_card.add_widget(curve_box)

        pause_row = MDBoxLayout(
            size_hint_y=None, height=dp(42), padding=[0, 0, dp(24), 0],
        )
        pause_row.add_widget(MDLabel(text=tr("Pausensegmente einfügen")))
        self._pause_switch = IconSwitch(icon_active="check", icon_inactive="close")
        self._pause_switch.bind(active=self._set_pause_segments)
        self._update_pause_switch()
        pause_row.add_widget(self._pause_switch)
        style_card.add_widget(pause_row)
        content.add_widget(style_card)

        # ─── Duration & Intensity ─────────────────────────
        params_card = self._build_section(tr("Parameter"))

        # Duration
        dur_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        dur_box.add_widget(MDLabel(text=tr("Dauer"), font_style="Body2", size_hint_x=None, width=dp(116)))
        self._dur_slider = MDSlider(min=1, max=120, value=5, size_hint_x=0.6)
        self._dur_label = MDLabel(text=f'5 {tr("Min")}', size_hint_x=0.2, halign="right", font_style="Caption")
        self._dur_slider.bind(value=self._on_dur_change)
        dur_box.add_widget(self._dur_slider)
        dur_box.add_widget(self._dur_label)
        params_card.add_widget(dur_box)

        # Min intensity
        min_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        min_box.add_widget(MDLabel(text=tr("Min. Intensität"), font_style="Body2", size_hint_x=None, width=dp(116)))
        self._min_slider = MDSlider(min=0, max=100, value=20, size_hint_x=0.5)
        self._min_label = MDLabel(text="20%", size_hint_x=0.2, halign="right", font_style="Caption")
        self._min_slider.bind(value=lambda i, v: self._on_intensity_change('min', v))
        min_box.add_widget(self._min_slider)
        min_box.add_widget(self._min_label)
        params_card.add_widget(min_box)

        # Max intensity
        max_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        max_box.add_widget(MDLabel(text=tr("Max. Intensität"), font_style="Body2", size_hint_x=None, width=dp(116)))
        self._max_slider = MDSlider(min=0, max=100, value=90, size_hint_x=0.5)
        self._max_label = MDLabel(text="90%", size_hint_x=0.2, halign="right", font_style="Caption")
        self._max_slider.bind(value=lambda i, v: self._on_intensity_change('max', v))
        max_box.add_widget(self._max_slider)
        max_box.add_widget(self._max_label)
        params_card.add_widget(max_box)

        # Randomness
        rand_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        rand_box.add_widget(MDLabel(text=tr("Zufälligkeit"), font_style="Body2", size_hint_x=None, width=dp(116)))
        self._rand_slider = MDSlider(min=0, max=100, value=30, size_hint_x=0.6)
        self._rand_label = MDLabel(text="30%", size_hint_x=0.2, halign="right", font_style="Caption")
        self._rand_slider.bind(value=self._on_rand_change)
        rand_box.add_widget(self._rand_slider)
        rand_box.add_widget(self._rand_label)
        params_card.add_widget(rand_box)

        # Channel symmetry
        sym_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        sym_box.add_widget(MDLabel(text=tr("Kanal-Symmetrie"), font_style="Body2", size_hint_x=None, width=dp(116)))
        self._sym_slider = MDSlider(min=0, max=100, value=40, size_hint_x=0.5)
        self._sym_label = MDLabel(text="40%", size_hint_x=0.2, halign="right", font_style="Caption")
        self._sym_slider.bind(value=self._on_sym_change)
        sym_box.add_widget(self._sym_slider)
        sym_box.add_widget(self._sym_label)
        params_card.add_widget(sym_box)

        content.add_widget(params_card)

        # ─── Frequency Range ─────────────────────────────
        freq_card = self._build_section(tr("Grenzen der Audio-Trägerfrequenz"))

        fmin_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        fmin_box.add_widget(MDLabel(text=tr("Min Hz"), font_style="Body2", size_hint_x=0.3))
        self._fmin_slider = MDSlider(min=25, max=5500, step=1, value=200, size_hint_x=0.5)
        self._fmin_label = MDLabel(text="200 Hz", size_hint_x=0.2, halign="right", font_style="Caption")
        self._fmin_slider.bind(value=lambda i, v: self._on_freq_range('min', v))
        fmin_box.add_widget(self._fmin_slider)
        fmin_box.add_widget(self._fmin_label)
        freq_card.add_widget(fmin_box)

        fmax_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        fmax_box.add_widget(MDLabel(text=tr("Max Hz"), font_style="Body2", size_hint_x=0.3))
        self._fmax_slider = MDSlider(min=25, max=5500, step=1, value=800, size_hint_x=0.5)
        self._fmax_label = MDLabel(text="800 Hz", size_hint_x=0.2, halign="right", font_style="Caption")
        self._fmax_slider.bind(value=lambda i, v: self._on_freq_range('max', v))
        fmax_box.add_widget(self._fmax_slider)
        fmax_box.add_widget(self._fmax_label)
        freq_card.add_widget(fmax_box)

        content.add_widget(freq_card)

        self._result_card = self._build_section(tr("Vorschau"))
        self._result_card.opacity = 0
        self._result_card.height = 0
        self._result_card.clear_widgets()
        content.add_widget(self._result_card)

        self._scroll.add_widget(content)
        root.add_widget(self._scroll)
        self._audio_status = MDLabel(size_hint_y=None, height=0, opacity=0, halign="center",
                                     font_style="Body2")
        root.add_widget(self._audio_status)
        root.add_widget(self._build_actions())
        self.add_widget(root)

    def _build_actions(self):
        actions = MDBoxLayout(
            size_hint_y=None, height=dp(64), padding=[dp(12), dp(12)],
            spacing=dp(8), md_bg_color=[0.12, 0.12, 0.15, 1],
        )
        self._gen_btn = MDFillRoundFlatButton(
            text=tr("Generieren"), size_hint_x=1, padding=[dp(8), 0],
            md_bg_color=[0.13, 0.39, 0.68, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
            on_release=self._generate,
        )
        self._save_btn = MDFillRoundFlatButton(
            text=tr("Speichern"), size_hint_x=1, padding=[dp(8), 0],
            md_bg_color=[0.21, 0.23, 0.28, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
            on_release=self._save, disabled=True,
        )
        self._play_btn = MDFillRoundFlatButton(
            text=tr("Abspielen"), size_hint_x=1, padding=[dp(8), 0],
            md_bg_color=[0.21, 0.23, 0.28, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
            on_release=self._play, disabled=True,
        )
        actions.add_widget(self._gen_btn)
        actions.add_widget(self._save_btn)
        actions.add_widget(self._play_btn)
        return actions

    def _build_section(self, title: str) -> CardBox:
        """Build a section card with title."""
        card = CardBox(
            orientation="vertical",
            padding=dp(12),
            spacing=dp(6),
            size_hint_y=None,
            md_bg_color=[0.15, 0.15, 0.18, 1],
            radius=[dp(8)],
        )
        card.bind(minimum_height=card.setter('height'))
        card.add_widget(MDLabel(
            text=title,
            font_style="Subtitle1",
            size_hint_y=None,
            height=dp(30),
            theme_text_color="Custom",
            text_color=[0.3, 0.7, 1.0, 1],
        ))
        return card

    # ─── Event Handlers ──────────────────────────────────

    def _set_style(self, style):
        self._config.style = style
        self._style_btn.text = tr(_STYLE_LABELS[style])
        self._update_pause_switch()
        self._style_menu.dismiss()

    def _set_pause_segments(self, _switch, enabled):
        if self._config.style.allows_pause_segments:
            self._config.allow_pauses = enabled

    def _update_pause_switch(self):
        allowed = self._config.style.allows_pause_segments
        self._pause_switch.disabled = not allowed
        self._pause_switch.active = allowed and self._config.allow_pauses

    @staticmethod
    def _curve_label(curve):
        return {
            IntensityCurve.AUTOMATIC: tr("Automatisch"),
            IntensityCurve.LINEAR_UP: tr("Anstieg"),
            IntensityCurve.LINEAR_DOWN: tr("Abfall"),
            IntensityCurve.TRIANGLE: tr("Dreieck"),
            IntensityCurve.WAVE: tr("Wellen"),
            IntensityCurve.PLATEAU: tr("Plateau"),
            IntensityCurve.RANDOM: tr("Zufall"),
            IntensityCurve.ESCALATION: tr("Stufen"),
            IntensityCurve.TEASE: tr("Anstieg mit Pausen"),
        }[curve]

    def _set_curve(self, curve):
        self._config.intensity_curve = curve
        self._curve_btn.text = self._curve_label(curve)
        self._curve_menu.dismiss()

    def _on_dur_change(self, instance, value):
        self._config.total_duration = value * 60
        hours = int(value) // 60
        mins = int(value) % 60
        if hours > 0:
            self._dur_label.text = f"{hours}h {mins:02d}m" if mins else f"{hours}h"
        else:
            self._dur_label.text = f'{int(value)} {tr("Min")}'

    def _on_intensity_change(self, which, value):
        if which == 'min' and value > self._max_slider.value:
            self._max_slider.value = value
        elif which == 'max' and value < self._min_slider.value:
            self._min_slider.value = value
        low, high = self._min_slider.value, self._max_slider.value
        self._config.min_intensity = low / 100.0
        self._config.max_intensity = high / 100.0
        self._min_label.text = f"{int(low)}%"
        self._max_label.text = f"{int(high)}%"

    def _on_rand_change(self, instance, value):
        self._config.randomness = value / 100.0
        self._rand_label.text = f"{int(value)}%"

    def _on_sym_change(self, instance, value):
        self._config.channel_symmetry = value / 100.0
        self._sym_label.text = f"{int(value)}%"

    def _on_freq_range(self, which, value):
        if which == 'min' and value > self._fmax_slider.value:
            self._fmax_slider.value = value
        elif which == 'max' and value < self._fmin_slider.value:
            self._fmin_slider.value = value
        lo, hi = self._fmin_slider.value, self._fmax_slider.value
        self._config.freq_range = (lo, hi)
        self._fmin_label.text = f"{lo:.0f} Hz"
        self._fmax_label.text = f"{hi:.0f} Hz"

    def _generate(self, *args):
        """Generate a new session."""
        self._stop_playback()
        self._config.session_name = tr(_STYLE_LABELS[self._config.style])
        self._last_session = self._generator.generate(self._config)
        for segment in self._last_session.segments:
            name, marker, index = segment.name.rpartition(" (")
            segment.name = f"{tr(name)}{marker}{index}" if marker else tr(segment.name)
        self._show_result()

        for button in (self._save_btn, self._play_btn):
            button.disabled = False

    def _show_result(self, expanded=False, details=False):
        session = self._last_session
        card = self._result_card
        card.clear_widgets()
        card.opacity = 1
        card.add_widget(MDLabel(
            text=session.name, font_style="H6", size_hint_y=None, height=dp(28),
            shorten=True, shorten_from="right", max_lines=1,
        ))
        meta = f"{session.total_duration_formatted}  ·  {segment_count(len(session.segments))}"
        card.add_widget(MDLabel(
            text=meta, theme_text_color="Secondary", font_style="Body2",
            size_hint_y=None, height=dp(24),
        ))
        card.add_widget(MDFillRoundFlatButton(
            text=tr("WAV exportieren"),
            on_release=self._export_wav,
        ))
        card.add_widget(MDFillRoundFlatButton(text=tr("Player"), on_release=self._openPlayer))
        card.add_widget(MDFillRoundFlatButton(
            text=tr("Technische Details ausblenden") if details else tr("Technische Details anzeigen"),
            md_bg_color=[.21, .23, .28, 1], theme_text_color="Custom",
            text_color=(1, 1, 1, 1),
            on_release=lambda *_: self._show_result(expanded, not details),
        ))
        limit = 15 if expanded else 5
        for segment in session.segments[:limit]:
            self._add_result_row(card, segment, details, session.allow_pulse_rests)

        remaining = min(15, len(session.segments)) - limit
        if remaining > 0:
            card.add_widget(MDFillRoundFlatButton(
                text=tr("Weitere {count} anzeigen", count=remaining), md_bg_color=[.21, .23, .28, 1],
                theme_text_color="Custom", text_color=(1, 1, 1, 1),
                on_release=lambda *_: self._show_result(expanded=True, details=details),
            ))
        elif expanded and len(session.segments) > limit:
            card.add_widget(MDLabel(
                text=tr("{visible} von {total} Segmenten in der Vorschau", visible=limit, total=len(session.segments)),
                theme_text_color="Secondary", font_style="Caption",
                size_hint_y=None, height=dp(24),
            ))

    @staticmethod
    def _add_result_row(card, segment, details, allow_pulse_rests):
        row = CardBox(
            orientation="vertical", size_hint_y=None,
            padding=[dp(10), dp(5)], bg_color=[.18, .18, .22, 1],
        )
        row.bind(minimum_height=row.setter("height"))
        header = MDBoxLayout(size_hint_y=None, height=dp(26))
        header.add_widget(MDLabel(
            text=segment.name, font_style="Subtitle2", shorten=True, shorten_from="right", max_lines=1,
        ))
        header.add_widget(MDLabel(
            text=f"{segment.duration:.0f} s", halign="right",
            theme_text_color="Secondary", font_style="Caption",
            size_hint_x=None, width=dp(44),
        ))
        row.add_widget(header)

        if segment.is_pause:
            card.add_widget(row)
            return
        description = _PATTERN_DESCRIPTIONS.get(segment.pulse_pattern)
        if description:
            description = tr(description)
        if segment.pulse_pattern == "rests" and not allow_pulse_rests:
            description = tr("Pulse mit leisen Zwischenphasen")
        if description is None:
            description = tr("Sanfter Einstieg") if segment.use_envelope else tr("Gleichmäßiger Verlauf")
            if segment.gain_contour:
                description += " · " + tr("An- und Abschwellen")
        modeA, modeB = segment.modulation_a.mod_type, segment.modulation_b.mod_type
        if modeA in rampModulations or modeB in rampModulations:
            description = f"A · {modulation_name(modeA)} / B · {modulation_name(modeB)}"
        channelA, channelB = segment.channel_a, segment.channel_b
        if channelA.end_frequency is not None and channelB.end_frequency is not None:
            deltaA = channelA.end_frequency - channelA.frequency
            deltaB = channelB.end_frequency - channelB.frequency
            if deltaA * deltaB < 0:
                description += " · " + tr("Gegenläufige Tonhöhe")
        if segment.channel_sequence:
            routing = tr("Stereo und A/B-Wechsel") if "stereo" in segment.channel_sequence else tr("A/B-Wechsel")
            description += f" · {routing}"
        label = MDLabel(
            text=description, font_style="Body2", theme_text_color="Secondary", size_hint_y=None,
        )
        label.bind(
            width=lambda widget, width: setattr(widget, "text_size", (width, None)),
            texture_size=lambda widget, size: setattr(widget, "height", size[1] + dp(4)),
        )
        row.add_widget(label)

        if details:
            for letter, channel in zip(("A", "B"), (segment.channel_a, segment.channel_b)):
                frequency = f"{channel.frequency:.0f}"
                if channel.end_frequency is not None and round(channel.end_frequency) != round(channel.frequency):
                    frequency = tr("{start} bis {end}", start=frequency, end=f"{channel.end_frequency:.0f}")
                row.add_widget(MDLabel(
                    text=f'{tr("Kanal {channel}", channel=letter)} · {waveform_name(channel.waveform)} · {frequency} Hz',
                    font_style="Caption", theme_text_color="Secondary",
                    size_hint_y=None, height=dp(20),
                ))
        card.add_widget(row)

    def _save(self, *args):
        """Save the generated session."""
        if self._last_session:
            session = Session.from_dict(self._last_session.to_dict())

            def write_file(name):
                path = named_path(self._library.sessions_dir, name, ".json")
                session.name = path.stem
                self._library.save_session(session, path.name)
                return path

            ask_save_name(tr("Session speichern"), suggest_name(session.segments, session.name, translate=tr), write_file)

    def _export_wav(self, *args):
        if self._last_session:
            session = Session.from_dict(self._last_session.to_dict())

            def write_file(name):
                path = named_path(self._library.sessions_dir, name, ".wav")
                AudioExporter(session.sample_rate).export_session(session, path)
                return path

            ask_save_name(tr("WAV speichern"), suggest_name(session.segments, session.name, translate=tr), write_file)

    def _play(self, *args):
        if self._engine.is_playing:
            self._stop_playback()
            return
        if not self._last_session:
            return
        from kivymd.app import MDApp
        MDApp.get_running_app().stop_other_audio(self._engine)
        self._showAudioStatus("")
        try:
            self._engine.play_session(self._last_session)
        except Exception as error:
            self._engine.stop()
            self._showAudioStatus(tr("Audioausgabe konnte nicht gestartet werden") + f"\n{error}")
            return
        self._play_btn.text = tr("Stoppen")
        self._playbackEvent = Clock.schedule_interval(self._checkPlayback, .1)

    def _showAudioStatus(self, message):
        self._audio_status.text = message
        self._audio_status.opacity = 1 if message else 0
        self._audio_status.height = dp(44) if message else 0

    def _checkPlayback(self, _dt):
        if self._engine.audio_fault or self._engine.playback_finished:
            if not self._engine.audio_fault:
                self._engine.finish_playback()
            self._stop_playback()
            if self._engine.audio_fault:
                self._showAudioStatus(tr("Wiedergabe gestoppt") + f"\n{self._engine.audio_fault}")

    def _stop_playback(self):
        if self._playbackEvent is not None:
            self._playbackEvent.cancel()
            self._playbackEvent = None
        if not self._engine.is_stopped:
            self._engine.stop(fade=True)
        self._play_btn.text = tr("Abspielen")
        self._showAudioStatus("")

    def _openPlayer(self, *args):
        if self._last_session:
            self._stop_playback()
            player = self.manager.get_screen("player")
            player.load_and_play(self._last_session)
            self.manager.current = "player"
