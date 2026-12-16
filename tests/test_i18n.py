import csv
import string
import unittest
from pathlib import Path
from xml.etree import ElementTree

from ui.i18n import LOCALES, configure, resolve_language, segment_count, tr


class TranslationTests(unittest.TestCase):
    def tearDown(self):
        configure(["de"])

    def test_device_locale_preferences_and_fallback(self):
        self.assertEqual(resolve_language(["ja-JP", "fr-CA"]), "fr")
        self.assertEqual(resolve_language(["es_MX.UTF-8"]), "es-419")
        self.assertEqual(resolve_language(["pt-PT"]), "pt-BR")
        self.assertEqual(resolve_language(["zh-Hant-TW"]), "zh-Hant")
        self.assertEqual(resolve_language(["pl-PL"]), "en")
        configure(["zh-TW"])
        self.assertEqual(tr("Einstellungen"), "設定")
        self.assertEqual(tr("Kanal {channel}", channel="B"), "B 聲道")
        configure(["ru"])
        self.assertEqual([segment_count(n) for n in (1, 2, 5, 11, 21)],
                         ["1 сегмент", "2 сегмента", "5 сегментов", "11 сегментов", "21 сегмент"])

    def test_catalog_entries_and_android_languages_match(self):
        root = Path(__file__).resolve().parents[1]
        declared = ElementTree.parse(root / "packaging/app_locales.xml").getroot()
        self.assertEqual(tuple(row.get("{http://schemas.android.com/apk/res/android}name")
                               for row in declared), LOCALES)
        with (root / "ui/locales/messages.tsv").open(encoding="utf-8", newline="") as entries:
            catalog = csv.DictReader(entries, delimiter="\t")
            self.assertEqual(tuple(catalog.fieldnames), LOCALES)
            keys = set()
            formatter = string.Formatter()
            for row in catalog:
                self.assertEqual(set(row), set(LOCALES))
                self.assertTrue(all(row.values()))
                self.assertNotIn(row["de"], keys)
                keys.add(row["de"])
                arguments = {field for _, field, _, _ in formatter.parse(row["de"]) if field}
                for language in LOCALES:
                    self.assertEqual({field for _, field, _, _ in formatter.parse(row[language]) if field},
                                     arguments, (language, row["de"]))
