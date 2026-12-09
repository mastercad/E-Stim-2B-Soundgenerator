"""Material action button with a fixed-width icon slot."""

from kivy.metrics import dp
from kivymd.uix.button import MDFillRoundFlatIconButton


class CompactIconButton(MDFillRoundFlatIconButton):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        icon = self.ids.lbl_ic
        icon.width = dp(24)
        icon.text_size = (dp(24), None)
        icon.halign = "center"
        self.set_icon_color()
