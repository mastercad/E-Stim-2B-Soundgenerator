"""Translations for the Kivy interface, using German source messages as keys."""

import csv
import locale
import os
from pathlib import Path

_LOCALE_DIR = Path(__file__).with_name("locales")
LOCALES = ("de", "en", "fr", "es-419", "pt-BR", "ru", "zh-Hant")
_language = "de"
_messages = {}


def resolve_language(tags):
    for tag in tags:
        base = tag.replace("_", "-").split("-")[0].lower()
        match = next((language for language in LOCALES if language.split("-")[0] == base), None)
        if match:
            return match
    return "en"


def system_languages():
    if "ANDROID_ARGUMENT" in os.environ:
        from jnius import autoclass, cast

        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        sdk = autoclass("android.os.Build$VERSION").SDK_INT
        if sdk >= 33:
            manager = cast("android.app.LocaleManager", activity.getSystemService("locale"))
            app_languages = manager.getApplicationLocales()
            if not app_languages.isEmpty():
                return [app_languages.get(index).toLanguageTag()
                        for index in range(app_languages.size())]
        languages = activity.getResources().getConfiguration().getLocales()
        return [languages.get(index).toLanguageTag() for index in range(languages.size())]

    return [os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES")
            or os.environ.get("LANG") or locale.getlocale()[0] or ""]


def configure(tags):
    global _language, _messages
    _language = resolve_language(tags)
    with (_LOCALE_DIR / "messages.tsv").open(encoding="utf-8", newline="") as catalog:
        _messages = {
            row["de"].replace(r"\n", "\n"): row[_language].replace(r"\n", "\n")
            for row in csv.DictReader(catalog, delimiter="\t")
        }
    return _language


def tr(message, **values):
    translation = _messages.get(message, message)
    return translation.format(**values) if values else translation


def decimal(text):
    return text if _language in ("en", "zh-Hant") else text.replace(".", ",")


def configure_fonts(theme):
    if _language != "zh-Hant":
        return

    from kivy.core.text import LabelBase

    font = str(_LOCALE_DIR / "SoundGeneratorTC.otf")
    aliases = {style[0] for name, style in theme.font_styles.items() if name != "Icon"}
    # Text fields and Kivy widgets use Roboto directly, outside the theme.
    for alias in aliases | {"Roboto"}:
        LabelBase.register(alias, fn_regular=font)


def segment_count(count):
    if _language == "ru":
        if 11 <= count % 100 <= 14:
            return f"{count} сегментов"
        if count % 10 == 1:
            return f"{count} сегмент"
        if 2 <= count % 10 <= 4:
            return f"{count} сегмента"
    singular = count == 1 or (_language in ("fr", "pt-BR") and count == 0)
    return tr("{count} Segment" if singular else "{count} Segmente", count=count)
