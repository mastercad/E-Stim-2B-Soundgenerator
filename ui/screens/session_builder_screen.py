"""
Session Builder Screen - Create sessions by arranging pattern segments.

Allows users to:
- Add, remove, reorder segments
- Configure each segment individually
- Set transitions between segments
- Preview and save sessions
"""

from copy import deepcopy
from uuid import uuid4

from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from ui.widgets.slider_scrollview import SliderFriendlyScrollView

from ui.widgets.icon_label import with_icon
from kivymd.uix.screen import MDScreen
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.label import MDLabel
from kivymd.uix.button import MDRaisedButton, MDFlatButton, MDIconButton
from ui.widgets.card_container import CardBox
from kivymd.uix.dialog import MDDialog
from kivymd.uix.textfield import MDTextField
from kivymd.uix.slider import MDSlider
from kivymd.uix.menu import MDDropdownMenu
from kivymd.uix.list import OneLineListItem


from core.audio_engine import AudioEngine
from core.waveforms import WaveformType
from core.modulation import ModulationType, ModulationParams
from core.save_names import named_path, suggest_name
from ui.widgets.save_dialog import ask_save_name
from core.patterns import PatternSegment, ChannelConfig, TransitionType, create_preset_patterns
from core.session import Session, SessionLibrary
from ui.i18n import decimal, segment_count, tr
from ui.signal_labels import modulation_name, waveform_name


_TRANSITION_NAMES = {
    TransitionType.INSTANT: "Direkt",
    TransitionType.CROSSFADE: "Überblenden",
    TransitionType.FADE_OUT_IN: "Aus- und einblenden",
}


class SegmentEditorDialog(MDDialog):
    def update_width(self, *_):
        # The dialog's width is independent of the height of its form.
        self.width = min(dp(440), Window.width - dp(32))


class SegmentCard(CardBox):
    """Card representing a single segment in the session timeline."""

    def __init__(self, segment: PatternSegment, index: int,
                 on_edit=None, on_delete=None, on_move_up=None, on_move_down=None,
                 on_duplicate=None, on_preview=None,
                 **kwargs):
        super().__init__(**kwargs)
        self.segment = segment
        self.index = index
        self._on_edit = on_edit
        self._on_delete = on_delete
        self._on_move_up = on_move_up
        self._on_move_down = on_move_down
        self._on_duplicate = on_duplicate
        self._on_preview = on_preview

        self.orientation = "vertical"
        self.padding = dp(8)
        self.spacing = dp(4)
        self.size_hint_y = None
        self.bind(minimum_height=self.setter("height"))
        self.bg_color = [0.15, 0.15, 0.2, 1]
        self.radius = [dp(8)]

        self._build_ui()

    def _build_ui(self):
        # Header row
        header = MDBoxLayout(size_hint_y=None, height=dp(30))
        header.add_widget(MDLabel(
            text=f"#{self.index + 1}",
            font_style="Caption",
            size_hint_x=None, width=dp(36),
            theme_text_color="Custom",
            text_color=[0.5, 0.5, 0.5, 1],
        ))
        header.add_widget(MDLabel(
            text=self.segment.name,
            font_style="Subtitle2", shorten=True, shorten_from="right",
        ))
        header.add_widget(MDLabel(
            text=f"{self.segment.duration:.2f} s" if self.segment.is_pause else f"{self.segment.duration:.0f}s",
            font_style="Caption",
            size_hint_x=None, width=dp(52),
            halign="right",
        ))

        self.add_widget(header)
        actions = MDBoxLayout(size_hint_y=None, height=dp(46))
        self.preview_button = MDIconButton(
            icon="play", icon_size=dp(20),
            on_release=lambda *_: self._on_preview(self.segment),
            disabled=self.segment.is_pause,
            theme_icon_color="Custom", icon_color=[0.35, 0.8, 1, 1],
        )
        actions.add_widget(self.preview_button)
        for icon, callback, color in (
            ("arrow-up", lambda: self._on_move_up(self.segment.id), (.7, .7, .7, 1)),
            ("arrow-down", lambda: self._on_move_down(self.segment.id), (.7, .7, .7, 1)),
            ("pencil", lambda: self._on_edit(self.segment), (.3, .7, 1, 1)),
            ("content-copy", lambda: self._on_duplicate(self.segment.id), (.5, .8, .3, 1)),
            ("delete", lambda: self._on_delete(self.segment.id), (1, .3, .3, 1)),
        ):
            actions.add_widget(MDIconButton(
                icon=icon, icon_size=dp(20), on_release=lambda _, action=callback: action(),
                theme_icon_color="Custom", icon_color=color,
            ))
        self.add_widget(actions)
        if self.segment.is_pause:
            return

        # Info row
        info = MDBoxLayout(size_hint_y=None, height=dp(24))
        info.add_widget(MDLabel(
            text=f"A: {waveform_name(self.segment.channel_a.waveform)} @ {self.segment.channel_a.frequency:.0f}Hz",
            font_style="Caption",
            theme_text_color="Custom",
            text_color=[0.3, 0.6, 1.0, 0.8],
        ))
        info.add_widget(MDLabel(
            text=f"B: {waveform_name(self.segment.channel_b.waveform)} @ {self.segment.channel_b.frequency:.0f}Hz",
            font_style="Caption",
            theme_text_color="Custom",
            text_color=[1.0, 0.4, 0.4, 0.8],
        ))
        self.add_widget(info)

        # Transition info
        transition = tr(_TRANSITION_NAMES[self.segment.transition])
        seconds = decimal(f"{self.segment.transition_duration:g}")
        trans_text = f"{transition} ({seconds} s)"
        if self.segment.channel_sequence:
            trans_text += " | " + tr("A/B-Wechsel")
        if self.segment.modulation_a.mod_type != ModulationType.NONE:
            trans_text += f" | {modulation_name(self.segment.modulation_a.mod_type)}"
        self.add_widget(with_icon("arrow-right", MDLabel(
            text=trans_text,
            font_style="Caption",
            theme_text_color="Custom",
            text_color=[0.5, 0.5, 0.5, 1],
        ), size_hint_y=None, height=dp(24)))


class SessionBuilderScreen(MDScreen):
    """Screen for building sessions from segments."""

    def __init__(self, stream_factory=None, **kwargs):
        super().__init__(**kwargs)
        self.name = "session_builder"
        self._engine = AudioEngine(stream_factory=stream_factory)
        self._preview_event = None
        self._preview_segment_id = None
        self._session = Session(name=tr("Neue Session"))
        self._library = SessionLibrary()
        self._presets = create_preset_patterns()
        self._built = False

    def _open_nav(self):
        from kivymd.app import MDApp
        MDApp.get_running_app().nav_drawer.set_state("toggle")

    def on_enter(self):
        if not self._built:
            self._build_ui()
            self._built = True
        self._refresh_segment_list()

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
            text=tr("Sessions"),
            font_style="Subtitle1", halign="center", max_lines=1, shorten=True,
        ))
        self._preview_btn = MDIconButton(
            icon="play", on_release=lambda *_: self._preview(), disabled=True,
            theme_icon_color="Custom", icon_color=[0.35, 0.8, 1, 1],
        )
        toolbar.add_widget(self._preview_btn)
        save_btn = MDIconButton(
            icon="content-save",
            on_release=self._save_session,
            theme_icon_color="Custom",
            icon_color=[0.3, 0.7, 1.0, 1],
        )
        toolbar.add_widget(save_btn)
        menu_btn = MDIconButton(
            icon="menu",
            on_release=lambda x: self._open_nav(),
            theme_icon_color="Custom",
            icon_color=[1, 1, 1, 1],
        )
        toolbar.add_widget(menu_btn)
        root.add_widget(toolbar)

        # Session info
        info_card = CardBox(
            orientation="vertical",
            padding=dp(12),
            spacing=dp(8),
            size_hint_y=None,
            height=dp(80),
            md_bg_color=[0.12, 0.12, 0.18, 1],
            radius=[dp(8)],
        )
        name_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        self._name_field = MDTextField(
            text=self._session.name,
            hint_text=tr("Sessionname"),
            mode="rectangle",
            size_hint_x=0.7,
        )
        self._name_field.bind(text=lambda inst, val: setattr(self._session, 'name', val))
        name_box.add_widget(self._name_field)
        self._duration_label = MDLabel(
            text=f"{self._session.total_duration_formatted}",
            font_style="Subtitle1",
            halign="right",
        )
        name_box.add_widget(with_icon("timer-outline", self._duration_label, size_hint_x=.3))
        info_card.add_widget(name_box)
        root.add_widget(info_card)

        # Segment list
        self._segment_scroll = SliderFriendlyScrollView()
        self._segment_list = MDBoxLayout(
            orientation="vertical",
            padding=dp(8),
            spacing=dp(8),
            size_hint_y=None,
            adaptive_height=True,
        )
        self._segment_scroll.add_widget(self._segment_list)
        root.add_widget(self._segment_scroll)

        # Bottom actions
        bottom = MDBoxLayout(
            size_hint_y=None, height=dp(56),
            padding=dp(8), spacing=dp(8),
            md_bg_color=[0.12, 0.12, 0.15, 1],
        )

        add_btn = MDRaisedButton(
            text=tr("+ Segment"), size_hint_x=1, padding=[dp(6), 0],
            md_bg_color=[0.2, 0.5, 0.2, 1],
            on_release=self._add_segment,
        )
        bottom.add_widget(add_btn)

        self._preset_btn = MDRaisedButton(
            text=tr("Vorlagen"), size_hint_x=1, padding=[dp(6), 0],
            md_bg_color=[0.3, 0.3, 0.5, 1],
            on_release=self._show_presets,
        )
        bottom.add_widget(self._preset_btn)

        export_btn = MDRaisedButton(
            text=tr("Export"), size_hint_x=1, padding=[dp(6), 0],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
            md_bg_color=[0.2, 0.4, 0.8, 1],
            on_release=self._export_wav,
        )
        bottom.add_widget(export_btn)

        self._preview_status = MDLabel(
            size_hint_y=None, height=0, opacity=0, halign="center",
            font_style="Body2", theme_text_color="Secondary",
        )
        root.add_widget(self._preview_status)
        root.add_widget(bottom)
        self.add_widget(root)

    def _refresh_segment_list(self):
        """Rebuild the segment cards list."""
        self._segment_list.clear_widgets()

        if not self._session.segments:
            self._segment_list.add_widget(MDLabel(
                text=tr("Keine Segmente.\nErstelle ein Segment oder übernimm eines aus den Vorlagen."),
                halign="center",
                font_style="Body2",
                theme_text_color="Custom",
                text_color=[0.5, 0.5, 0.5, 1],
                size_hint_y=None,
                height=dp(80),
            ))
        else:
            for i, segment in enumerate(self._session.segments):
                card = SegmentCard(
                    segment=segment,
                    index=i,
                    on_edit=self._edit_segment,
                    on_delete=self._delete_segment,
                    on_move_up=lambda sid: self._move_segment(sid, -1),
                    on_move_down=lambda sid: self._move_segment(sid, 1),
                    on_duplicate=self._duplicate_segment,
                    on_preview=self._preview,
                )
                self._segment_list.add_widget(card)

        self._duration_label.text = self._session.total_duration_formatted
        self._update_preview_buttons()

    def _add_segment(self, *args):
        """Add a new default segment."""
        segment = PatternSegment(
            name=tr("Segment {number}", number=len(self._session.segments) + 1),
            duration=15.0,
        )
        self._session.add_segment(segment)
        self._refresh_segment_list()

    def _open_template_menu(self, entries):
        if hasattr(self, "_preset_menu"):
            self._preset_menu.dismiss()
        self._preset_menu = MDDropdownMenu(
            caller=self._preset_btn, width_mult=5, max_height=dp(420),
            items=[{"text": text, "viewclass": "OneLineListItem", "on_release": action}
                   for text, action in entries],
        )
        self._preset_menu.open()

    def _show_presets(self, *args):
        entries = [(tr("Aus gespeicherter Session"), self._show_source_sessions)]
        entries.extend((tr(preset.name), lambda key=key: self._add_preset(key))
                       for key, preset in self._presets.items())
        self._open_template_menu(entries)

    def _show_source_sessions(self):
        saved = self._library.list_sessions()
        entries = [(tr("Zurück zu Vorlagen"), self._show_presets)]
        if saved:
            entries.extend(
                (f"{info['name']} · {segment_count(info['segments'])}",
                 lambda filename=info["filename"]: self._show_source_segments(filename))
                for info in saved if info["segments"]
            )
        if len(entries) == 1:
            self._set_preview_status(tr("Keine gespeicherten Sessions mit Segmenten"))
        self._open_template_menu(entries)

    def _show_source_segments(self, filename):
        try:
            source = self._library.load_session(filename)
        except (OSError, ValueError, KeyError) as error:
            self._preset_menu.dismiss()
            self._set_preview_status(tr("Session konnte nicht geladen werden") + f": {error}")
            return

        entries = [(tr("Andere Session wählen"), self._show_source_sessions)]
        entries.extend(
            (f"{index}. {segment.name} · {segment.duration:.1f} s",
             lambda item=segment: self._append_template(item, source))
            for index, segment in enumerate(source.segments, 1)
        )
        self._open_template_menu(entries)

    def _add_preset(self, preset_key):
        self._append_template(self._presets[preset_key])

    def _append_template(self, segment, source=None):
        if hasattr(self, "_preset_menu"):
            self._preset_menu.dismiss()
        new_segment = deepcopy(segment)
        new_segment.id = uuid4().hex[:8]
        if source is None:
            new_segment.name = tr(new_segment.name)
        if source is not None:
            if new_segment.smooth_handoffs is None:
                new_segment.smooth_handoffs = source.smooth_handoffs
            if new_segment.allow_pulse_rests is None:
                new_segment.allow_pulse_rests = source.allow_pulse_rests
        self._session.add_segment(new_segment)
        self._refresh_segment_list()

    def _set_preview_status(self, message):
        self._preview_status.text = message
        self._preview_status.height = dp(32) if message else 0
        self._preview_status.opacity = 1 if message else 0

    def _update_preview_buttons(self):
        playing = self._engine.is_playing
        self._preview_btn.disabled = not self._session.segments and not playing
        self._preview_btn.icon = "stop" if playing else "play"
        for card in self._segment_list.children:
            if isinstance(card, SegmentCard):
                active = playing and card.segment.id == self._preview_segment_id
                card.preview_button.icon = "stop" if active else "play"

    def _preview(self, segment=None):
        segment_id = segment.id if segment else None
        if self._engine.is_playing:
            already_playing = segment is None or self._preview_segment_id == segment_id
            self._stop_playback()
            if already_playing:
                return
        if not self._session.segments or (segment and segment.is_pause):
            return

        snapshot = deepcopy(self._session)
        snapshot.loop = False
        if segment is not None:
            snapshot.segments = [deepcopy(segment)]
        self._preview_segment_id = segment_id
        from kivymd.app import MDApp
        MDApp.get_running_app().stop_other_audio(self._engine)
        try:
            self._engine.play_session(snapshot)
        except (RuntimeError, ValueError, OSError) as error:
            self._set_preview_status(tr("Probehören fehlgeschlagen") + f": {error}")
            return
        self._set_preview_status(tr("Probehören: {name}", name=segment.name) if segment else tr("Probehören: gesamte Session"))
        self._update_preview_buttons()
        self._preview_event = Clock.schedule_interval(self._check_preview, .1)

    def _check_preview(self, _dt):
        if self._engine.audio_fault or self._engine.playback_finished:
            fault = self._engine.audio_fault
            self._stop_playback()
            if fault:
                self._set_preview_status(tr("Wiedergabe gestoppt") + f": {fault}")

    def _stop_playback(self):
        if self._preview_event is not None:
            self._preview_event.cancel()
            self._preview_event = None
        self._engine.stop()
        self._preview_segment_id = None
        self._set_preview_status("")
        self._update_preview_buttons()

    def _open_segment_editor(self, title, content, save):
        viewport = SliderFriendlyScrollView(size_hint_y=None, height=0)
        viewport.add_widget(content)

        def resize_form(*_):
            viewport.height = min(content.minimum_height, max(dp(120), Window.height - dp(170)))

        def submit(*_):
            if save():
                self._refresh_segment_list()
                dialog.dismiss()

        dialog = SegmentEditorDialog(
            title=title, type="custom", content_cls=viewport,
            buttons=[
                MDFlatButton(
                    text=tr("Abbrechen"), theme_text_color="Custom", text_color=(1, 1, 1, 1),
                    on_release=lambda *_: dialog.dismiss(),
                ),
                MDRaisedButton(
                    text=tr("Speichern"), md_bg_color=(0.13, 0.39, 0.68, 1),
                    theme_text_color="Custom", text_color=(1, 1, 1, 1), on_release=submit,
                ),
            ],
        )
        dialog.update_width()
        viewport.bind(height=dialog.update_height)
        dialog.ids.container.bind(height=dialog.setter("height"))
        content.bind(minimum_height=resize_form)
        Window.bind(size=resize_form)
        dialog.bind(on_dismiss=lambda *_: Window.unbind(size=resize_form))
        resize_form()
        dialog.update_height()
        dialog.open()
        return dialog

    def _edit_segment(self, segment):
        """Open segment editor dialog with full controls."""
        content = MDBoxLayout(
            orientation="vertical",
            spacing=dp(8),
            size_hint_y=None,
            padding=[dp(2), dp(10), dp(10), dp(10)],
        )

        content.bind(minimum_height=content.setter("height"))
        initial_duration = f"{segment.duration:.8g}"
        name_field = MDTextField(
            text=segment.name,
            hint_text=tr("Segmentname"),
            mode="rectangle",
            size_hint_y=None,
            height=dp(48),
        )
        content.add_widget(name_field)

        # Duration (seconds → supports long segments)
        dur_box = MDBoxLayout(size_hint_y=None, height=dp(60))
        dur_box.add_widget(MDLabel(text=tr("Dauer (Sek)"), size_hint_x=0.48, font_style="Body2"))
        dur_field = MDTextField(
            text=initial_duration,
            hint_text=tr("Sekunden"),
            mode="rectangle",
            size_hint_x=0.52,
        )
        dur_box.add_widget(dur_field)
        content.add_widget(dur_box)

        def save_name_and_duration():
            if dur_field.text != initial_duration:
                try:
                    value = float(dur_field.text.replace(",", "."))
                except ValueError:
                    dur_field.error = True
                    return False
                if not 0 < value < float("inf"):
                    dur_field.error = True
                    return False
                segment.duration = max(.01, value)
            segment.name = name_field.text
            return True

        if segment.is_pause:
            self._open_segment_editor(tr("Pause bearbeiten"), content, save_name_and_duration)
            return

        # ── Channel A ──
        content.add_widget(MDLabel(
            text=tr("Kanal A (Links)"),
            font_style="Caption",
            theme_text_color="Custom",
            text_color=[0.3, 0.6, 1.0, 1],
            size_hint_y=None, height=dp(20),
        ))

        wf_a_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        wf_a_box.add_widget(MDLabel(text=tr("Wellenform"), size_hint_x=0.35, font_style="Body2"))
        wf_a_btn = MDFlatButton(
            text=waveform_name(segment.channel_a.waveform),
            size_hint_x=0.65,
            md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        _wf_a_choice = [segment.channel_a.waveform]
        wf_a_items = [
            {"text": waveform_name(wf), "viewclass": "OneLineListItem",
             "on_release": lambda x=wf: (wf_a_btn.__setattr__('text', waveform_name(x)),
                                         _wf_a_choice.__setitem__(0, x),
                                         wf_a_menu.dismiss())}
            for wf in WaveformType if wf not in [WaveformType.CHIRP, WaveformType.BURST]
        ]
        wf_a_menu = MDDropdownMenu(caller=wf_a_btn, items=wf_a_items, width_mult=3)
        wf_a_btn.bind(on_release=lambda x: wf_a_menu.open())
        wf_a_box.add_widget(wf_a_btn)
        content.add_widget(wf_a_box)

        freq_a_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        freq_a_box.add_widget(MDLabel(text=tr("Frequenz"), size_hint_x=0.35, font_style="Body2"))
        freq_a_slider = MDSlider(min=1, max=max(1000, segment.channel_a.frequency),
                                 value=segment.channel_a.frequency, size_hint_x=.55, hint=False)
        freq_a_lbl = MDLabel(text=f"{int(segment.channel_a.frequency)} Hz", size_hint_x=0.2, font_style="Caption", halign="right")
        freq_a_slider.bind(value=lambda i, v: setattr(freq_a_lbl, 'text', f"{int(v)} Hz"))
        freq_a_box.add_widget(freq_a_slider)
        freq_a_box.add_widget(freq_a_lbl)
        content.add_widget(freq_a_box)

        amp_a_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        amp_a_box.add_widget(MDLabel(text=tr("Amplitude"), size_hint_x=0.35, font_style="Body2"))
        amp_a_slider = MDSlider(min=0, max=100, value=segment.channel_a.amplitude * 100,
                                size_hint_x=.55, hint=False)
        amp_a_lbl = MDLabel(text=f"{int(segment.channel_a.amplitude * 100)}%", size_hint_x=0.2, font_style="Caption", halign="right")
        amp_a_slider.bind(value=lambda i, v: setattr(amp_a_lbl, 'text', f"{int(v)}%"))
        amp_a_box.add_widget(amp_a_slider)
        amp_a_box.add_widget(amp_a_lbl)
        content.add_widget(amp_a_box)

        # ── Channel B ──
        content.add_widget(MDLabel(
            text=tr("Kanal B (Rechts)"),
            font_style="Caption",
            theme_text_color="Custom",
            text_color=[1.0, 0.4, 0.4, 1],
            size_hint_y=None, height=dp(20),
        ))

        wf_b_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        wf_b_box.add_widget(MDLabel(text=tr("Wellenform"), size_hint_x=0.35, font_style="Body2"))
        wf_b_btn = MDFlatButton(
            text=waveform_name(segment.channel_b.waveform),
            size_hint_x=0.65,
            md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        _wf_b_choice = [segment.channel_b.waveform]
        wf_b_items = [
            {"text": waveform_name(wf), "viewclass": "OneLineListItem",
             "on_release": lambda x=wf: (wf_b_btn.__setattr__('text', waveform_name(x)),
                                         _wf_b_choice.__setitem__(0, x),
                                         wf_b_menu.dismiss())}
            for wf in WaveformType if wf not in [WaveformType.CHIRP, WaveformType.BURST]
        ]
        wf_b_menu = MDDropdownMenu(caller=wf_b_btn, items=wf_b_items, width_mult=3)
        wf_b_btn.bind(on_release=lambda x: wf_b_menu.open())
        wf_b_box.add_widget(wf_b_btn)
        content.add_widget(wf_b_box)

        freq_b_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        freq_b_box.add_widget(MDLabel(text=tr("Frequenz"), size_hint_x=0.35, font_style="Body2"))
        freq_b_slider = MDSlider(min=1, max=max(1000, segment.channel_b.frequency),
                                 value=segment.channel_b.frequency, size_hint_x=.55, hint=False)
        freq_b_lbl = MDLabel(text=f"{int(segment.channel_b.frequency)} Hz", size_hint_x=0.2, font_style="Caption", halign="right")
        freq_b_slider.bind(value=lambda i, v: setattr(freq_b_lbl, 'text', f"{int(v)} Hz"))
        freq_b_box.add_widget(freq_b_slider)
        freq_b_box.add_widget(freq_b_lbl)
        content.add_widget(freq_b_box)

        amp_b_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        amp_b_box.add_widget(MDLabel(text=tr("Amplitude"), size_hint_x=0.35, font_style="Body2"))
        amp_b_slider = MDSlider(min=0, max=100, value=segment.channel_b.amplitude * 100,
                                size_hint_x=.55, hint=False)
        amp_b_lbl = MDLabel(text=f"{int(segment.channel_b.amplitude * 100)}%", size_hint_x=0.2, font_style="Caption", halign="right")
        amp_b_slider.bind(value=lambda i, v: setattr(amp_b_lbl, 'text', f"{int(v)}%"))
        amp_b_box.add_widget(amp_b_slider)
        amp_b_box.add_widget(amp_b_lbl)
        content.add_widget(amp_b_box)

        # ── Transition ──
        trans_box = MDBoxLayout(size_hint_y=None, height=dp(40))
        trans_box.add_widget(MDLabel(text=tr("Übergang"), size_hint_x=0.35, font_style="Body2"))
        trans_btn = MDFlatButton(
            text=tr(_TRANSITION_NAMES[segment.transition]),
            font_size=dp(12), padding=[dp(4), 0], size_hint_x=0.65,
            md_bg_color=[0.2, 0.2, 0.25, 1],
            theme_text_color="Custom", text_color=(1, 1, 1, 1),
        )
        _trans_choice = [segment.transition]
        trans_items = [
            {"text": tr(_TRANSITION_NAMES[t]), "viewclass": "OneLineListItem",
             "on_release": lambda x=t: (trans_btn.__setattr__('text', tr(_TRANSITION_NAMES[x])),
                                        _trans_choice.__setitem__(0, x),
                                        trans_menu.dismiss())}
            for t in TransitionType
        ]
        trans_menu = MDDropdownMenu(caller=trans_btn, items=trans_items, width_mult=3)
        trans_btn.bind(on_release=lambda x: trans_menu.open())
        trans_box.add_widget(trans_btn)
        content.add_widget(trans_box)

        transition_row = MDBoxLayout(size_hint_y=None, height=dp(60))
        transition_row.add_widget(MDLabel(text=tr("Blenddauer (s)"), size_hint_x=.45, font_style="Caption"))
        initial_transition_duration = f"{segment.transition_duration:.8g}"
        transition_duration = MDTextField(
            text=initial_transition_duration, hint_text=tr("Sekunden"), mode="rectangle",
            size_hint_x=.55,
        )
        transition_row.add_widget(transition_duration)
        content.add_widget(transition_row)

        def save_changes():
            duration = segment.transition_duration
            if transition_duration.text != initial_transition_duration:
                try:
                    duration = float(transition_duration.text.replace(",", "."))
                except ValueError:
                    transition_duration.error = True
                    return False
                if not 0 <= duration < float("inf"):
                    transition_duration.error = True
                    return False
            if not save_name_and_duration():
                return False
            segment.channel_a.waveform = _wf_a_choice[0]
            segment.channel_a.frequency = float(freq_a_slider.value)
            segment.channel_a.amplitude = float(amp_a_slider.value) / 100.0
            segment.channel_b.waveform = _wf_b_choice[0]
            segment.channel_b.frequency = float(freq_b_slider.value)
            segment.channel_b.amplitude = float(amp_b_slider.value) / 100.0
            segment.transition = _trans_choice[0]
            segment.transition_duration = duration
            return True

        self._open_segment_editor(tr("Segment bearbeiten"), content, save_changes)

    def _delete_segment(self, segment_id):
        """Delete a segment."""
        self._session.remove_segment(segment_id)
        self._refresh_segment_list()

    def _duplicate_segment(self, segment_id):
        """Duplicate a segment and insert after the original."""
        self._session.duplicate_segment(segment_id)
        self._refresh_segment_list()

    def _move_segment(self, segment_id, direction):
        """Move a segment up or down."""
        for i, seg in enumerate(self._session.segments):
            if seg.id == segment_id:
                new_idx = i + direction
                if 0 <= new_idx < len(self._session.segments):
                    self._session.move_segment(segment_id, new_idx)
                    self._refresh_segment_list()
                break

    def _save_session(self, *args):
        self._save_as(".json")

    def _export_wav(self, *args):
        if self._session.segments:
            self._save_as(".wav")

    def _save_as(self, suffix):
        from core.export import AudioExporter

        snapshot = Session.from_dict(self._session.to_dict())
        style = snapshot.name if snapshot.name and snapshot.name != tr("Neue Session") else None
        suggestion = suggest_name(snapshot.segments, style, translate=tr)

        def write_file(name):
            path = named_path(self._library.sessions_dir, name, suffix)
            if suffix == ".wav":
                AudioExporter(snapshot.sample_rate).export_session(snapshot, path)
            else:
                snapshot.name = path.stem
                self._library.save_session(snapshot, path.name)
            return path

        title = tr("WAV exportieren") if suffix == ".wav" else tr("Session speichern")
        ask_save_name(title, suggestion, write_file)

    def load_session(self, session: Session):
        """Load an existing session for editing."""
        if self._engine.is_playing:
            self._stop_playback()
        self._session = session
        if self._built:
            self._name_field.text = session.name
            self._refresh_segment_list()
