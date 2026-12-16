import android.media.AudioTrack;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import org.estim2b.audio.AudioTrackWriter;

public final class AudioTrackWriterTest {
    public static void main(String[] args) throws InterruptedException {
        drainsQueuedPcmInOrder();
        checksUnderrunsAgainstTheFinalPlaybackHead();
        discardsQueuedPcmAndReleasesAProducerAfterUnderrun();
        defersReleaseUntilTheNativeWriteExits();
    }

    private static void drainsQueuedPcmInOrder() throws InterruptedException {
        AudioTrack track = new AudioTrack(false);
        AudioTrackWriter writer = new AudioTrackWriter(track, 2, 0, 4, 1);
        check(writer.submit(new byte[]{1, 2}), "first block accepted");
        check(writer.submit(new byte[]{3, 4}), "second block accepted");
        writer.start();
        writer.finish();
        writer.join(1000);
        check(!writer.isAlive(), "writer finished after draining");
        check(track.samples.equals(List.of((byte) 1, (byte) 2, (byte) 3, (byte) 4)), "PCM order");
        check(writer.getWrittenBytes() == 8, "prefill and queued bytes counted");
    }

    private static void discardsQueuedPcmAndReleasesAProducerAfterUnderrun() throws InterruptedException {
        AudioTrack track = new AudioTrack(true);
        AudioTrackWriter writer = new AudioTrackWriter(track, 1, 0, 0, 1);
        writer.start();
        try {
            check(writer.submit(new byte[]{1}), "first block accepted");
            check(track.writing.await(1, TimeUnit.SECONDS), "writer entered native write");
            check(writer.submit(new byte[]{2}), "second block accepted while write is blocked");

            AtomicBoolean accepted = new AtomicBoolean(true);
            Thread producer = new Thread(() -> {
                try {
                    accepted.set(writer.submit(new byte[]{3}));
                } catch (InterruptedException error) {
                    Thread.currentThread().interrupt();
                }
            });
            producer.start();
            track.underruns.incrementAndGet();
            track.writable.countDown();
            writer.join(1000);
            producer.join(1000);

            check(!writer.isAlive() && !producer.isAlive(), "fault releases the writer and producer");
            check(!accepted.get(), "producer observes the failure");
            check(writer.hadUnderrun() && writer.getFailure() != null, "underrun is reported");
            check(track.samples.equals(List.of((byte) 1)), "queued PCM discarded after underrun");
            check(track.paused && track.flushed, "track paused and flushed");
        } finally {
            writer.abort();
            track.writable.countDown();
            writer.join(1000);
        }
    }

    private static void checksUnderrunsAgainstTheFinalPlaybackHead() throws InterruptedException {
        checkFinalWriteUnderrun(false);
        checkFinalWriteUnderrun(true);
    }

    private static void checkFinalWriteUnderrun(boolean fullyPlayed) throws InterruptedException {
        AudioTrack track = new AudioTrack(true);
        AudioTrackWriter writer = new AudioTrackWriter(track, 1, 0, 0, 1);
        check(writer.submit(new byte[]{1}), "final block accepted");
        writer.start();
        try {
            check(track.writing.await(1, TimeUnit.SECONDS), "writer entered final native write");
            writer.finish();
            track.playbackHead.set(fullyPlayed ? 1 : 0);
            track.underruns.incrementAndGet();
        } finally {
            track.writable.countDown();
            writer.join(1000);
        }
        check(!writer.isAlive(), "writer exited after the final write");
        check(writer.hadUnderrun() == !fullyPlayed, "only exhaustion at the final playback head is expected");
        check(track.samples.equals(List.of((byte) 1)), "final block written");
    }

    private static void defersReleaseUntilTheNativeWriteExits() throws InterruptedException {
        AudioTrack track = new AudioTrack(true);
        track.ignoreInterrupts = true;
        AudioTrackWriter writer = new AudioTrackWriter(track, 2, 0, 0, 1);
        writer.start();
        try {
            check(writer.submit(new byte[]{1}), "first block accepted");
            check(track.writing.await(1, TimeUnit.SECONDS), "writer entered native write");
            check(writer.submit(new byte[]{2}), "second block queued");
            writer.abort();
            writer.releaseWhenStopped();
            check(track.paused && track.flushed, "stop pauses and flushes before release");
            check(!track.released, "track remains owned by the active writer");
        } finally {
            writer.abort();
            writer.releaseWhenStopped();
            track.writable.countDown();
            writer.join(1000);
        }
        check(!writer.isAlive() && track.released, "released after native write finishes");
        check(track.samples.equals(List.of((byte) 1)), "queued block discarded on stop");
    }

    private static void check(boolean condition, String description) {
        if (!condition) {
            throw new AssertionError(description);
        }
    }
}
