"""Show the configured Material icon on a KivyMD switch thumb."""

from kivymd.uix.selectioncontrol import MDSwitch


class IconSwitch(MDSwitch):
    def on_kv_post(self, base_widget):
        super().on_kv_post(base_widget)
        self._update_state_icon()
        self.bind(active=self._update_state)

    def _update_state(self, *_):
        self._update_state_icon()
        self._update_thumb_pos(animation=False)

    def set_icon(self, _switch, _icon):
        # Resolve the current state when KivyMD refreshes appearance.
        self._update_state_icon()

    def _update_state_icon(self, *_):
        thumb = self.ids.get("thumb")
        if thumb is None:
            return
        glyph = thumb.ids.icon
        glyph.icon = self.icon_active if self.active else self.icon_inactive
        glyph.theme_text_color = "Custom"
        glyph.text_color = self.theme_cls.text_color
