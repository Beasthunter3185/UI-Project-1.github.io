package commandcenter.live;

/** Arithmetic with sound: loudness and the two effects a voice can have (as in dashboard/live-sound.js). */
final class Sound {
    private final double[] keep = new double[8];
    private double[] high, low;
    private double turn;
    private String effect = "none";
    private int rate = 24000;

    /** 0 to 1, as an ear hears it: speech lies between about -50 and -12 dB. */
    static double loudness(short[] samples, int count) {
        double sum = 0;
        for (int i = 0; i < count; i++) sum += (samples[i] / 32768.0) * (samples[i] / 32768.0);
        return Math.max(0, Math.min(1, (10 * Math.log10(sum / Math.max(count, 1) + 1e-10) + 50) / 38));
    }

    void set(int rate, String effect) {
        this.rate = rate;
        this.effect = effect;
        java.util.Arrays.fill(keep, 0);
        high = filter(400, true);
        low = filter(2800, false);
    }

    // A second-order filter with the same shape as the browser's (quality of 1 dB).
    private double[] filter(double hertz, boolean highpass) {
        double w = 2 * Math.PI * hertz / rate, cos = Math.cos(w), alpha = Math.sin(w) / (2 * Math.pow(10, 1 / 20.0)), a0 = 1 + alpha;
        double side = (highpass ? 1 + cos : 1 - cos) / 2, middle = highpass ? -(1 + cos) : 1 - cos;
        return new double[] {side / a0, middle / a0, side / a0, -2 * cos / a0, (1 - alpha) / a0};
    }

    private double pass(double[] f, int at, double x) {
        double y = f[0] * x + f[1] * keep[at] + f[2] * keep[at + 1] - f[3] * keep[at + 2] - f[4] * keep[at + 3];
        keep[at + 1] = keep[at]; keep[at] = x; keep[at + 3] = keep[at + 2]; keep[at + 2] = y;
        return y;
    }

    void apply(short[] samples) {
        if (effect.equals("radio"))
            for (int i = 0; i < samples.length; i++) samples[i] = whole(pass(low, 4, pass(high, 0, samples[i] * 1.4)));
        else if (effect.equals("robot"))
            for (int i = 0; i < samples.length; i++) {
                samples[i] = whole(samples[i] * (Math.sin(turn) + 0.45));
                turn = (turn + 2 * Math.PI * 55 / rate) % (2 * Math.PI);
            }
    }

    private static short whole(double x) { return (short) Math.max(-32768, Math.min(32767, Math.round(x))); }
}
