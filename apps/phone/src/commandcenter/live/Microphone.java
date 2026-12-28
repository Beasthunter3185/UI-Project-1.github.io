package commandcenter.live;

import android.annotation.SuppressLint;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.media.audiofx.AcousticEchoCanceler;
import java.io.IOException;
import java.util.function.Consumer;

/** On only between its making and close(). Its sound goes to the talk and nowhere else. */
final class Microphone {
    private static final int RATE = 16000, PIECE = 1600;  // 0.1 seconds, as the ears want it.
    private final AudioRecord record;
    private AcousticEchoCanceler echo;
    private volatile boolean open = true;
    volatile double level;

    @SuppressLint("MissingPermission")  // MainActivity asks before a talk starts.
    Microphone(Consumer<byte[]> give) throws IOException {
        int size = Math.max(AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT), RATE);
        // This source removes what the loudspeaker plays, as in a phone call.
        record = new AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, size);
        if (record.getState() != AudioRecord.STATE_INITIALIZED) { record.release(); throw new IOException("The microphone cannot be used now."); }
        if (AcousticEchoCanceler.isAvailable()) {
            echo = AcousticEchoCanceler.create(record.getAudioSessionId());
            if (echo != null) echo.setEnabled(true);
        }
        record.startRecording();
        new Thread(() -> listen(give), "live-microphone").start();
    }

    private void listen(Consumer<byte[]> give) {
        short[] piece = new short[PIECE];
        while (open) {
            int count = record.read(piece, 0, PIECE);
            if (count < 0) break;
            if (count == 0 || !open) continue;
            level = Sound.loudness(piece, count);
            byte[] bytes = new byte[count * 2];
            for (int i = 0; i < count; i++) { bytes[i * 2] = (byte) piece[i]; bytes[i * 2 + 1] = (byte) (piece[i] >> 8); }
            give.accept(bytes);
        }
        if (echo != null) echo.release();
        record.release();
    }

    void close() {
        open = false;
        level = 0;
        try { record.stop(); } catch (IllegalStateException exc) { /* It had stopped by itself. */ }
    }
}
