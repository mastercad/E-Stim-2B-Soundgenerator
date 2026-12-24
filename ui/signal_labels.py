"""Display labels for signal types whose identifiers are stored in session files."""

from core.modulation import ModulationType, rampModulations
from core.waveforms import WaveformType
from ui.i18n import decimal, tr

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


def levelRampLabel(mode, level, depth):
    low = level * (1 - depth) if mode in rampModulations else level
    start, end = (level, low) if mode is ModulationType.RAMP_DOWN else (low, level)
    startText = decimal(f"{round(start, 1):g}")
    endText = decimal(f"{round(end, 1):g}")
    return f'{tr("Pegel")} {startText} % → {endText} %'
