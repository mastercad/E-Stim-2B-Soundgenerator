"""A text label with a separate KivyMD Material icon."""

from kivy.metrics import dp
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.label import MDIcon


def with_icon(icon, label, **layout_options):
    row = MDBoxLayout(spacing=dp(6), **layout_options)
    glyph = MDIcon(
        icon=icon,
        size_hint=(None, None), size=(dp(20), dp(24)),
        font_size=dp(18), halign="center", pos_hint={"center_y": .5},
        theme_text_color=label.theme_text_color,
        text_color=label.text_color,
    )
    row.add_widget(glyph)
    row.add_widget(label)
    return row
