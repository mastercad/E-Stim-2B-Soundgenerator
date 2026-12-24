#!/usr/bin/env python3
"""
E-Stim 2B Sound Generator
==========================

Cross-platform application for generating custom audio stimulation
patterns for the E-Stim 2B electrostimulation device.

Left channel  → E-Stim Channel A
Right channel → E-Stim Channel B

Usage:
    python main.py
"""

import os
import sys
from collections import deque
from time import monotonic

# Ensure the project root is on the Python path
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# ─── Kivy Configuration (must be set before importing kivy) ──────────
os.environ.setdefault("KIVY_LOG_LEVEL", "info")
if "ANDROID_ARGUMENT" in os.environ:
    os.environ.setdefault("SDL_ANDROID_TRAP_BACK_BUTTON", "1")

from kivy.config import Config
Config.set("graphics", "width", "420")
Config.set("graphics", "height", "750")
Config.set("graphics", "resizable", "1")
Config.set("graphics", "allow_screensaver", "0")
Config.set("graphics", "minimum_width", "360")
Config.set("graphics", "minimum_height", "600")
Config.set("input", "mouse", "mouse,multitouch_on_demand")

# ─── KivyMD App ──────────────────────────────────────────────────────
from kivy.lang import Builder
from kivy.core.window import Window
from kivy.uix.modalview import ModalView
from kivy.uix.screenmanager import ScreenManager, NoTransition
from kivy.utils import platform

from kivymd.app import MDApp
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.button import MDFlatButton, MDRaisedButton
from kivymd.uix.dialog import MDDialog
from kivymd.uix.navigationdrawer import MDNavigationLayout, MDNavigationDrawer
from kivymd.uix.list import OneLineIconListItem, IconLeftWidget
from kivymd.uix.label import MDLabel
from kivymd.uix.menu import MDDropdownMenu

# Import screens
from core.audio_output import SharedAudioOutput
from ui.screens.home_screen import HomeScreen
from ui.screens.generator_screen import GeneratorScreen
from ui.screens.session_builder_screen import SessionBuilderScreen
from ui.screens.auto_generator_screen import AutoGeneratorScreen
from ui.screens.player_screen import PlayerScreen
from ui.screens.library_screen import LibraryScreen
from ui.screens.settings_screen import SettingsScreen
from ui.i18n import configure, configure_fonts, system_languages, tr


class ContentNavigationDrawer(MDBoxLayout):
    """Content for the navigation drawer."""
    pass


class EStimSoundGeneratorApp(MDApp):
    """Main application class."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._audio_output = SharedAudioOutput()
        self._pending_android_backs = deque()
        self.title = "E-Stim 2B Sound Generator"
        self.icon = ""  # TODO: Add app icon

    def build(self):
        configure(system_languages())
        configure_fonts(self.theme_cls)

        # Theme configuration
        self.theme_cls.theme_style = "Dark"
        self.theme_cls.primary_palette = "Blue"
        self.theme_cls.accent_palette = "Cyan"
        self.theme_cls.material_style = "M3"

        # Load KV design file
        kv_path = os.path.join(PROJECT_ROOT, "ui", "app.kv")
        if os.path.exists(kv_path):
            Builder.load_file(kv_path)

        # Build the root layout
        root = self._build_root()

        # Create required directories
        self._ensure_directories()

        return root

    def _build_root(self):
        """Build the root widget with navigation drawer and screen manager."""

        # Root: nav layout (no global toolbar — each screen has its own)
        root_box = MDBoxLayout(orientation="vertical")

        # Navigation layout (requires ScreenManager + MDNavigationDrawer as children)
        nav_layout = MDNavigationLayout()

        # Screen Manager
        self.sm = ScreenManager(transition=NoTransition())

        # Register all screens
        self.sm.add_widget(HomeScreen())
        self.sm.add_widget(GeneratorScreen(stream_factory=self._audio_output.open))
        self.sm.add_widget(SessionBuilderScreen(stream_factory=self._audio_output.open))
        self.sm.add_widget(AutoGeneratorScreen())
        self.sm.add_widget(PlayerScreen(stream_factory=self._audio_output.open))
        self.sm.add_widget(LibraryScreen())
        self.sm.add_widget(SettingsScreen())

        nav_layout.add_widget(self.sm)

        # Navigation Drawer
        self.nav_drawer = MDNavigationDrawer(
            radius=[0, 16, 16, 0],
        )

        drawer_content = MDBoxLayout(
            orientation="vertical",
            padding="8dp",
            spacing="4dp",
        )

        # Drawer Header
        header = MDBoxLayout(
            orientation="vertical",
            size_hint_y=None,
            height="100dp",
            padding=["12dp", "20dp", "12dp", "8dp"],
        )
        header.add_widget(MDLabel(
            text="E-Stim 2B",
            font_style="H6",
            size_hint_y=None,
            height="36dp",
        ))
        header.add_widget(MDLabel(
            text="Sound Generator v1.1.0",
            font_style="Caption",
            theme_text_color="Custom",
            text_color=[0.5, 0.5, 0.5, 1],
            size_hint_y=None,
            height="24dp",
        ))
        drawer_content.add_widget(header)

        # Navigation items
        nav_items = [
            ("home", "home", tr("Startseite")),
            ("generator", "sine-wave", tr("Generator")),
            ("session_builder", "playlist-music", tr("Sessions")),
            ("auto_generator", "auto-fix", tr("Auto-Generator")),
            ("player", "play-circle", tr("Player")),
            ("library", "folder-music", tr("Bibliothek")),
            ("settings", "cog", tr("Einstellungen")),
        ]

        from kivymd.uix.list import MDList
        from kivy.uix.scrollview import ScrollView

        scroll = ScrollView()
        nav_list = MDList()

        for screen_name, icon_name, label in nav_items:
            item = OneLineIconListItem(
                text=label,
                on_release=lambda x, sn=screen_name: self._navigate_to(sn),
            )
            item.add_widget(IconLeftWidget(icon=icon_name))
            nav_list.add_widget(item)

        scroll.add_widget(nav_list)
        drawer_content.add_widget(scroll)

        self.nav_drawer.add_widget(drawer_content)
        nav_layout.add_widget(self.nav_drawer)

        root_box.add_widget(nav_layout)
        return root_box

    def _toggle_nav(self):
        """Toggle navigation drawer open/close."""
        self.nav_drawer.set_state("toggle")

    def _navigate_to(self, screen_name: str):
        """Navigate to a screen and close the drawer."""
        self.sm.current = screen_name
        self.nav_drawer.set_state("close")

    def _ensure_directories(self):
        """Create required directories if they don't exist."""
        dirs = [
            os.path.join(PROJECT_ROOT, "presets"),
            os.path.join(PROJECT_ROOT, "assets"),
        ]
        for d in dirs:
            os.makedirs(d, exist_ok=True)

    def stop_other_audio(self, active_engine):
        """Keep two screens from playing through the same output concurrently."""
        for screen in self.sm.screens:
            engine = getattr(screen, "_engine", None)
            if engine is not None and engine is not active_engine and engine.is_playing:
                stop = getattr(screen, "_stop_playback", engine.stop)
                stop()

    def on_start(self):
        if platform == "android":
            from ui.android_insets import configure_android_window

            Window.bind(on_keyboard=self._on_android_keyboard)
            configure_android_window(self._on_android_system_back)

    def _on_android_keyboard(self, _window, key, *_args):
        if key == 27:
            self._dispatch_android_back("keyboard")
            return True
        return False

    def _on_android_system_back(self):
        self._dispatch_android_back("system")

    def _dispatch_android_back(self, source):
        now = monotonic()
        pending = self._pending_android_backs
        while pending and now - pending[0][1] >= .25:
            pending.popleft()
        # SDL's Escape and Android's Back callback can deliver the same press.
        if pending and pending[0][0] != source:
            pending.popleft()
            return
        pending.append((source, now))
        self.navigate_back()

    def navigate_back(self):
        for widget in Window.children:
            if isinstance(widget, MDDropdownMenu):
                widget.dismiss()
                return
            if isinstance(widget, ModalView):
                if widget.auto_dismiss:
                    widget.dismiss()
                return
        if self.nav_drawer.status != "closed":
            self.nav_drawer.set_state("close")
        elif self.sm.current == "player":
            self.sm.current_screen.go_back()
        elif self.sm.current != "home":
            self.sm.current = "home"
        else:
            self._confirm_exit()

    def _confirm_exit(self):
        def exit_app(*_):
            dialog.dismiss()
            self.stop()

        dialog = MDDialog(
            title=tr("App beenden?"),
            auto_dismiss=False,
            buttons=[
                MDFlatButton(
                    text=tr("Abbrechen"), theme_text_color="Custom", text_color=(1, 1, 1, 1),
                    on_release=lambda *_: dialog.dismiss(),
                ),
                MDRaisedButton(
                    text=tr("Beenden"), md_bg_color=(0.13, 0.39, 0.68, 1),
                    theme_text_color="Custom", text_color=(1, 1, 1, 1),
                    on_release=exit_app,
                ),
            ],
        )
        dialog.open()

    def on_stop(self):
        """Clean up when app closes."""
        if platform == "android":
            Window.unbind(on_keyboard=self._on_android_keyboard)
        # Stop any running audio engines in screens
        for screen in self.sm.screens:
            if hasattr(screen, '_engine') and screen._engine is not None:
                try:
                    screen._engine.stop()
                except Exception:
                    pass
        self._audio_output.close()


def main():
    """Application entry point."""
    print("=" * 50)
    print("  E-Stim 2B Sound Generator v1.1.0")
    print("  Cross-Platform Audio Stimulation Tool")
    print("=" * 50)
    print()
    print("⚠  SICHERHEITSHINWEIS:")
    print("   Beginne IMMER mit niedriger Intensität!")
    print("   Erhöhe die Stärke langsam am E-Stim 2B Gerät.")
    print()

    app = EStimSoundGeneratorApp()
    app.run()


if __name__ == "__main__":
    main()
