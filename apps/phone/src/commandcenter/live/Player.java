package commandcenter.live;

import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioTrack;
import java.util.ArrayDeque;

/** Plays his voice while it still arrives. Knows how loud it is right now, and how much is still to be heard. */
final class Player implements Runnable {
    private static final int PIECE = 480;
    private final ArrayDeque<short[]> waiting = new ArrayDeque<>();
    private final ArrayDeque<double[]> levels = new ArrayDeque<>();  // {frame at which it ends, loudness}
    private final Sound sound = new Sound();
    private AudioTrack track;
    private int rate = 24000, waitingFrames;
    private double pitch = 1;
    private String effect = "none";
    private long began, written, lastReal;  // Frames given to the phone; the last one of them that was his voice.
    private int odd = -1;
    private boolean open = true;

    Player() {
        sound.set(rate, effect);
        new Thread(this, "live-player").start();
    }

    synchronized void voice(int rate, double pitch, String effect) {
        if (this.rate != rate || this.pitch != pitch) release();
        this.rate = rate; this.pitch = pitch; this.effect = effect;
        sound.set(rate, effect);
    }

    /** Pieces may end in the middle of a number: the odd byte waits for the next one. */
    synchronized void play(byte[] bytes) {
        int from = odd >= 0 ? 1 : 0, count = (bytes.length + from) / 2;
        short[] all = new short[count];
        for (int i = 0; i < count; i++) {
            int low = i * 2 - from < 0 ? odd : bytes[i * 2 - from] & 255;
            all[i] = (short) (low | bytes[i * 2 + 1 - from] << 8);
        }
        odd = (bytes.length + from) % 2 == 1 ? bytes[bytes.length - 1] & 255 : -1;
        sound.apply(all);
        for (int at = 0; at < count; at += PIECE) waiting.add(java.util.Arrays.copyOfRange(all, at, Math.min(count, at + PIECE)));
        waitingFrames += count;
        notifyAll();
    }

    synchronized void hush() {
        waiting.clear(); levels.clear();
        waitingFrames = 0; odd = -1;
        release();
    }

    synchronized double left() { return (waitingFrames + Math.max(0, lastReal - heard())) / (rate * pitch); }

    synchronized double level() {
        long at = heard();
        while (!levels.isEmpty() && levels.peek()[0] < at) levels.poll();
        return levels.isEmpty() ? 0 : levels.peek()[1];
    }

    synchronized void close() { open = false; hush(); notifyAll(); }

    private long heard() { return track == null ? written : track.getPlaybackHeadPosition() & 0xffffffffL; }

    private void release() {
        if (track != null) { track.pause(); track.flush(); track.release(); }
        track = null;
        written = lastReal = 0;
    }

    private void begin() {
        int played = (int) Math.round(rate * pitch);
        AudioFormat format = new AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT).setSampleRate(played).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build();
        track = new AudioTrack.Builder().setAudioFormat(format).setTransferMode(AudioTrack.MODE_STREAM)
                .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                .setBufferSizeInBytes(Math.max(AudioTrack.getMinBufferSize(played, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT), played * 2 / 5)).build();
        track.play();
        began = System.nanoTime();
    }

    /** One step. Returns how long to wait before the next. The phone starts to play only when its buffer is full, so silence follows the voice. */
    private synchronized int step() throws InterruptedException {
        while (open && waiting.isEmpty() && (track == null || heard() > lastReal + rate / 2)) {
            release();
            wait();
        }
        if (!open) return 0;
        if (track == null) begin();
        if (waiting.isEmpty()) {  // The next piece is late or there is none. Add silence only when the phone is about to run dry.
            boolean started = heard() > 0;
            if (started ? written - heard() > rate * 0.06 : System.nanoTime() - began < 150_000_000L) return 10;
        }
        short[] piece = waiting.isEmpty() ? new short[PIECE] : waiting.peek();
        int done = track.write(piece, 0, piece.length, AudioTrack.WRITE_NON_BLOCKING);
        if (done < 0) { release(); return 100; }
        if (done == 0) return 10;
        written += done;
        if (!waiting.isEmpty()) {
            waiting.poll();
            waitingFrames -= done;
            if (done < piece.length) waiting.addFirst(java.util.Arrays.copyOfRange(piece, done, piece.length));
            lastReal = written;
            levels.add(new double[] {written, Sound.loudness(piece, done)});
        }
        return 0;
    }

    @Override public void run() {
        try {
            while (true) {
                int pause = step();
                synchronized (this) { if (!open) return; }
                if (pause > 0) Thread.sleep(pause);
            }
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
        }
    }
}
