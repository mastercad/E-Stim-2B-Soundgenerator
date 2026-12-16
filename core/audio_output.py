"""One physical audio stream, shared by the app's playback engines."""

from threading import Lock

from .android_audio import AndroidAudioStream, create_audio_stream


class _PlaybackConnection:
    def __init__(self, output, config, callback, on_error):
        self.output = output
        self.config = config
        self.callback = callback
        self.on_error = on_error

    def start(self):
        self.output._attach(self)

    def stop(self):
        self.output._detach(self, drain=True)

    def close(self):
        self.output._detach(self, drain=False)

    @property
    def abort_on_stop(self):
        return self.output._uses_android_backend()


class SharedAudioOutput:
    """Keep the device clocked with digital silence between playback requests."""

    def __init__(self):
        self._lifecycle = Lock()
        self._lock = Lock()
        self._render_lock = Lock()
        self._generation = None
        self._connection = None
        self._backend = None
        self._config = None
        self._failed = False
        self._recover_underrun = False

    def open(self, *, samplerate, channels, blocksize, dtype, callback, on_error):
        config = dict(samplerate=samplerate, channels=channels, blocksize=blocksize, dtype=dtype)
        return _PlaybackConnection(self, config, callback, on_error)

    def _uses_android_backend(self):
        with self._lock:
            return isinstance(self._backend, AndroidAudioStream)

    def _attach(self, connection):
        with self._lifecycle:
            with self._lock:
                if self._connection is connection:
                    return
                if self._connection is not None:
                    raise RuntimeError("Die Audioausgabe wird bereits verwendet")
                failed = self._failed
                backend = self._backend
            if self._render_lock.locked():
                # An idle callback can briefly hold the lock. A stuck callback
                # from a retired stream must finish before the engine is reused.
                if not self._render_lock.acquire(timeout=.25):
                    raise RuntimeError("Der vorherige Audioblock ist noch aktiv")
                self._render_lock.release()
            if failed or self._config != connection.config:
                recover_underrun = self._recover_underrun or (failed and getattr(backend, "had_underrun", False))
                self._recover_underrun = False
                self._retire_backend()
                self._start_backend(connection, recover_underrun)
            else:
                with self._lock:
                    if self._failed:
                        raise RuntimeError("Audioausgabe konnte nicht gestartet werden")
                    self._connection = connection

    def _start_backend(self, connection, recover_underrun):
        generation = object()
        backend = create_audio_stream(
            **connection.config,
            callback=lambda *args: self._render(generation, *args),
            on_error=lambda message: self._on_backend_error(generation, message),
            recover_underrun=recover_underrun,
        )
        with self._lock:
            self._generation = generation
            self._backend = backend
            self._config = connection.config
            if isinstance(backend, AndroidAudioStream):
                self._connection = connection
        try:
            backend.start()
            with self._lock:
                if self._failed:
                    raise RuntimeError("Audioausgabe konnte nicht gestartet werden")
                self._connection = connection
        except Exception:
            self._recover_underrun = getattr(backend, "had_underrun", False)
            self._retire_backend()
            raise

    def _detach(self, connection, *, drain):
        with self._lifecycle:
            with self._lock:
                if self._connection is not connection:
                    return
                backend = self._backend
                android = isinstance(backend, AndroidAudioStream)
                if not drain:
                    self._connection = None
            if android:
                try:
                    if drain:
                        backend.stop()
                finally:
                    self._recover_underrun = backend.had_underrun
                    self._retire_backend()
            if not self._render_lock.acquire(timeout=.25):
                raise RuntimeError("Der vorherige Audioblock ist noch aktiv")
            try:
                if drain and not android:
                    with self._lock:
                        self._connection = None
            finally:
                self._render_lock.release()

    def _render(self, generation, outdata, frames, time_info, status):
        with self._render_lock:
            with self._lock:
                connection = self._connection if generation is self._generation else None
            if connection is None:
                outdata.fill(0)
            else:
                connection.callback(outdata, frames, time_info, status)
                with self._lock:
                    if generation is not self._generation or connection is not self._connection:
                        outdata.fill(0)

    def _on_backend_error(self, generation, message):
        with self._lock:
            if generation is not self._generation:
                return
            self._failed = True
            if self._connection is not None:
                self._connection.on_error(message)

    def _retire_backend(self):
        with self._lock:
            self._generation = None
            self._connection = None
            self._failed = False
            backend, self._backend = self._backend, None
            self._config = None
        if backend is not None:
            backend.close()

    def close(self):
        with self._lifecycle:
            self._retire_backend()
