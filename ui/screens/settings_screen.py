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
from kivymd.uix.button import MDFlatButton, MDIconButton
from ui.widgets.card_container import CardBox
from kivymd.uix.slider import MDSlider
from ui.widgets.icon_switch import IconSwitch
from kivymd.uix.menu import MDDropdownMenu
from ui.i18n import tr


class SettingsScreen(MDScreen):
    """Application settings screen."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.name = "settings"
        self._built = False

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
        sr_box.add_widget(MDLabel(text=tr("Sample Rate"), size_hint_x=0.4))
        sr_btn = MDFlatButton(text="44100 Hz", size_hint_x=0.6)
        sr_box.add_widget(sr_btn)
        audio_card.add_widget(sr_box)

        # Buffer size
        buf_box = MDBoxLayout(size_hint_y=None, height=dp(50))
        buf_box.add_widget(MDLabel(text=tr("Buffer-Größe"), size_hint_x=0.43))
        buf_slider = MDSlider(min=256, max=4096, value=2048, size_hint_x=0.37)
        buf_label = MDLabel(text="2048", size_hint_x=0.2, halign="right", font_style="Caption")
        buf_slider.bind(value=lambda i, v: setattr(buf_label, 'text', str(int(v))))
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
        max_amp_slider = MDSlider(min=10, max=100, value=90, size_hint_x=0.37)
        max_amp_label = MDLabel(text="90%", size_hint_x=0.2, halign="right", font_style="Caption")
        max_amp_slider.bind(value=lambda i, v: setattr(max_amp_label, 'text', f"{int(v)}%"))
        max_amp_box.add_widget(max_amp_slider)
        max_amp_box.add_widget(max_amp_label)
        safety_card.add_widget(max_amp_box)

        # Soft start
        from kivy.clock import Clock
        soft_start_box = MDBoxLayout(size_hint_y=None, height=dp(40), padding=[0, 0, dp(24), 0])
        soft_start_box.add_widget(MDLabel(text=tr("Sanfter Start (Fade-In)"), size_hint_x=0.6))
        soft_start_switch = IconSwitch(icon_active="check", icon_inactive="close")
        soft_start_box.add_widget(soft_start_switch)
        Clock.schedule_once(lambda dt: setattr(soft_start_switch, 'active', True), 0)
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
        about_card.add_widget(MDLabel(
            text="E-Stim 2B Sound Generator v1.1.0\n\n" + tr(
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
