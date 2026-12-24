"""Editable frequency limits and sweep direction."""

from math import isfinite

from kivy.metrics import dp
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.button import MDFlatButton
from kivymd.uix.label import MDLabel
from kivymd.uix.textfield import MDTextField

from ui.i18n import decimal, tr


class FrequencySweep(MDBoxLayout):
    def __init__(self, slider, endpoint, onChange):
        super().__init__(orientation="vertical", adaptive_height=True, spacing=dp(4))
        self._slider = slider
        self._onChange = onChange
        self._syncingFirst = False
        self._direction = 0 if endpoint is None or endpoint == slider.value else (1 if endpoint > slider.value else -1)
        self.add_widget(MDLabel(text=tr("Frequenzverlauf"), font_style="Body2", size_hint_y=None, height=dp(24)))
        row = MDBoxLayout(size_hint_y=None, height=dp(38), spacing=dp(4))
        self.buttons = {}
        for direction, title in ((0, "Konstant"), (1, "Ansteigen"), (-1, "Abfallen")):
            button = MDFlatButton(
                text=tr(title), font_size=dp(12), size_hint_x=1, padding=[dp(4), 0],
                theme_text_color="Custom", text_color=(1, 1, 1, 1),
                on_release=lambda _, selected=direction: self.selectDirection(selected),
            )
            row.add_widget(button)
            self.buttons[direction] = button
        self.add_widget(row)
        self._inputRow = MDBoxLayout(size_hint_y=None, height=dp(52), spacing=dp(8))
        self.first = MDTextField(text=str(slider.value), hint_text=tr("Frequenz 1 (Hz)"), mode="rectangle")
        self.endpoint = MDTextField(text=str(endpoint) if endpoint is not None else "",
                                    hint_text=tr("Frequenz 2 (Hz)"), mode="rectangle")
        self._inputRow.add_widget(self.first)
        self._inputRow.add_widget(self.endpoint)
        self.add_widget(self._inputRow)
        self.summary = MDLabel(font_style="Caption", size_hint_y=None, height=dp(24))
        self.add_widget(self.summary)
        self.endpoint.bind(text=self._changed)
        self.first.bind(text=self._firstEdited)
        self._slider.bind(value=self._sliderMoved)
        self._refresh()

    def limits(self):
        if self._direction == 0:
            return self._slider.value, None
        first = self._value(self.first)
        second = self._value(self.endpoint)
        if first is None or second is None or first == second:
            return None
        low, high = sorted((first, second))
        return (low, high) if self._direction > 0 else (high, low)

    @staticmethod
    def _value(field):
        try:
            value = float(field.text.strip().replace(",", "."))
        except ValueError:
            return None
        return value if isfinite(value) and value >= 1 else None

    def selectDirection(self, direction):
        self._direction = direction
        self._changed()

    def copyFrom(self, source):
        self._direction = source._direction
        self.first.text = source.first.text
        self.endpoint.text = source.endpoint.text
        self._refresh()

    def _firstEdited(self, *_):
        value = self._value(self.first)
        if value is not None and value != self._slider.value:
            self._syncingFirst = True
            try:
                self._slider.max = max(self._slider.max, value)
                self._slider.value = value
            finally:
                self._syncingFirst = False
        self._changed()

    def _sliderMoved(self, _, value):
        if not self._syncingFirst:
            text = str(value)
            if self.first.text != text:
                self.first.text = text
            else:
                self._changed()

    def _changed(self, *_):
        self._refresh()
        self._onChange()

    def _refresh(self, *_):
        active = self._direction != 0
        self._inputRow.height = dp(52) if active else 0
        self._inputRow.opacity = int(active)
        self._inputRow.disabled = not active
        for direction, button in self.buttons.items():
            button.md_bg_color = (.13, .39, .68, 1) if self._direction == direction else (.20, .22, .28, 1)
        limits = self.limits()
        self.first.error = active and bool(self.first.text.strip()) and self._value(self.first) is None
        self.endpoint.error = active and bool(self.endpoint.text.strip()) and (
            self._value(self.endpoint) is None or self._value(self.first) == self._value(self.endpoint)
        )
        if limits is None:
            self.summary.text = tr("Zwei unterschiedliche Frequenzen eingeben")
            return
        start, end = limits
        startText = decimal(f"{start:.4g}")
        self.summary.text = f"{startText} Hz"
        if end is not None:
            self.summary.text += f" → {decimal(f'{end:.4g}')} Hz"
