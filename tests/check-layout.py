"""Render each app screen and its key states at a given phone width and locale."""

import argparse
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from main import EStimSoundGeneratorApp
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.uix.scrollview import ScrollView
from kivymd.uix.button import BaseButton
from kivymd.uix.label import MDIcon, MDLabel

from core.patterns import PatternSegment
from core.modulation import ModulationType
from core.session import Session, SessionLibrary
from ui.screens.home_screen import MenuCard


STATES = (
    ("home", None), ("home", "drawer"), ("home", "exit"),
    ("generator", None), ("generator", "controls"), ("generator", "save"),
    ("session_builder", None), ("session_builder", "editor"),
    ("session_builder", "editor-b"), ("session_builder", "editor-segment"),
    ("auto_generator", None), ("auto_generator", "result"),
    ("player", None), ("player", "controls"),
    ("library", None), ("library", "saved"), ("library", "delete"),
    ("settings", None), ("settings", "about"),
)


class LayoutCheck(EStimSoundGeneratorApp):
    def __init__(self, width, screenshots):
        super().__init__()
        self.test_width = width
        self.screenshots = screenshots
        self.states = iter(STATES)
        self.issues = []

    def on_start(self):
        Window.minimum_width = 1
        Window.size = (int(dp(self.test_width)), int(dp(720)))
        self.saved_session = Session(name="Stereo A/B", segments=[PatternSegment(duration=5)])
        Clock.schedule_once(self.display, .25)

    def display(self, _dt):
        state = next(self.states, None)
        if state is None:
            self.stop()
            return
        name, self.variant = state
        self.sm.current = name
        Clock.schedule_once(self.prepare, .12)

    def prepare(self, _dt):
        screen = self.sm.current_screen
        if self.variant in ("editor", "editor-b", "editor-segment"):
            screen._add_segment()
            editor = screen._edit_segment(screen._session.segments[0])
            if self.variant == "editor-b":
                editor.content_cls.selectTab("b")
                editor.content_cls.channels["b"].selectMode(ModulationType.RAMP_DOWN)
                sweep = editor.content_cls.channels["b"].frequencySweep
                sweep.selectDirection(-1)
                sweep.endpoint.text = "400"
            elif self.variant == "editor-segment":
                editor.content_cls.selectTab("segment")
        elif self.variant == "save":
            screen._export_wav()
        elif self.variant == "result":
            screen._config.total_duration = 20
            screen._generate()
            screen._show_result(expanded=True, details=True)
        elif self.variant == "exit":
            self._confirm_exit()
        elif self.variant == "drawer":
            self.nav_drawer.set_state("open", animation=False)
        elif self.variant in ("saved", "delete"):
            library = SessionLibrary()
            if self.variant == "saved":
                library.save_session(self.saved_session, "layout-check.json")
                screen._refresh_list()
            else:
                screen._confirm_delete(library.list_sessions()[0])
        if self.variant in ("controls", "result", "about"):
            scroll = next(widget for widget in screen.walk(restrict=True) if isinstance(widget, ScrollView))
            scroll.scroll_y = 0
        is_editor = self.variant in ("editor", "editor-b", "editor-segment")
        delay = 2.4 if self.screenshots and is_editor else .5 if is_editor else .28
        Clock.schedule_once(self.inspect, delay)

    def inspect(self, _dt):
        screen = self.sm.current_screen
        dialog = next((child for child in Window.children if hasattr(child, "buttons")), None)
        tree = self.nav_drawer if self.variant == "drawer" else dialog or screen
        state = f"{screen.name}/{self.variant or 'default'}"
        cards = []
        for widget in tree.walk(restrict=True):
            if isinstance(widget, MenuCard):
                cards.append(widget)
                for upper, lower in zip(widget.children[1:], widget.children):
                    if upper.y - lower.top < dp(6):
                        self.issues.append(f"{state}: {widget.screen_name} tile text overlaps")
            if not isinstance(widget, (MDLabel, BaseButton)) or isinstance(widget, MDIcon) or not widget.text:
                continue
            node = widget
            while node is not tree and node.opacity:
                node = node.parent
            if not node.opacity:
                continue
            if isinstance(widget, MDLabel) and widget.texture_size[1] > widget.height + dp(2):
                self.issues.append(f"{state}: text taller than its label: {widget.text!r}")
            if isinstance(widget, BaseButton) and "lbl_txt" in widget.ids:
                if widget.ids.lbl_txt.texture_size[0] > widget.width + dp(2):
                    self.issues.append(f"{state}: button text wider than its button: {widget.text!r}")
                if widget.to_window(widget.right, widget.y)[0] > Window.width + dp(2):
                    self.issues.append(f"{state}: button extends off-screen: {widget.text!r}")
        if cards and len({round(card.height) for card in cards}) != 1:
            self.issues.append(f"{state}: grid tiles have different heights")
        if self.screenshots:
            Window.screenshot(name=str(self.screenshots / state.replace("/", "-")) + ".png")
        print(f"Checked {state} at {self.test_width} dp")
        if dialog:
            dialog.dismiss(animation=False)
        if self.variant == "drawer":
            self.nav_drawer.set_state("close", animation=False)
        Clock.schedule_once(self.display, .09)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("locale")
    parser.add_argument("width", type=int)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    screenshots = args.screenshots.resolve() if args.screenshots else None
    if screenshots:
        screenshots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as workdir, patch("main.system_languages", return_value=[args.locale]):
        previous_dir = Path.cwd()
        try:
            os.chdir(workdir)
            app = LayoutCheck(args.width, screenshots)
            app.run()
        finally:
            os.chdir(previous_dir)
    if app.issues:
        raise SystemExit("\n".join(app.issues))


if __name__ == "__main__":
    main()
