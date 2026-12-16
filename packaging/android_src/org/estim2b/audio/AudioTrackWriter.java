package org.estim2b.audio;

import android.media.AudioTrack;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.TimeUnit;

/** Submits buffered PCM without waiting for the Python interpreter. */
public final class AudioTrackWriter extends Thread {
    private final AudioTrack track;
    private final ArrayBlockingQueue<byte[]> queue;
    private final int initialUnderruns;
    private final int frameBytes;
    private volatile long writtenBytes;
    private volatile long lastWriteNanos;
    private long lastWriteCompletedAt;
    private long waitingForPcmSince;
    private volatile boolean draining;
    private volatile boolean aborted;
    private volatile boolean underrun;
    private volatile String failure;
    private boolean releaseRequested;
    private boolean writerExited;
    private boolean trackReleased;

    public AudioTrackWriter(AudioTrack track, int queueBlocks, int initialUnderruns, int prefilledBytes, int frameBytes) {
        super("E-Stim AudioTrack writer");
        this.track = track;
        this.queue = new ArrayBlockingQueue<>(queueBlocks);
        this.initialUnderruns = initialUnderruns;
        this.frameBytes = frameBytes;
        this.writtenBytes = prefilledBytes;
    }

    public boolean submit(byte[] pcm) throws InterruptedException {
        while (!draining && !aborted) {
            if (queue.offer(pcm, 20, TimeUnit.MILLISECONDS)) {
                return !aborted;
            }
        }
        return false;
    }

    public void finish() {
        draining = true;
    }

    public synchronized void abort() {
        if (aborted) {
            return;
        }
        aborted = true;
        queue.clear();
        try {
            track.pause();
            track.flush();
        } catch (IllegalStateException error) {
            if (failure == null) {
                failure = error.toString();
            }
        } finally {
            interrupt();
        }
    }

    public String getFailure() {
        return failure;
    }

    public synchronized void releaseWhenStopped() {
        releaseRequested = true;
        if (writerExited || getState() == State.NEW) {
            releaseTrack();
        }
    }

    private void releaseTrack() {
        if (!trackReleased) {
            trackReleased = true;
            track.release();
        }
    }

    public boolean hadUnderrun() {
        return underrun;
    }

    public long getWrittenBytes() {
        return writtenBytes;
    }

    public long getLastWriteNanos() {
        return lastWriteNanos;
    }

    private void checkUnderrun(boolean holdingPcm) {
        int count = track.getUnderrunCount();
        if (count != initialUnderruns) {
            long playbackHead = track.getPlaybackHeadPosition() & 0xFFFFFFFFL;
            if (!holdingPcm && draining && queue.isEmpty() && playbackHead >= writtenBytes / frameBytes) {
                return;
            }
            underrun = true;
            long now = System.nanoTime();
            throw new IllegalStateException(
                "Underruns=" + (count - initialUnderruns)
                + ", queueBlocks=" + queue.size()
                + ", waitingForPcmMs=" + elapsedMillis(waitingForPcmSince, now)
                + ", sinceLastWriteMs=" + elapsedMillis(lastWriteCompletedAt, now)
            );
        }
    }

    private static long elapsedMillis(long start, long end) {
        return start == 0 ? -1 : TimeUnit.NANOSECONDS.toMillis(end - start);
    }

    @Override
    public void run() {
        try {
            while (!aborted) {
                checkUnderrun(false);
                if (draining && queue.isEmpty()) {
                    return;
                }
                if (queue.isEmpty() && waitingForPcmSince == 0) {
                    waitingForPcmSince = System.nanoTime();
                }
                byte[] pcm = queue.poll(10, TimeUnit.MILLISECONDS);
                if (pcm == null) {
                    continue;
                }
                int offset = 0;
                while (!aborted && offset < pcm.length) {
                    checkUnderrun(true);
                    waitingForPcmSince = 0;
                    long start = System.nanoTime();
                    int written = track.write(pcm, offset, pcm.length - offset);
                    lastWriteCompletedAt = System.nanoTime();
                    lastWriteNanos = lastWriteCompletedAt - start;
                    if (written <= 0) {
                        throw new IllegalStateException("AudioTrack.write: " + written);
                    }
                    offset += written;
                    writtenBytes += written;
                }
            }
        } catch (InterruptedException error) {
            if (!aborted) {
                failure = error.toString();
                abort();
            }
            Thread.currentThread().interrupt();
        } catch (RuntimeException error) {
            if (!aborted) {
                failure = error.toString();
                abort();
            }
        } finally {
            synchronized (this) {
                writerExited = true;
                if (releaseRequested) {
                    releaseTrack();
                }
            }
        }
    }
}
