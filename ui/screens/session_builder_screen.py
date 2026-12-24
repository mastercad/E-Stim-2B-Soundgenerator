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
from ui.widgets.segmentEditor import SegmentEditorForm, transitionNames

from ui.widgets.icon_label import with_icon
from kivymd.uix.screen import MDScreen
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.label import MDLabel
from kivymd.uix.button import MDRaisedButton, MDFlatButton, MDIconButton
from ui.widgets.card_container import CardBox
from kivymd.uix.dialog import MDDialog
from kivymd.uix.textfield import MDTextField
from kivymd.uix.menu import MDDropdownMenu
from kivymd.uix.list import OneLineListItem


from core.audio_engine import AudioEngine
from core.modulation import ModulationType
from core.save_names import named_path, suggest_name
from ui.widgets.save_dialog import ask_save_name
from core.patterns import PatternSegment, create_preset_patterns
from core.session import Session, SessionLibrary
from ui.i18n import decimal, segment_count, tr
from ui.signal_labels import modulation_name, waveform_name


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
        transition = tr(transitionNames[self.segment.transition])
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

    def __init__(self, stream_factory=None, playback_settings=None, **kwargs):
        super().__init__(**kwargs)
        self.name = "session_builder"
        self._engine = AudioEngine(stream_factory=stream_factory, playback_settings=playback_settings)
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
            icon="play", on_release=lambda *_: self._preview() if not self._engine.is_playing else None,
            disabled=True,
            theme_icon_color="Custom", icon_color=[0.35, 0.8, 1, 1],
        )
        toolbar.add_widget(self._preview_btn)
        self._stopPreviewButton = MDIconButton(
            icon="stop", on_release=lambda *_: self._stop_playback(), disabled=True,
            theme_icon_color="Custom", icon_color=[1, .4, .4, 1],
        )
        toolbar.add_widget(self._stopPreviewButton)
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
            size_hint_y=None, height=dp(32), opacity=0, halign="center",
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
                    on_delete=self._confirmDeleteSegment,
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
        self._preview_status.opacity = 1 if message else 0

    def _update_preview_buttons(self):
        playing = self._engine.is_playing
        self._preview_btn.disabled = playing or not self._session.segments
        self._stopPreviewButton.disabled = not playing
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
        if self._engine.audio_fault:
            fault = self._engine.audio_fault
            self._stop_playback()
            self._set_preview_status(tr("Wiedergabe gestoppt") + f": {fault}")
        elif self._engine.playback_finished:
            finished = self._engine.finish_playback()
            self._stop_playback()
            if not finished:
                self._set_preview_status(tr("Wiedergabe gestoppt") + f": {self._engine.audio_fault}")

    def _stop_playback(self):
        if self._preview_event is not None:
            self._preview_event.cancel()
            self._preview_event = None
        self._engine.stop(fade=True)
        self._preview_segment_id = None
        self._set_preview_status("")
        self._update_preview_buttons()

    def _edit_segment(self, segment):
        def isPreviewing():
            return self._engine.is_playing and self._preview_segment_id == segment.id

        def syncPreview(*_):
            if not segment.is_pause:
                showStatus = self._preview_segment_id == segment.id or self._engine.audio_fault
                form.updatePreview(isPreviewing(), self._preview_status.text if showStatus else "")

        def startPreview(*_):
            if not isPreviewing():
                draft = form.read(revealError=True)
                if draft is not None:
                    self._preview(draft)

        def stopPreview(*_):
            if isPreviewing():
                self._stop_playback()

        def applyLive(*_):
            if isPreviewing():
                draft = form.read(playback=True)
                if draft is not None:
                    self._engine.live_params.load_from_segment(draft)

        def save(*_):
            draft = form.read(revealError=True)
            if draft is None:
                return
            segment.name = draft.name
            segment.duration = draft.duration
            segment.transition = draft.transition
            segment.transition_duration = draft.transition_duration
            segment.channel_a = draft.channel_a
            segment.channel_b = draft.channel_b
            segment.modulation_a = draft.modulation_a
            segment.modulation_b = draft.modulation_b
            segment.baseModulationA = draft.baseModulationA
            segment.baseModulationB = draft.baseModulationB
            segment.pulseRate = draft.pulseRate
            self._refresh_segment_list()
            dialog.dismiss()

        form = SegmentEditorForm(segment, startPreview, stopPreview, applyLive)
        dialog = SegmentEditorDialog(
            title=tr("Pause bearbeiten") if segment.is_pause else tr("Segment bearbeiten"),
            type="custom", content_cls=form,
            buttons=[
                MDFlatButton(text=tr("Abbrechen"), theme_text_color="Custom", text_color=(1, 1, 1, 1),
                             on_release=lambda *_: dialog.dismiss()),
                MDRaisedButton(text=tr("Speichern"), md_bg_color=(0.13, 0.39, 0.68, 1),
                               theme_text_color="Custom", text_color=(1, 1, 1, 1), on_release=save),
            ],
        )

        def resizeForm(*_):
            form.resize(Window.height)

        def closeEditor(*_):
            self._stopPreviewButton.unbind(disabled=syncPreview)
            self._preview_status.unbind(text=syncPreview)
            Window.unbind(size=resizeForm)
            stopPreview()

        dialog.update_width()
        form.bind(height=dialog.update_height)
        dialog.ids.container.bind(height=dialog.setter("height"))
        Window.bind(size=resizeForm)
        self._stopPreviewButton.bind(disabled=syncPreview)
        self._preview_status.bind(text=syncPreview)
        dialog.bind(on_dismiss=closeEditor)
        resizeForm()
        syncPreview()
        dialog.update_height()
        dialog.open()
        return dialog

    def _confirmDeleteSegment(self, segment_id):
        session = self._session
        segment = next((item for item in session.segments if item.id == segment_id), None)
        if segment is None:
            return

        def delete(*_):
            dialog.dismiss()
            if self._session is not session:
                return
            if self._engine.is_playing:
                self._stop_playback()
            session.remove_segment(segment_id)
            self._refresh_segment_list()

        dialog = MDDialog(
            title=tr("Segment löschen?"),
            text=tr("„{name}“ wirklich löschen?", name=segment.name),
            buttons=[
                MDFlatButton(text=tr("Abbrechen"), on_release=lambda *_: dialog.dismiss()),
                MDRaisedButton(text=tr("Löschen"), md_bg_color=(0.65, 0.18, 0.18, 1),
                               theme_text_color="Custom", text_color=(1, 1, 1, 1), on_release=delete),
            ],
        )
        dialog.open()
        return dialog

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
