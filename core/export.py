"""
WAV file export for E-Stim 2B audio sessions.

Exports sessions and individual waveforms to WAV files that can be
played through the E-Stim 2B audio input.
"""

import os
import tempfile
import wave
from pathlib import Path

import numpy as np

from .patterns import PatternSegment
from .session import Session
from .session_render import SessionRenderer


class AudioExporter:
    """Export audio to WAV files."""

    def __init__(self, sample_rate: int = 44100):
        self.sample_rate = sample_rate

    def export_segment(self, segment: PatternSegment, filepath: str):
        """Export a single segment at its configured level."""
        self.export_session(Session(segments=[segment], master_volume=1.0), filepath)

    def export_session(self, session: Session, filepath: str, progress_callback=None):
        """Render and write stereo PCM in bounded blocks."""
        renderer = SessionRenderer(session, self.sample_rate)
        if not renderer.sample_count:
            raise ValueError("Session hat keine Segmente mit Audiodaten")

        gain = session.output_gain
        destination = Path(filepath)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            try:
                with wave.open(temporary, "wb") as wav:
                    wav.setparams((2, 2, self.sample_rate, renderer.sample_count, "NONE", "not compressed"))
                    for start in range(0, renderer.sample_count, 65536):
                        frames = min(65536, renderer.sample_count - start)
                        audio = renderer.render(start, frames)
                        audio *= gain
                        np.clip(audio, -1.0, 1.0, out=audio)
                        wav.writeframesraw((audio * 32767).astype("<i2").tobytes())
                        if progress_callback:
                            progress_callback((start + frames) / renderer.sample_count)
                temporary.close()
                os.replace(temporary_path, destination)
            finally:
                temporary_path.unlink(missing_ok=True)
