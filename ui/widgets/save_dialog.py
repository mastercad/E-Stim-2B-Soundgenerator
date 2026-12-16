"""Editable export filename and in-app save feedback."""

from queue import Empty, SimpleQueue
from threading import Thread

from kivy.clock import Clock
from kivy.metrics import dp
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.button import MDFlatButton, MDRaisedButton
from kivymd.uix.dialog import MDDialog
from kivymd.uix.label import MDLabel
from kivymd.uix.snackbar import Snackbar
from kivymd.uix.textfield import MDTextField
from ui.i18n import tr


_active_dialog = None


def ask_save_name(title, suggestion, write_file):
    global _active_dialog
    if _active_dialog is not None:
        return _active_dialog

    field = MDTextField(text=suggestion, hint_text=tr("Dateiname"), multiline=False)
    status = MDLabel(font_style="Caption", size_hint_y=None, height=dp(48))
    content = MDBoxLayout(orientation="vertical", size_hint_y=None, height=dp(122), spacing=dp(8))
    content.add_widget(field)
    content.add_widget(status)
    cancel = MDFlatButton(
        text=tr("Abbrechen"), theme_text_color="Custom", text_color=(1, 1, 1, 1),
        on_release=lambda *_: dialog.dismiss(),
    )
    save = MDRaisedButton(
        text=tr("Speichern"), md_bg_color=(0.13, 0.39, 0.68, 1),
        theme_text_color="Custom", text_color=(1, 1, 1, 1),
    )

    def clear_active(*_):
        global _active_dialog
        if _active_dialog is dialog:
            _active_dialog = None

    def show_name_start(*_):
        if not field.focus:
            field.cursor = (0, 0)
            field.scroll_x = 0

    def submit(*_):
        if save.disabled:
            return
        name = field.text.strip()
        if not name:
            status.text = tr("Bitte einen Dateinamen eingeben.")
            return
        field.disabled = cancel.disabled = save.disabled = True
        status.text = tr("Wird gespeichert …")
        result = SimpleQueue()

        def save_file():
            try:
                write_file(name)
                result.put(None)
            except Exception as error:
                result.put(tr(str(error)) if str(error) else tr("Datei konnte nicht gespeichert werden."))

        def poll_result(_):
            try:
                error = result.get_nowait()
            except Empty:
                return True
            if error is None:
                field.focus = False
                dialog.dismiss(animation=False)
                feedback = Snackbar()
                if "text" in feedback.properties():
                    feedback.text = tr("Gespeichert")
                else:
                    feedback.add_widget(MDLabel(text=tr("Gespeichert")))
                feedback.open()
            else:
                status.text = error
                field.disabled = cancel.disabled = save.disabled = False
            return False

        Clock.schedule_interval(poll_result, .1)
        Thread(target=save_file, daemon=True).start()

    save.bind(on_release=submit)
    field.bind(on_text_validate=submit)
    dialog = MDDialog(
        title=title, type="custom", content_cls=content, auto_dismiss=False,
        buttons=[cancel, save],
    )
    dialog.bind(on_open=show_name_start, on_dismiss=clear_active)
    _active_dialog = dialog
    dialog.open()
    return dialog
