"""
Android Audio Backend for E-Stim 2B Sound Generator.

Uses Android's AudioTrack via pyjnius to output real-time audio,
since sounddevice/PortAudio is not available on Android.
"""

import threading
from time import monotonic, sleep
import numpy as np
from typing import Optional, Callable


_sounddevice_import_lock = threading.Lock()


def is_android() -> bool:
    """Check if we're running on Android."""
    try:
        import android  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        from jnius import autoclass  # noqa: F401
        return True
    except ImportError:
        return False


class AndroidAudioStream:
    """
    Real-time audio output stream for Android using AudioTrack.

    Mimics the sounddevice.OutputStream interface so the AudioEngine
    can use it as a drop-in replacement.
    """

    def __init__(
        self,
        samplerate: int = 44100,
        channels: int = 2,
        blocksize: int = 1024,
        dtype: str = 'float32',
        callback: Optional[Callable] = None,
        on_error: Optional[Callable] = None,
    ):
        self.samplerate = samplerate
        self.channels = channels
        self.blocksize = blocksize
        self.callback = callback
        self.on_error = on_error
        self._running = False
        self._aborting = False
        self._written_bytes = 0
        self._thread: Optional[threading.Thread] = None

        # Android AudioTrack setup
        from jnius import autoclass

        self.AudioTrack = autoclass('android.media.AudioTrack')
        self.AudioFormat = autoclass('android.media.AudioFormat')
        self.AudioManager = autoclass('android.media.AudioManager')

        # Channel config
        if channels == 2:
            self._channel_config = self.AudioFormat.CHANNEL_OUT_STEREO
        else:
            self._channel_config = self.AudioFormat.CHANNEL_OUT_MONO

        # Encoding: 16-bit PCM (most compatible)
        self._encoding = self.AudioFormat.ENCODING_PCM_16BIT

        # Calculate minimum buffer size
        min_buf = self.AudioTrack.getMinBufferSize(
            samplerate,
            self._channel_config,
            self._encoding,
        )
        # Use at least 2x blocksize for smooth playback
        self._buffer_size = max(min_buf, blocksize * channels * 2 * 2)

        # Create AudioTrack
        self._track = self.AudioTrack(
            self.AudioManager.STREAM_MUSIC,
            samplerate,
            self._channel_config,
            self._encoding,
            self._buffer_size,
            self.AudioTrack.MODE_STREAM,
        )

    def start(self):
        """Start the audio stream."""
        if self._running:
            return
        self._aborting = False
        self._written_bytes = 0
        silence = bytes(self.blocksize * self.channels * 2)
        self._write_pcm(silence)
        self._underruns = self._track.getUnderrunCount()
        self._track.play()
        self._running = True
        self._thread = threading.Thread(target=self._audio_loop, daemon=True)
        self._thread.start()

    def _abort_output(self):
        self._aborting = True
        self._running = False
        self._track.pause()
        self._track.flush()

    def stop(self):
        """Stop after the final submitted samples have played."""
        if not self._running:
            return
        self._running = False
        deadline = monotonic() + .5 + self._buffer_size / (2 * self.channels * self.samplerate)
        if self._thread:
            self._thread.join(timeout=max(0.0, deadline - monotonic()))
            if self._thread.is_alive():
                self._abort_output()
                raise RuntimeError("AudioTrack hat den letzten Schreibvorgang nicht beendet")
            self._thread = None
        frames = self._written_bytes // (2 * self.channels)
        while not self._aborting and (self._track.getPlaybackHeadPosition() & 0xFFFFFFFF) < frames:
            if monotonic() >= deadline:
                self._abort_output()
                raise RuntimeError("AudioTrack hat die Ausblendung nicht vollständig abgespielt")
            sleep(.005)
        self._track.stop()

    def close(self):
        """Release resources, discarding queued audio if still running."""
        if self._running or (self._thread and self._thread.is_alive()):
            self._abort_output()
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None
        self._track.release()

    def _write_pcm(self, data):
        offset = 0
        while offset < len(data):
            written = self._track.write(data, offset, len(data) - offset)
            if written <= 0:
                raise RuntimeError(f"AudioTrack.write: {written}")
            offset += written
            self._written_bytes += written

    def _audio_loop(self):
        """Write complete stereo blocks and stop if AudioTrack reports a gap."""
        outdata = np.empty((self.blocksize, self.channels), dtype=np.float32)
        try:
            while self._running:
                if self.callback:
                    self.callback(outdata, self.blocksize, None, None)
                else:
                    outdata.fill(0)
                if self._track.getUnderrunCount() != self._underruns:
                    raise RuntimeError("AudioTrack meldet einen Pufferaussetzer")
                if not self._aborting:
                    self._write_pcm((outdata * 32767).astype("<i2").tobytes())
        except Exception as error:
            if not self._aborting and self.on_error:
                self.on_error(str(error))
            self._abort_output()


def _load_sounddevice():
    """Load desktop audio on demand, using PortAudio from the portable bundle."""
    import sys

    bundle_dir = getattr(sys, "_MEIPASS", None)
    if bundle_dir is None:
        import sounddevice

        return sounddevice

    import ctypes.util
    from pathlib import Path

    with _sounddevice_import_lock:
        find_library = ctypes.util.find_library
        bundled_library = Path(bundle_dir) / "libportaudio.so.2"

        def find_packaged_library(name):
            if name == "portaudio":
                return str(bundled_library)
            return find_library(name)

        ctypes.util.find_library = find_packaged_library
        try:
            import sounddevice

            return sounddevice
        finally:
            ctypes.util.find_library = find_library


def create_audio_stream(
    samplerate: int = 44100,
    channels: int = 2,
    blocksize: int = 1024,
    dtype: str = 'float32',
    callback: Callable = None,
    on_error: Callable = None,
):
    """
    Factory function: creates the appropriate audio stream for the platform.

    On Android → AndroidAudioStream (AudioTrack)
    On Desktop → sounddevice.OutputStream (PortAudio)
    """
    if is_android():
        stream = AndroidAudioStream(
            samplerate=samplerate,
            channels=channels,
            blocksize=blocksize,
            dtype=dtype,
            callback=callback, on_error=on_error,
        )
        return stream
    else:
        sounddevice = _load_sounddevice()
        stream = sounddevice.OutputStream(
            samplerate=samplerate,
            channels=channels,
            blocksize=blocksize,
            dtype=dtype,
            callback=callback,
            latency='high',  # prefer stability over low latency
        )
        return stream
