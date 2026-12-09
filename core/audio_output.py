"""One physical audio stream, shared by the app's playback engines."""

from threading import Lock

from .android_audio import create_audio_stream


class _PlaybackConnection:
    def __init__(self, output, config, callback, on_error):
        self.output = output
        self.config = config
        self.callback = callback
        self.on_error = on_error

    def start(self):
        self.output._attach(self)

    def stop(self):
        self.output._detach(self)

    close = stop


class SharedAudioOutput:
    """Keep the device clocked with digital silence between playback requests."""

    def __init__(self):
        self._lock = Lock()
        self._connection = None
        self._backend = None
        self._config = None
        self._failed = False

    def open(self, *, samplerate, channels, blocksize, dtype, callback, on_error):
        config = dict(samplerate=samplerate, channels=channels, blocksize=blocksize, dtype=dtype)
        return _PlaybackConnection(self, config, callback, on_error)

    def _attach(self, connection):
        with self._lock:
            if self._connection is not None and self._connection is not connection:
                raise RuntimeError("Die Audioausgabe wird bereits verwendet")
        if self._failed or self._config != connection.config:
            self.close()
        if self._backend is None:
            backend = create_audio_stream(
                **connection.config, callback=self._render, on_error=self._on_backend_error
            )
            try:
                # The backend starts while all callbacks still return zeroes.
                backend.start()
            except Exception:
                backend.close()
                raise
            self._backend = backend
            self._config = connection.config
        with self._lock:
            if self._failed:
                raise RuntimeError("Audioausgabe konnte nicht gestartet werden")
            self._connection = connection

    def _detach(self, connection):
        with self._lock:
            if self._connection is connection:
                self._connection = None

    def _render(self, outdata, frames, time_info, status):
        with self._lock:
            if self._connection is None:
                outdata.fill(0)
            else:
                self._connection.callback(outdata, frames, time_info, status)

    def _on_backend_error(self, message):
        with self._lock:
            self._failed = True
            if self._connection is not None:
                self._connection.on_error(message)

    def close(self):
        with self._lock:
            self._connection = None
            self._failed = False
        backend, self._backend = self._backend, None
        self._config = None
        if backend is not None:
            backend.close()
