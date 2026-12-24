"""
Android Audio Backend for E-Stim 2B Sound Generator.

Uses Android's AudioTrack via pyjnius to output real-time audio,
since sounddevice/PortAudio is not available on Android.
"""

import logging
import threading
from time import monotonic, sleep, thread_time
import numpy as np
from typing import Optional, Callable


_sounddevice_import_lock = threading.Lock()
_logger = logging.getLogger(__name__)
BUFFERED_AUDIO_TRACK = object()
_ANDROID_RENDER_AHEAD_BLOCKS = 4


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
        buffer_blocks: int = 6,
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
        self._writer = None
        self._primed = threading.Event()

        # Android AudioTrack setup
        from jnius import autoclass

        self.AudioTrack = autoclass('android.media.AudioTrack')
        self.AudioFormat = autoclass('android.media.AudioFormat')
        self.AudioManager = autoclass('android.media.AudioManager')
        self.AudioTrackWriter = autoclass('org.estim2b.audio.AudioTrackWriter')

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
        # Queue several blocks so a brief scheduling delay does not interrupt playback.
        self._block_bytes = blocksize * channels * 2
        self._buffer_size = max(min_buf, buffer_blocks * self._block_bytes)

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
        self._primed.clear()
        capacity = self._track.getBufferSizeInFrames() * self.channels * 2
        silence = bytes(min(capacity, self._buffer_size - self._block_bytes))
        self._write_pcm(silence)
        self._underruns = self._track.getUnderrunCount()
        self._writer = self.AudioTrackWriter(
            self._track, _ANDROID_RENDER_AHEAD_BLOCKS, self._underruns, len(silence), self.channels * 2
        )
        self._running = True
        self._thread = threading.Thread(target=self._audio_loop, daemon=True)
        self._thread.start()
        if not self._primed.wait(timeout=3.0) or self._aborting:
            self._abort_output()
            raise RuntimeError("AudioTrack konnte den Startpuffer nicht füllen")
        self._track.play()
        self._writer.start()

    def _abort_output(self):
        self._aborting = True
        self._running = False
        self._primed.set()
        if self._writer:
            self._writer.abort()

    @property
    def had_underrun(self):
        return self._writer is not None and self._writer.hadUnderrun()

    def stop(self):
        """Stop after the final submitted samples have played."""
        if not self._running:
            return
        self._running = False
        queued_bytes = self._buffer_size + _ANDROID_RENDER_AHEAD_BLOCKS * self._block_bytes
        deadline = monotonic() + .5 + queued_bytes / (2 * self.channels * self.samplerate)
        if self._thread:
            self._thread.join(timeout=max(0.0, deadline - monotonic()))
            if self._thread.is_alive():
                self._abort_output()
                raise RuntimeError("AudioTrack hat den letzten Schreibvorgang nicht beendet")
            self._thread = None
        self._writer.finish()
        self._writer.join(max(1, round(1000 * (deadline - monotonic()))))
        if self._writer.isAlive() or self._writer.getFailure():
            self._abort_output()
            raise RuntimeError("AudioTrack hat die vorgerechneten Blöcke nicht vollständig abgespielt")
        frames = self._writer.getWrittenBytes() // (2 * self.channels)
        while not self._aborting and (self._track.getPlaybackHeadPosition() & 0xFFFFFFFF) < frames:
            if monotonic() >= deadline:
                self._abort_output()
                raise RuntimeError("AudioTrack hat die Ausblendung nicht vollständig abgespielt")
            sleep(.005)
        self._track.stop()

    def close(self):
        """Release resources, discarding queued audio if still running."""
        if self._running or (self._writer and self._writer.isAlive()):
            self._abort_output()
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._writer:
            self._writer.releaseWhenStopped()
        else:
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
        """Render ahead of the Android writer and stop if it reports a fault."""
        outdata = np.empty((self.blocksize, self.channels), dtype=np.float32)
        render_duration = render_cpu = 0.0
        blocks_to_prime = _ANDROID_RENDER_AHEAD_BLOCKS
        try:
            while self._running:
                render_start = monotonic()
                render_cpu_start = thread_time()
                if self.callback:
                    self.callback(outdata, self.blocksize, BUFFERED_AUDIO_TRACK, None)
                else:
                    outdata.fill(0)
                pcm = (outdata * 32767).astype("<i2").tobytes()
                render_duration = monotonic() - render_start
                render_cpu = thread_time() - render_cpu_start
                if self._aborting:
                    return
                if not self._writer.submit(pcm):
                    if not self._running:
                        return
                    raise RuntimeError(self._writer.getFailure() or "AudioTrack-Schreibthread beendet")
                if blocks_to_prime:
                    blocks_to_prime -= 1
                    if blocks_to_prime == 0:
                        self._primed.set()
        except Exception as error:
            if not self._aborting and self.on_error:
                self.on_error("AudioTrack meldet einen Pufferaussetzer" if self.had_underrun else str(error))
            self._abort_output()
            if self.had_underrun:
                _logger.warning(
                    "AudioTrack underrun, last rendered block %.1f ms (CPU %.1f ms), last native write %.1f ms, %s",
                    render_duration * 1000, render_cpu * 1000, self._writer.getLastWriteNanos() / 1e6,
                    self._writer.getFailure(),
                )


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
    recover_underrun: bool = False,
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
            buffer_blocks=10 if recover_underrun else 6,
        )
        return stream
    else:
        sounddevice = _load_sounddevice()
        # Some desktop devices report "high" latency of less than one callback.
        # Queue several blocks so a brief scheduling delay does not break playback.
        device_latency = sounddevice.query_devices(kind="output")["default_high_output_latency"]
        stream = sounddevice.OutputStream(
            samplerate=samplerate,
            channels=channels,
            blocksize=blocksize,
            dtype=dtype,
            callback=callback,
            latency=max(device_latency, 4 * blocksize / samplerate),
        )
        return stream
