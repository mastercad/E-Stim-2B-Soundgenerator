"""Editable export filename and in-app save feedback."""

from queue import Empty, SimpleQueue
from threading import Thread

from kivy.clock import Clock
from kivy.metrics import dp
from kivymd.uix.boxlayout import MDBoxLayout
from kivymd.uix.button import MDFlatButton, MDRaisedButton
from kivymd.uix.dialog import MDDialog
from kivymd.uix.label import MDLabel
from kivymd.uix.textfield import MDTextField


def ask_save_name(title, suggestion, write_file):
    field = MDTextField(text=suggestion, hint_text="Dateiname", multiline=False)
    status = MDLabel(font_style="Caption", size_hint_y=None, height=dp(48))
    content = MDBoxLayout(orientation="vertical", size_hint_y=None, height=dp(122), spacing=dp(8))
    content.add_widget(field)
    content.add_widget(status)
    cancel = MDFlatButton(text="Abbrechen", on_release=lambda *_: dialog.dismiss())
    save = MDRaisedButton(text="Speichern")

    def finish(message, path=None):
        status.text = message
        field.disabled = path is not None
        save.disabled = path is not None
        cancel.disabled = False
        if path is not None:
            field.text = path.stem
            cancel.text = "Schließen"

    def submit(*_):
        if save.disabled:
            return
        name = field.text.strip()
        if not name:
            status.text = "Bitte einen Dateinamen eingeben."
            return
        field.disabled = cancel.disabled = save.disabled = True
        status.text = "Wird gespeichert …"
        result = SimpleQueue()

        def save_file():
            try:
                result.put(("Gespeichert. In der Bibliothek verfügbar.", write_file(name)))
            except Exception as error:
                result.put((str(error), None))

        def poll_result(_):
            try:
                message, path = result.get_nowait()
            except Empty:
                return True
            finish(message, path)
            return False

        Clock.schedule_interval(poll_result, .1)
        Thread(target=save_file, daemon=True).start()

    save.bind(on_release=submit)
    field.bind(on_text_validate=submit)
    dialog = MDDialog(
        title=title, type="custom", content_cls=content, auto_dismiss=False,
        buttons=[cancel, save],
    )
    dialog.open()
    return dialog
