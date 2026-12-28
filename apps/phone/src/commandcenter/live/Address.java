package commandcenter.live;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.Locale;

final class Address {
    private Address() { }

    /** What was typed as https://name, or "" if it is no such address. Never anything without encryption. */
    static String clean(String typed) {
        String text = typed.trim();
        if (text.regionMatches(true, 0, "http://", 0, 7)) return "";
        if (!text.regionMatches(true, 0, "https://", 0, 8)) text = "https://" + text;
        try {
            URI uri = new URI(text);
            if (uri.getHost() == null || uri.getUserInfo() != null) return "";
            return "https://" + uri.getHost().toLowerCase(Locale.ROOT) + (uri.getPort() > 0 && uri.getPort() != 443 ? ":" + uri.getPort() : "");
        } catch (URISyntaxException exc) {
            return "";
        }
    }
}
