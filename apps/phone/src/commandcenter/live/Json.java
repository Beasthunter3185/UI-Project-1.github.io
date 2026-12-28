package commandcenter.live;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Just enough JSON for the talk's short messages. Kept here so that the talk can be tested without Android. */
final class Json {
    private final String text;
    private int at;

    private Json(String text) { this.text = text; }

    @SuppressWarnings("unchecked")
    static Map<String, Object> object(String text) {
        try {
            Object found = new Json(text).value(0);
            return found instanceof Map ? (Map<String, Object>) found : new LinkedHashMap<>();
        } catch (RuntimeException exc) {
            return new LinkedHashMap<>();
        }
    }

    static String quote(String text) {
        StringBuilder out = new StringBuilder("\"");
        for (char c : text.toCharArray()) {
            if (c == '"' || c == '\\') out.append('\\').append(c);
            else if (c < ' ') out.append(String.format("\\u%04x", (int) c));
            else out.append(c);
        }
        return out.append('"').toString();
    }

    private char next() {
        while (Character.isWhitespace(text.charAt(at))) at++;
        return text.charAt(at);
    }

    private boolean took(char c) {
        if (next() != c) return false;
        at++;
        return true;
    }

    private void need(char c) { if (!took(c)) throw new IllegalArgumentException(); }

    private Object value(int depth) {
        if (depth > 20) throw new IllegalArgumentException();
        char c = next();
        if (c == '{') {
            Map<String, Object> out = new LinkedHashMap<>();
            at++;
            if (took('}')) return out;
            do { next(); String name = string(); need(':'); out.put(name, value(depth + 1)); } while (took(','));
            need('}');
            return out;
        }
        if (c == '[') {
            List<Object> out = new ArrayList<>();
            at++;
            if (took(']')) return out;
            do out.add(value(depth + 1)); while (took(','));
            need(']');
            return out;
        }
        if (c == '"') return string();
        int start = at;
        while (at < text.length() && "{}[],: \n\r\t\"".indexOf(text.charAt(at)) < 0) at++;
        String word = text.substring(start, at);
        return word.equals("true") ? Boolean.TRUE : word.equals("false") ? Boolean.FALSE : word.equals("null") ? null : (Object) Double.valueOf(word);
    }

    private String string() {
        need('"');
        StringBuilder out = new StringBuilder();
        for (char c = text.charAt(at++); c != '"'; c = text.charAt(at++)) {
            if (c != '\\') { out.append(c); continue; }
            c = text.charAt(at++);
            if (c == 'u') { out.append((char) Integer.parseInt(text.substring(at, at + 4), 16)); at += 4; }
            else out.append(c == 'n' ? '\n' : c == 't' ? '\t' : c == 'r' ? '\r' : c == 'b' ? '\b' : c == 'f' ? '\f' : c);
        }
        return out.toString();
    }
}
