"""
Settings Screen - Application configuration.
"""

import os

from kivy.metrics import dp

from ui.widgets.slider_scrollview import SliderFriendlyScrollView

from ui.widgets.icon_label import with_icon
from kivymd.uix.screen import MDScreen
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.label import MDLabel
from kivymd.uix.button import MDIconButton
from ui.widgets.card_container import CardBox
from kivymd.uix.slider import MDSlider
from ui.widgets.icon_switch import IconSwitch
from core.audio_engine import PlaybackSettings
from ui.i18n import tr


class SettingsScreen(MDScreen):
    """Application settings screen."""

    def __init__(self, playback_settings=None, audio_config=None, version="", **kwargs):
        super().__init__(**kwargs)
        self.name = "settings"
        self._playbackSettings = playback_settings or PlaybackSettings()
        self._audioConfig = audio_config
        self._version = version
        self._built = False

    def _setAudioSetting(self, name, value):
        setattr(self._playbackSettings, name, value)
        if self._audioConfig is not None:
            self._audioConfig.set("audio", name, int(value) if isinstance(value, bool) else value)
            self._audioConfig.write()

    def _open_nav(self):
        from kivymd.app import MDApp
        MDApp.get_running_app().nav_drawer.set_state("toggle")

    def on_enter(self):
        if not self._built:
            self._build_ui()
            self._built = True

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
            text=tr("Einstellungen"), font_style="H6", halign="center",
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

        # ─── Audio Settings ──────────────────────────────
        audio_card = self._build_section(tr("Audio"))

        # Sample rate
        sr_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        sr_box.add_widget(MDLabel(text=tr("Sample Rate"), size_hint_x=0.7))
        sr_box.add_widget(MDLabel(text="44100 Hz", size_hint_x=0.3, halign="right"))
        audio_card.add_widget(sr_box)

        # Buffer size
        buf_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        buf_box.add_widget(MDLabel(text=tr("Buffer-Größe"), size_hint_x=0.43))
        buffer_size = self._playbackSettings.buffer_size
        buf_slider = MDSlider(min=256, max=4096, step=256, value=buffer_size, size_hint_x=0.37)
        buf_label = MDLabel(text=str(buffer_size), size_hint_x=0.2, halign="right", font_style="Caption")

        def updateBuffer(_, value):
            buf_label.text = str(int(value))
            self._setAudioSetting("buffer_size", int(value))

        buf_slider.bind(value=updateBuffer)
        buf_box.add_widget(buf_slider)
        buf_box.add_widget(buf_label)
        audio_card.add_widget(buf_box)

        audio_card.add_widget(MDLabel(
            text=tr("Kleinerer Buffer = schnellere Reaktion, aber mehr CPU.\n"
                 "Empfohlen: 2048 für stabile Wiedergabe."),
            font_style="Caption",
            adaptive_height=True,
            theme_text_color="Secondary",
        ))

        content.add_widget(audio_card)

        # ─── Safety Settings ─────────────────────────────
        safety_card = self._build_section(tr("Sicherheit"))

        # Max amplitude
        max_amp_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        max_amp_box.add_widget(MDLabel(text=tr("Max. Amplitude"), size_hint_x=0.43))
        max_amplitude = round(self._playbackSettings.max_amplitude * 100)
        max_amp_slider = MDSlider(min=0, max=100, step=1, value=max_amplitude, size_hint_x=0.37)
        max_amp_label = MDLabel(text=f"{max_amplitude}%", size_hint_x=0.2,
                                halign="right", font_style="Caption")

        def updateAmplitude(_, value):
            max_amp_label.text = f"{int(value)}%"
            self._setAudioSetting("max_amplitude", value / 100)

        max_amp_slider.bind(value=updateAmplitude)
        max_amp_box.add_widget(max_amp_slider)
        max_amp_box.add_widget(max_amp_label)
        safety_card.add_widget(max_amp_box)

        # Soft start
        from kivy.clock import Clock
        soft_start_box = MDBoxLayout(size_hint_y=None, height=dp(40), padding=[0, 0, dp(24), 0])
        soft_start_box.add_widget(MDLabel(text=tr("Sanfter Start (Fade-In)"), size_hint_x=0.6))
        soft_start_switch = IconSwitch(icon_active="check", icon_inactive="close")
        soft_start_box.add_widget(soft_start_switch)
        def configureSoftStart(_):
            soft_start_switch.active = self._playbackSettings.soft_start
            soft_start_switch.bind(active=lambda _, value: self._setAudioSetting("soft_start", value))

        Clock.schedule_once(configureSoftStart, 0)
        safety_card.add_widget(soft_start_box)

        safety_note = MDLabel(
            text=tr("Beginne immer mit niedriger Intensität!\n"
                 "Erhöhe die Amplitude schrittweise am E-Stim 2B Gerät."),
            font_style="Caption",
            theme_text_color="Custom",
            text_color=[1.0, 0.7, 0.3, 1],
            adaptive_height=True,
        )
        safety_row = with_icon("alert-outline", safety_note, adaptive_height=True)
        safety_card.add_widget(safety_row)

        content.add_widget(safety_card)

        # ─── Export Settings ─────────────────────────────
        export_card = self._build_section(tr("Export"))

        bit_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        bit_box.add_widget(MDLabel(text=tr("WAV Format"), size_hint_x=0.4))
        bit_box.add_widget(MDLabel(text="16-bit PCM", size_hint_x=0.6, halign="right"))
        export_card.add_widget(bit_box)

        dir_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        dir_box.add_widget(MDLabel(text=tr("Speicherort"), size_hint_x=0.43))
        dir_box.add_widget(MDLabel(
            text=tr("App-Speicher · Bibliothek") if os.environ.get("ANDROID_PRIVATE") else "./sessions/",
            size_hint_x=0.57, halign="right",
            font_style="Caption",
        ))
        export_card.add_widget(dir_box)

        content.add_widget(export_card)

        # ─── About ───────────────────────────────────────
        about_card = self._build_section(tr("Info"))
        title = f"E-Stim 2B Sound Generator {self._version}".rstrip()
        about_card.add_widget(MDLabel(
            text=title + "\n\n" + tr(
                "Erstellt individuelle Audio-Stimulationsmuster\n"
                "für das E-Stim 2B Elektrostimulationsgerät."
            ),
            font_style="Body2",
            adaptive_height=True,
            theme_text_color="Secondary",
        ))
        for mapping in (tr("Linker Audioeingang: E-Stim Kanal A"), tr("Rechter Audioeingang: E-Stim Kanal B")):
            about_card.add_widget(with_icon("arrow-right", MDLabel(
                text=mapping, font_style="Body2", theme_text_color="Secondary", adaptive_height=True,
            ), adaptive_height=True))

        content.add_widget(about_card)

        # Spacer
        content.add_widget(MDBoxLayout(size_hint_y=None, height=dp(50)))

        scroll.add_widget(content)
        root.add_widget(scroll)
        self.add_widget(root)

    def _build_section(self, title: str) -> CardBox:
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
            height=dp(28),
            theme_text_color="Custom",
            text_color=[0.3, 0.7, 1.0, 1],
        ))
        return card
