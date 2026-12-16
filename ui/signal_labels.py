"""Display labels for signal types whose identifiers are stored in session files."""

from core.modulation import ModulationType
from core.waveforms import WaveformType
from ui.i18n import tr

_WAVEFORM_NAMES = {
    WaveformType.SINE: "Sinus",
    WaveformType.SQUARE: "Rechteck",
    WaveformType.TRIANGLE: "Dreieck",
    WaveformType.SAWTOOTH: "Sägezahn",
    WaveformType.PULSE: "Puls",
    WaveformType.NOISE: "Rauschen",
    WaveformType.CHIRP: "Gleitton",
    WaveformType.BURST: "Impulsfolge",
}

_MODULATION_NAMES = {
    ModulationType.NONE: "Keine",
    ModulationType.TREMOLO: "Tremolo",
    ModulationType.RAMP_UP: "Einmal ansteigen",
    ModulationType.RAMP_DOWN: "Einmal abfallen",
    ModulationType.GROUPED: "Gruppenpuls",
    ModulationType.WAVE: "Wellen",
}


def waveform_name(waveform):
    return tr(_WAVEFORM_NAMES[waveform])


def modulation_name(mode):
    return tr(_MODULATION_NAMES.get(mode, mode.value.upper()))
