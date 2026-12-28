package commandcenter.live;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;

/**
 * One live talk. The coordinator leads it (coordinator/live_talk.py); this gives it the microphone's sound, plays his,
 * and shows the state it is told, as dashboard/live.js does. No Android in here, so it is tested on any computer.
 * Everything runs in one thread, except the microphone's sound.
 */
final class Talk implements WebSocket.Listener {
    /** The phone's side: microphone, loudspeaker and screen. */
    interface Body {
        void voice(int rate, double pitch, String effect);
        void play(byte[] bytes);
        void hush();
        double left();  // Seconds of his sound that are still to be heard.
        void microphone(boolean on) throws IOException;
        void show();
        void over(String why);
    }

    static final long LOST_MS = 15000;
    private final ScheduledExecutorService loop = Executors.newSingleThreadScheduledExecutor();
    private final String address;
    private final Body body;
    private volatile WebSocket socket;
    private ScheduledFuture<?> playing;
    private String chat, pausedFor;
    private long lostAt;
    private boolean ended, interrupt;
    // What the screen shows.
    volatile String state = "starting", why = "", you = "", answer = "", note = "";
    volatile boolean card;

    Talk(String address, boolean interrupt, Body body) {
        this.address = address;
        this.interrupt = interrupt;
        this.body = body;
    }

    void start() { later(() -> { if (!join()) end("unreachable"); }, 0); }
    void tap() { later(() -> tell("paused".equals(state) ? "{\"resume\":true}" : "{\"stop\":true}"), 0); }
    void pause(String reason) { later(() -> { if (!"paused".equals(state)) tell("{\"pause\":" + Json.quote(reason) + "}"); }, 0); }
    void interrupting(boolean on) { later(() -> { interrupt = on; tell("{\"interrupt\":" + on + "}"); }, 0); }
    void end(String reason) { later(() -> finish(reason), 0); }

    /** The microphone's thread. If the line is slow, this waits and the microphone drops sound, so nothing piles up. */
    void heard(byte[] bytes) {
        WebSocket to = socket;
        if (to != null) try { to.sound(bytes); } catch (IOException exc) { to.close(); }
    }

    @Override public void text(String message) { later(() -> on(Json.object(message)), 0); }
    @Override public void sound(byte[] bytes) { later(() -> { if (!ended) body.play(bytes); }, 0); }
    @Override public void closed() { later(this::lost, 0); }

    private ScheduledFuture<?> later(Runnable work, long ms) {
        try { return loop.schedule(work, ms, TimeUnit.MILLISECONDS); } catch (RejectedExecutionException exc) { return null; }  // It has ended.
    }

    private void tell(String message) {
        WebSocket to = socket;
        if (to != null) try { to.text(message); } catch (IOException exc) { to.close(); }
    }

    private String ticket() throws IOException {
        HttpURLConnection ask = (HttpURLConnection) new URL(address + "/api/voice/ticket").openConnection();
        ask.setConnectTimeout(8000);
        ask.setReadTimeout(8000);
        ask.setInstanceFollowRedirects(false);
        ask.setRequestMethod("POST");
        ask.setRequestProperty("Content-Type", "application/json");
        ask.setRequestProperty("Origin", address);
        ask.setDoOutput(true);
        ask.getOutputStream().write('{');
        ask.getOutputStream().write('}');
        int code = ask.getResponseCode();
        try (InputStream in = code < 400 ? ask.getInputStream() : ask.getErrorStream()) {
            Map<String, Object> reply = Json.object(new String(in == null ? new byte[0] : read(in), StandardCharsets.UTF_8));
            if (reply.get("ticket") instanceof String) return (String) reply.get("ticket");
            throw new IOException(reply.get("detail") instanceof String ? (String) reply.get("detail") : "This address is not a dashboard with a voice.");
        } finally {
            ask.disconnect();
        }
    }

    private static byte[] read(InputStream in) throws IOException {
        byte[] all = new byte[20000];
        int size = 0;
        for (int n = in.read(all); n > 0 && size < all.length; n = in.read(all, size, all.length - size)) size += n;
        return java.util.Arrays.copyOf(all, size);
    }

    private boolean join() {
        try {
            String ticket = ticket();
            WebSocket made = new WebSocket(address, "/live");
            Thread reader = new Thread(() -> made.listen(this), "live-reader");
            reader.setDaemon(true);
            socket = made;
            lostAt = 0;
            tell("{\"ticket\":" + Json.quote(ticket) + "}");
            tell("{\"live\":{\"interrupt\":" + interrupt + ",\"chat_id\":" + (chat == null ? "null" : Json.quote(chat))
                    + ",\"paused\":" + (pausedFor == null ? "null" : Json.quote(pausedFor)) + "}}");
            reader.start();
            return true;
        } catch (IOException | RuntimeException exc) {
            note = exc.getMessage() == null ? "No connection. Is Tailscale on?" : exc.getMessage();
            return false;
        }
    }

    private void lost() {
        if (ended) return;
        socket = null;
        if (lostAt == 0) lostAt = System.nanoTime();
        state = "starting";
        why = "";
        body.show();
        later(this::again, 1000);
    }

    private void again() {
        if (ended) return;
        if ((System.nanoTime() - lostAt) / 1000000 > LOST_MS) finish("lost");
        else if (!join()) later(this::again, 1000);
    }

    private static String word(Map<String, Object> m, String name) { return m.get(name) instanceof String ? (String) m.get(name) : ""; }

    @SuppressWarnings("unchecked")
    private void on(Map<String, Object> m) {
        if (ended) return;
        if (m.get("voice") instanceof Map) {
            Map<String, Object> v = (Map<String, Object>) m.get("voice");
            body.voice(((Double) v.get("rate")).intValue(), (Double) v.get("pitch"), word(v, "effect"));
        }
        if (m.containsKey("hush")) body.hush();
        if ("read".equals(m.get("done"))) {  // His last sound was heard: only then does the time of silence begin.
            if (playing != null) playing.cancel(false);
            playing = later(() -> tell("{\"played\":true}"), (long) (body.left() * 1000) + 150);
        }
        if (!word(m, "chat_id").isEmpty()) chat = word(m, "chat_id");
        if (!word(m, "you").isEmpty()) { you = word(m, "you"); answer = note = ""; card = false; }
        if (m.get("answer") instanceof Map) {
            Map<String, Object> a = (Map<String, Object>) m.get("answer");
            answer = word(a, "text");
            card = Boolean.TRUE.equals(a.get("card"));
        }
        for (String name : new String[] {"waiting", "error", "deaf"}) if (!word(m, name).isEmpty()) note = word(m, name);
        if (m.containsKey("end")) { finish("device"); return; }
        if (!word(m, "state").isEmpty()) {
            state = word(m, "state");
            why = word(m, "why");
            pausedFor = "paused".equals(state) ? why : null;  // Stays so after a lost connection.
            if ("speaking".equals(state)) note = "";
            else if ("thinking".equals(state)) card = false;
            else if ("card".equals(state)) card = true;
            if ("over".equals(state)) { finish(why); return; }
            try { body.microphone(!"paused".equals(state)); } catch (IOException exc) { note = exc.getMessage(); }
        }
        body.show();
    }

    private void finish(String reason) {
        if (ended) return;
        ended = true;
        state = "over";
        why = reason;
        if (socket != null) socket.close();
        socket = null;
        try { body.microphone(false); } catch (IOException exc) { /* It was off. */ }
        body.hush();
        body.over(reason);
        loop.shutdownNow();
    }
}
