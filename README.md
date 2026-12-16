# E-Stim 2B Sound Generator

Plattformübergreifende Anwendung (Linux & Android) zur Erzeugung individueller Audio-Stimulationsmuster für das **E-Stim 2B** Elektrostimulationsgerät.

<p align="center">
  <img src="assets/application_main.png" alt="E-Stim 2B Sound Generator — Hauptbildschirm" width="600">
</p>

## Features

- **Signal Generator** — Manuelle Wellenform-Erstellung mit Echtzeit-Vorschau
  - 8 Wellenformen: Sinus, Rechteck, Dreieck, Sägezahn, Puls, Rauschen, Chirp, Burst
  - Unabhängige Steuerung beider Kanäle (A = Links, B = Rechts)
  - Modulation: AM, FM, PWM, Tremolo, Rampe, Welle

- **Session Builder** — Erstelle Sequenzen aus Mustern/Segmenten
  - Timeline-basierter Editor
  - Preset-Muster als Ausgangspunkt
  - Übergänge: Überblendung, Ein-/Ausblendung, Sofort

- **Auto-Generator** — Automatische Session-Erstellung
  - 6 Stile: Entspannung, Rhythmisch, Intensiv, Neckisch, Meditation, Abenteuer
  - 8 Intensitätskurven: Linear, Dreieck, Welle, Plateau, Zufällig, Eskalation, etc.
  - Konfigurierbare Dauer, Intensität und Zufälligkeit

- **Player** — Echtzeit-Wiedergabe mit Live-Kontrollen
  - Frequenz, Amplitude, Wellenform während der Wiedergabe ändern
  - Master-Lautstärke und Balance
  - Wellenform-Visualisierung

- **Bibliothek** — Verwaltung gespeicherter Sessions
  - Laden, Abspielen, Bearbeiten, Löschen

**Automatisch** variiert den Pegelverlauf innerhalb der gewählten Stimmung. Jede Stimmung hat eigene Phrasen, Pulsfolgen und Tonbewegungen. Im Stil **Mix** kommen die Stimmungen in wechselnder Reihenfolge vor. Live-Wiedergabe und WAV-Export teilen sich die Übergänge und Segmenthüllkurven.

## Audio-Protokoll

Das E-Stim 2B akzeptiert Stereo-Audio-Eingang:
- **Linker Kanal** → E-Stim Kanal A
- **Rechter Kanal** → E-Stim Kanal B
- **Amplitude** steuert die Stimulationsintensität
- **Audio-Trägerfrequenz** und **Pulsrhythmus** sind getrennte Größen. Der 2B filtert das Stereo-Eingangssignal und erzeugt daraus sein Ausgangssignal.

## Installation

### Linux x86_64 (portable Version)

Lade `estim2b-linux-x86_64.tar.gz` aus den GitHub Releases herunter und entpacke
das Archiv in einen beschreibbaren Ordner. Starte die App mit:

```bash
./estim2b-linux-x86_64/start.sh
```

Das Paket enthält Python und die Anwendungsabhängigkeiten. Es wird auf
Ubuntu 26.04 LTS gebaut und benötigt eine Linux-Grafik- und Audioumgebung.
Gespeicherte Sessions und WAV-Dateien liegen unter `sessions/` im entpackten
Ordner. Kopiere diesen Ordner bei einem Update in die neue Version.

### Linux (aus dem Quellcode)

```bash
# Abhängigkeiten installieren
pip install -r requirements.txt

# App starten
python main.py
```

### Android (APK bauen)

Verwende Python 3.12, JDK 17 und ein Android SDK mit den Command-line Tools.
Setze `ANDROID_SDK_ROOT` auf dessen Installationspfad.

```bash
export PIP_CONSTRAINT="$PWD/packaging/android-build-constraints.txt"
export PIP_BUILD_CONSTRAINT="$PIP_CONSTRAINT"
pip install setuptools buildozer cython

sdkmanager_path="$ANDROID_SDK_ROOT/cmdline-tools/latest/bin/sdkmanager"
"$sdkmanager_path" --sdk_root="$ANDROID_SDK_ROOT" \
  'platform-tools' 'platforms;android-37.0' 'build-tools;37.0.0'
APP_ANDROID_SDK_PATH="$ANDROID_SDK_ROOT" APP_ANDROID_SKIP_UPDATE=True buildozer android debug
```

Bestehende lokale Buildozer-Builds benötigen für den Kivy-Grafikpatch einmal
`buildozer android clean`. Führe danach den Build-Befehl erneut aus.

Der Debug-Build ist für lokale Tests vorgesehen. Starte den Release-Workflow auf `main` manuell, sobald die lokalen Prüfungen erfolgreich waren. GitHub Actions baut und signiert die Release-APK und veröffentlicht das Release nach erfolgreichen Workflow-Prüfungen. Für die Signierung braucht das Repository die Secrets `ANDROID_RELEASE_KEYSTORE_BASE64`, `ANDROID_RELEASE_STORE_PASSWORD`, `ANDROID_RELEASE_KEY_ALIAS` und `ANDROID_RELEASE_KEY_PASSWORD`. Verwende für Folgeversionen denselben Release-Schlüssel.

Android erlaubt kein Update von einer Debug-APK auf eine APK mit einem anderen Signaturschlüssel. Sichere vor der einmaligen Deinstallation der Debug-App die Sessions und WAV-Dateien, die du behalten willst.

## Sprache und Android-Tests

Die App folgt der Geräte- oder Systemsprache. Unter Android 13 und neuer kann in den Systemeinstellungen auch eine Sprache für die App ausgewählt werden. Verfügbar sind Deutsch, Englisch, Französisch, lateinamerikanisches Spanisch, brasilianisches Portugiesisch, Russisch und traditionelles Chinesisch. Bei einer anderen Systemsprache verwendet die App Englisch.

Die GitHub-Actions-Matrix prüft Android ab API 24 bis API 37 einschließlich Android 16 QPR und der Android-17-Images mit 16-KiB-Speicherseiten. Pro Image startet ein Emulator ein separates Test-APK und prüft Navigation, System-Zurück, Session-Bearbeitung, Audioausgabe, WAV-Export und Wiedergabe aus der Bibliothek.
Der Build prüft die Ausrichtung der 64-Bit-Bibliotheken für 16-KiB-Speicherseiten. Auf den 16-KiB-Images laufen die Tests mit deaktiviertem Kompatibilitätsmodus.
Mit `python3 tests/android/matrix.py` lässt sich die Image-Liste ausgeben.

`xvfb-run -a bash tests/check-layout.sh` prüft alle Ansichten und wichtige Dialoge bei 320 und 412 dp in allen sieben Sprachen. Mit `LAYOUT_SCREENSHOTS=build/layout` speichert der Lauf zusätzlich Screenshots.

## Abhängigkeiten

- Python 3.9+
- Kivy >= 2.2.0
- KivyMD >= 1.1.1
- NumPy >= 1.24.0
- sounddevice >= 0.4.6
- SciPy >= 1.10.0

## Projektstruktur

```
sound_generator/
├── main.py                         # App-Einstiegspunkt
├── requirements.txt                # Python-Abhängigkeiten
├── buildozer.spec                  # Android Build-Konfiguration
├── core/                           # Audio-Engine (plattformunabhängig)
│   ├── waveforms.py                # Wellenform-Generatoren
│   ├── modulation.py               # Modulationseffekte
│   ├── patterns.py                 # Muster-Definitionen & Presets
│   ├── session.py                  # Session-Verwaltung
│   ├── session_generator.py        # Auto-Session-Generator
│   ├── audio_engine.py             # Echtzeit-Audio-Engine
│   └── export.py                   # WAV-Export
├── ui/                             # Benutzeroberfläche
│   ├── app.kv                      # Kivy Design-Datei
│   ├── screens/                    # App-Bildschirme
│   │   ├── home_screen.py
│   │   ├── generator_screen.py
│   │   ├── session_builder_screen.py
│   │   ├── auto_generator_screen.py
│   │   ├── player_screen.py
│   │   ├── library_screen.py
│   │   └── settings_screen.py
│   └── widgets/                    # Wiederverwendbare Widgets
│       ├── waveform_display.py
│       └── channel_mixer.py
├── presets/                        # Eingebaute Muster
│   └── default_patterns.json
└── sessions/                       # Gespeicherte Sessions
```

## Sicherheitshinweise

⚠ **WICHTIG**: Beginne **IMMER** mit niedriger Intensität am E-Stim 2B Gerät!

- Erhöhe die Stärke langsam und schrittweise
- Teste neue Muster zuerst bei minimaler Lautstärke
- Benutze die Sanfter-Start-Funktion (Fade-In)
- Beende die Stimulation sofort bei Unbehagen
