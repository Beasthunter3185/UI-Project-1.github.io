package commandcenter.live;

/** How the orb looks and what stands above it: the same as dashboard/live-orb.js and live.js (tested to be equal). */
final class Look {
    final int colour;
    final double size, light, ring;  // ring: where the open ring starts, 0 to 1; WHOLE; or NONE.
    static final double NONE = -1, WHOLE = 2;

    private Look(int colour, double size, double light, double ring) { this.colour = colour; this.size = size; this.light = light; this.ring = ring; }

    static Look of(String state, double level, double seconds, boolean calm) {
        boolean thinking = state.equals("thinking"), card = state.equals("card"), speaking = state.equals("speaking");
        boolean quiet = !(thinking || card || speaking || state.equals("listening"));
        double heard = quiet || thinking ? 0 : level;
        int colour = quiet ? 0xff8a94a3 : speaking ? 0xffd8a657 : card ? 0xffff6b5e : 0xff7ad3df;
        return new Look(colour, (quiet ? 0.34 : 0.56) + (calm ? 0 : 0.34 * heard), (quiet ? 0.35 : 0.6) + 0.4 * heard,
                thinking ? (calm ? 0 : (seconds / 4) % 1) : card ? WHOLE : NONE);
    }

    static double follow(double shown, double level, double dt) { return shown + (level - shown) * (1 - Math.exp(-dt / (level > shown ? 0.04 : 0.18))); }

    static String line(String state, String why, boolean interrupt) {
        String reason = why(why);
        if (!reason.isEmpty()) return state.equals("paused") ? reason + " Tap the orb to go on." : reason;
        switch (state) {
            case "starting": return "Connecting";
            case "listening": return "Listening";
            case "thinking": return "Thinking";
            case "speaking": return interrupt ? "Speaking. Talk to interrupt." : "Speaking. Tap the orb to interrupt.";
            case "card": return "Needs your hand";
            case "paused": return "Paused. The microphone is off.";
            default: return "Tap the orb and talk";
        }
    }

    static String why(String why) {
        switch (why) {
            case "quiet": return "Nobody spoke for a minute.";
            case "long": return "You talked for half an hour.";
            case "call": return "Another app or a call needs the sound.";
            case "headphones": return "The headphones were unplugged.";
            case "locked": return "The screen was locked.";
            case "battery": return "The battery is below 15 percent.";
            case "lost": return "The connection was lost.";
            case "device": return "Another device took over.";
            default: return "";
        }
    }
}
