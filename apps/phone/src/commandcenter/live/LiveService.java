package commandcenter.live;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import java.io.IOException;

/** Keeps a talk going when the screen locks or another app is in front. Android shows its notification all the time. */
public final class LiveService extends Service implements Talk.Body {
    static final String END = "end", TAP = "tap", PAUSE = "pause";
    private static final int LOW_BATTERY = 15;
    static volatile LiveService now;         // The talk that is going on, for the screen.
    static volatile String lastWhy = "", lastNote = "";  // How the last one ended.

    Talk talk;
    private Player player;
    private volatile Microphone microphone;
    private AudioFocusRequest focus;
    private PowerManager.WakeLock awake;
    private String shown = "";

    private final BroadcastReceiver events = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) {
            String what = String.valueOf(intent.getAction());
            if (what.equals(AudioManager.ACTION_AUDIO_BECOMING_NOISY)) talk.pause("headphones");
            else if (what.equals(Intent.ACTION_SCREEN_OFF) && !Settings.locked(context)) talk.pause("locked");
            else if (what.equals(Intent.ACTION_BATTERY_CHANGED)) {
                int percent = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, 100) * 100 / Math.max(1, intent.getIntExtra(BatteryManager.EXTRA_SCALE, 100));
                if (percent < LOW_BATTERY && intent.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) == 0) talk.end("battery");
            }
        }
    };

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public int onStartCommand(Intent intent, int flags, int id) {
        String what = intent == null ? "" : String.valueOf(intent.getAction());
        if (talk != null) {
            if (what.equals(END)) talk.end("");
            else if (what.equals(TAP)) talk.tap();
            else if (what.equals(PAUSE)) talk.pause("tap");
        } else if (what.equals(Intent.ACTION_MAIN)) begin();
        else stopSelf();
        return START_NOT_STICKY;  // Android must never start a talk by itself.
    }

    private void begin() {
        NotificationManager notes = getSystemService(NotificationManager.class);
        notes.createNotificationChannel(new NotificationChannel("live", "Live mode", NotificationManager.IMPORTANCE_LOW));
        player = new Player();
        talk = new Talk(Settings.address(this), Settings.interrupt(this), this);
        Notification note = notification();
        if (Build.VERSION.SDK_INT >= 30) startForeground(1, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
        else startForeground(1, note);
        awake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "butler:live");
        awake.setReferenceCounted(false);
        AudioAttributes speech = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT).setAudioAttributes(speech).setWillPauseWhenDucked(true)
                .setOnAudioFocusChangeListener((change) -> { if (change < 0) { focused = false; talk.pause("call"); } else focused = true; }).build();
        IntentFilter wanted = new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY);
        wanted.addAction(Intent.ACTION_SCREEN_OFF);
        wanted.addAction(Intent.ACTION_BATTERY_CHANGED);
        now = this;
        registerReceiver(events, wanted);  // Only messages of Android itself, which no other app can send.
        talk.start();
    }

    private Notification notification() {
        boolean paused = "paused".equals(talk.state);
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, "live").setSmallIcon(R.drawable.orb).setContentTitle("Live mode").setContentText(line())
                .setContentIntent(open).setOngoing(true).setOnlyAlertOnce(true).setVisibility(Notification.VISIBILITY_PUBLIC)
                .addAction(button(paused ? "Go on" : "Pause", paused ? TAP : PAUSE)).addAction(button("End", END)).build();
    }

    private Notification.Action button(String label, String what) {
        PendingIntent does = PendingIntent.getService(this, what.hashCode(), new Intent(this, LiveService.class).setAction(what), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Action.Builder(null, label, does).build();
    }

    String line() { return Look.line(talk.state, talk.why, Settings.interrupt(this)); }

    double level() {
        Microphone from = microphone;
        return "speaking".equals(talk.state) ? player.level() : from == null ? 0 : from.level;
    }

    // --- what the talk asks for (its own thread) ---
    @Override public void voice(int rate, double pitch, String effect) { player.voice(rate, pitch, effect); }
    @Override public void play(byte[] bytes) { player.play(bytes); }
    @Override public void hush() { player.hush(); }
    @Override public double left() { return player.left(); }

    private volatile boolean focused;

    @Override public void microphone(boolean on) throws IOException {
        if (!on) {
            if (microphone != null) microphone.close();
            microphone = null;
            if (awake.isHeld()) awake.release();
        } else if (microphone == null) {
            AudioManager audio = getSystemService(AudioManager.class);
            // Asked for again after a call: a phone in a call refuses, and then the talk stays paused.
            if (!focused && !(focused = audio.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED)) { talk.pause("call"); return; }
            awake.acquire(45 * 60 * 1000L);  // The coordinator asks after 30 minutes whether to go on.
            microphone = new Microphone(talk::heard);
        }
    }

    @Override public void show() {
        if (line().equals(shown)) return;
        shown = line();
        getSystemService(NotificationManager.class).notify(1, notification());
    }

    @Override public void over(String why) {
        lastWhy = why;
        lastNote = "unreachable".equals(why) ? talk.note : "";
        player.close();
        getSystemService(AudioManager.class).abandonAudioFocusRequest(focus);
        new Handler(Looper.getMainLooper()).post(() -> {  // In the main thread, so that no new start comes in between.
            now = null;
            unregisterReceiver(events);
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf();
        });
    }

    @Override public void onDestroy() {
        if (talk != null) talk.end("");
        super.onDestroy();
    }
}
