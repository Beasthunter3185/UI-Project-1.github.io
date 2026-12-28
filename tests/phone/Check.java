package commandcenter.live;

import java.util.Arrays;
import java.util.Locale;

/** Runs the app's parts that need no phone: python -m pytest tests/test_phone_app.py */
public final class Check {
    public static void main(String[] args) throws Exception {
        if (args[0].equals("look")) look(); else if (args[0].equals("sound")) sound(); else talk(args);
    }

    private static void look() {
        for (String state : new String[] {"starting", "listening", "thinking", "speaking", "card", "paused", "over"})
            for (double level : new double[] {0, 0.5, 1}) for (boolean calm : new boolean[] {false, true}) {
                Look o = Look.of(state, level, 5, calm);
                System.out.println(String.format(Locale.ROOT, "%s %.1f %b #%06x %.4f %.4f %s %.4f|%s", state, level, calm, o.colour & 0xffffff, o.size, o.light,
                        o.ring == Look.NONE ? "null" : o.ring == Look.WHOLE ? "whole" : String.format(Locale.ROOT, "%.4f", o.ring), Look.follow(0.5, level, 0.02), Look.line(state, "", calm)));
            }
        for (String typed : new String[] {" Coordinator.tail1.ts.net/#ask", "https://a.ts.net:8443/x", "http://a.ts.net", "https://u:p@a.ts.net", "", "a b"}) System.out.println("address " + Address.clean(typed));
        System.out.println(Json.object("{\"a\": [1, -2.5e1, true, null, {\"b\": \"x\\\"\\u00fc\\n\"}], \"c\":{}}"));
        System.out.println(Json.object("{\"a\": ") + " " + Json.object("[1]") + " " + Json.quote("a\"\\\nü"));
    }

    private static void sound() {
        for (String effect : new String[] {"none", "radio", "robot"}) for (int hertz : new int[] {100, 1000, 8000}) {
            Sound s = new Sound();
            s.set(24000, effect);
            short[] wave = new short[24000];
            for (int i = 0; i < wave.length; i++) wave[i] = (short) (8000 * Math.sin(2 * Math.PI * hertz * i / 24000.0));
            double before = Sound.loudness(wave, wave.length);
            s.apply(wave);
            System.out.println(String.format(Locale.ROOT, "%s %d %.3f %.3f", effect, hertz, before, Sound.loudness(wave, wave.length)));
        }
    }

    /** talk ADDRESS WORD...: says WORD pieces of sound each time he listens; "pause" pauses and goes on, "lost" waits for a lost connection. */
    private static void talk(String[] args) throws Exception {
        final Object lock = new Object();
        final long[] played = {0};
        final Talk[] talk = {null};
        final boolean[] on = {false}, over = {false};
        final String[] last = {""};
        Talk.Body body = new Talk.Body() {
            @Override public void voice(int rate, double pitch, String effect) { System.out.println("voice " + rate + " " + pitch + " " + effect); }
            @Override public void play(byte[] bytes) { played[0] += bytes.length; }
            @Override public void hush() { }
            @Override public double left() { return 0; }
            @Override public void microphone(boolean now) { on[0] = now; }
            @Override public void show() {
                Talk t = talk[0];
                String now = t.state + "|" + t.why + "|" + on[0] + "|" + t.you + "|" + t.answer + "|" + t.note + "|" + t.card;
                if (!now.equals(last[0])) System.out.println(now);
                last[0] = now;
                synchronized (lock) { lock.notifyAll(); }
            }
            @Override public void over(String why) {
                System.out.println("over " + why + " " + talk[0].note + " played " + (played[0] > 0) + " microphone " + on[0]);
                synchronized (lock) { over[0] = true; lock.notifyAll(); }
            }
        };
        talk[0] = new Talk(args[1], true, body);
        talk[0].start();
        for (String word : Arrays.asList(args).subList(2, args.length)) {
            until(lock, () -> over[0] || talk[0].state.equals("listening") && on[0]);
            Thread.sleep(300);
            if (word.equals("pause")) {
                talk[0].pause("call");
                until(lock, () -> talk[0].state.equals("paused"));
                talk[0].tap();
                until(lock, () -> talk[0].state.equals("listening"));
            } else if (word.equals("end")) talk[0].end("");
            else if (word.equals("lost")) until(lock, () -> talk[0].state.equals("starting"));
            else {
                byte[] loud = new byte[1024];
                for (int i = 1; i < loud.length; i += 2) loud[i] = 31;
                for (int i = 0; i < Integer.parseInt(word); i++) talk[0].heard(loud);
                talk[0].heard(new byte[1024]);
                until(lock, () -> over[0] || !talk[0].state.equals("listening"));
            }
        }
        until(lock, () -> over[0]);
    }

    private interface Test { boolean ok(); }

    private static void until(Object lock, Test test) throws InterruptedException {
        long end = System.currentTimeMillis() + 25000;
        synchronized (lock) {
            while (!test.ok()) {
                if (System.currentTimeMillis() > end) { System.out.println("timed out"); System.exit(1); }
                lock.wait(50);
            }
        }
    }
}
