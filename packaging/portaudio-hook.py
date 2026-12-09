"""Load the bundled PortAudio even when the host has no ldconfig entry."""

import ctypes.util
from pathlib import Path
import sys


def load_bundled_portaudio():
    find_library = ctypes.util.find_library
    bundled_library = Path(sys._MEIPASS) / "libportaudio.so.2"

    def find_packaged_library(name):
        if name == "portaudio":
            return str(bundled_library)
        return find_library(name)

    ctypes.util.find_library = find_packaged_library
    try:
        import sounddevice
    finally:
        ctypes.util.find_library = find_library


load_bundled_portaudio()
