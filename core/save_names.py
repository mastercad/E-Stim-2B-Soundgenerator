"""Names based on audio settings and collision-free paths for local saves."""

import re
from pathlib import Path

from .modulation import ModulationType


_PATTERN_NAMES = {
    ModulationType.AM: "Pulsierend",
    ModulationType.FM: "Wechselnde Tonhöhe",
    ModulationType.PWM: "Wechselnde Pulsbreite",
    ModulationType.TREMOLO: "Rhythmischer Pegel",
    ModulationType.RAMP_UP: "Einmal ansteigend",
    ModulationType.RAMP_DOWN: "Einmal abfallend",
    ModulationType.WAVE: "Fließende Wellen",
    ModulationType.GROUPED: "Pulsgruppen",
}


def _range(values, scale=1):
    values = [round(value * scale, 1) for value in values]
    lo, hi = min(values), max(values)
    return f"{lo:g}" if lo == hi else f"{lo:g}-{hi:g}"


def suggest_name(segments, style=None, *, translate=str):
    """Describe the configured audio pattern, carrier, and modulation."""
    segments = [seg for seg in segments if not seg.is_pause]
    if not segments:
        return style or translate("Session")
    channels = [ch for seg in segments for ch in (seg.channel_a, seg.channel_b)]
    effects = [mod for seg in segments for mod in (seg.modulation_a, seg.modulation_b)
               if mod.mod_type != ModulationType.NONE and mod.depth > 0]
    modes = {mod.mod_type for mod in effects}
    if not style:
        if len(modes) == 1:
            style = _PATTERN_NAMES[next(iter(modes))]
            if all(mod.rate <= 1 for mod in effects) and modes <= {
                ModulationType.AM, ModulationType.TREMOLO, ModulationType.WAVE,
            }:
                style = "Langsame Pegelwellen"
        else:
            style = "Wechselnde Modulation" if modes else "Gleichmäßiger Ton"
        style = translate(style)
    frequencies = [ch.frequency for ch in channels]
    frequencies += [ch.end_frequency for ch in channels if ch.end_frequency is not None]
    name = f"{style} - {_range(frequencies)} Hz - {translate('Pegel')} {_range([ch.amplitude for ch in channels], 100)} %"
    if effects:
        name += f" - {translate('Rate')} {_range([mod.rate for mod in effects])} Hz"
        name += f" - {translate('Tiefe')} {_range([mod.depth for mod in effects], 100)} %"
    return name


def named_path(directory, name, suffix):
    """Keep the supplied filename in the export directory and preserve earlier exports."""
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', name).strip(" .")
    if clean.lower().endswith(suffix):
        clean = clean[:-len(suffix)].rstrip(" .")
    clean = clean.encode("utf-8")[:180].decode("utf-8", errors="ignore").rstrip(" .")
    if not clean:
        raise ValueError("Bitte einen Dateinamen eingeben")
    directory = Path(directory)
    path = directory / f"{clean}{suffix}"
    index = 2
    while path.exists():
        path = directory / f"{clean} ({index}){suffix}"
        index += 1
    return path
