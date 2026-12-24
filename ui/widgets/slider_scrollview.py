"""Distinguish page scrolling from deliberate slider interaction."""

from kivy.metrics import dp
from kivy.uix.scrollview import ScrollView
from kivy.utils import platform
from kivymd.uix.slider import MDSlider


class FrequencySlider(MDSlider):
    """Track horizontal movement from the current frequency."""

    def on_touch_down(self, touch):
        if self.disabled or not self.collide_point(*touch.pos):
            return
        if touch.is_mouse_scrolling:
            return super().on_touch_down(touch)
        touch.ud[self.uid] = (touch.x, self.value_normalized)
        touch.grab(self)
        self.active = True
        return True

    def on_touch_move(self, touch):
        if touch.grab_current is self:
            origin, original = touch.ud[self.uid]
            fraction = original + (touch.x - origin) / max(1, self.width - 2 * self.padding)
            self.value_normalized = min(1, max(0, fraction))
            return True

    def on_touch_up(self, touch):
        if touch.grab_current is self:
            self.on_touch_move(touch)
            touch.ungrab(self)
            self.active = False
            return True


class SliderFriendlyScrollView(ScrollView):
    """Keep vertical touch gestures in ScrollView until their intent is known."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.scroll_type = ["bars", "content"]
        self.bar_width = dp(4)
        self.do_scroll_x = False
        self.scroll_distance = dp(12)
        self.scroll_timeout = 80

    def _slider_at(self, x, y):
        window_pos = self.to_window(x, y)
        for widget in self.walk(restrict=True):
            if isinstance(widget, MDSlider) and not widget.disabled:
                lx, ly = widget.to_widget(*window_pos, relative=True)
                if 0 <= lx <= widget.width and 0 <= ly <= widget.height:
                    return widget
        return None

    def on_touch_down(self, touch):
        if (
            platform == "android"
            and self._touch is not None
            and self._touch is not touch
            and self.collide_point(*touch.pos)
            and self._slider_at(*touch.pos) is not None
        ):
            return True
        button = getattr(touch, "button", None)
        if button in ("scrollup", "scrolldown") and self.collide_point(*touch.pos):
            slider = self._slider_at(*touch.pos)
            if slider is not None:
                step = (slider.max - slider.min) * .02
                delta = step if button == "scrollup" else -step
                slider.value = max(slider.min, min(slider.max, slider.value + delta))
                return True
        return super().on_touch_down(touch)

    def on_scroll_start(self, touch, check_children=True):
        accepted = super().on_scroll_start(touch, check_children)
        if platform == "android" and accepted and self._touch is touch:
            data = touch.ud.get(self._get_uid())
            if data is not None:
                data["gesture_origin"] = touch.pos
        return accepted

    def _change_touch_mode(self, *args):
        touch = self._touch
        if touch and "gesture_origin" in touch.ud.get(self._get_uid(), {}):
            # A stationary finger may still begin a slow vertical scroll.
            # Native ScrollView dispatches a tap on release if it never moved.
            return
        return super()._change_touch_mode(*args)

    def on_scroll_move(self, touch):
        data = touch.ud.get(self._get_uid(), {})
        origin = data.get("gesture_origin")
        if origin is not None and data["mode"] == "unknown" and not data["user_stopped"]:
            dx = abs(touch.x - origin[0])
            dy = abs(touch.y - origin[1])
            if max(dx, dy) >= self.scroll_distance:
                data["gesture_dragged"] = True
            if dx >= self.scroll_distance and dx > 1.5 * dy:
                slider = self._slider_at(*origin)
                if slider is not None and slider is self._slider_at(*touch.pos):
                    if self.effect_y:
                        self.effect_y.cancel()
                    touch.ungrab(self)
                    self._touch = None
                    self.simulate_touch_down(touch)
                    return True
        return super().on_scroll_move(touch)

    def on_scroll_stop(self, touch, check_children=True):
        data = touch.ud.get(self._get_uid(), {})
        origin = data.get("gesture_origin")
        if origin is not None and data["mode"] == "unknown":
            # A sideways drag outside a slider must not become a button tap.
            if (
                self._slider_at(*origin) is not None
                or self._slider_at(*touch.pos) is not None
                or data.get("gesture_dragged")
                or max(abs(touch.x - origin[0]), abs(touch.y - origin[1])) >= self.scroll_distance
            ):
                data["user_stopped"] = True
        return super().on_scroll_stop(touch, check_children)
