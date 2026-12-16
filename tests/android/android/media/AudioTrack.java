package android.media;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicInteger;

public class AudioTrack {
    public final AtomicInteger underruns = new AtomicInteger();
    public final AtomicInteger playbackHead = new AtomicInteger();
    public final CountDownLatch writing = new CountDownLatch(1);
    public final CountDownLatch writable;
    public final List<Byte> samples = new ArrayList<>();
    public boolean paused;
    public boolean flushed;
    public volatile boolean released;
    public boolean ignoreInterrupts;

    public AudioTrack(boolean blockWrites) {
        writable = new CountDownLatch(blockWrites ? 1 : 0);
    }

    public int getUnderrunCount() {
        return underruns.get();
    }

    public int getPlaybackHeadPosition() {
        return playbackHead.get();
    }

    public int write(byte[] pcm, int offset, int length) {
        writing.countDown();
        while (true) {
            try {
                writable.await();
                break;
            } catch (InterruptedException error) {
                if (!ignoreInterrupts) {
                    Thread.currentThread().interrupt();
                    return -1;
                }
            }
        }
        for (int i = offset; i < offset + length; i++) {
            samples.add(pcm[i]);
        }
        return length;
    }

    public void pause() {
        paused = true;
    }

    public void flush() {
        flushed = true;
    }

    public void release() {
        released = true;
    }
}
