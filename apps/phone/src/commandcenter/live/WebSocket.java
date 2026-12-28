package commandcenter.live;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Base64;
import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;

/** A WebSocket (RFC 6455) as a client, without a library. Android brings none. */
final class WebSocket {
    interface Listener {
        void text(String message);
        void sound(byte[] bytes);
        void closed();
    }

    private static final int CONNECT_MS = 8000;
    private static final int SILENT_MS = 60000;  // The coordinator sends a ping every 20 seconds.
    private static final int MOST = 1 << 20;
    private final SecureRandom random = new SecureRandom();
    private final Socket raw = new Socket();
    private final DataInputStream in;
    private final OutputStream out;

    /** address: https://name[:port]. Connects, checks the certificate and the name on it, and shakes hands. */
    WebSocket(String address, String path) throws IOException {
        URI uri = URI.create(address);
        boolean secure = "https".equals(uri.getScheme());
        int port = uri.getPort() > 0 ? uri.getPort() : secure ? 443 : 80;
        try {
            raw.connect(new InetSocketAddress(uri.getHost(), port), CONNECT_MS);
            raw.setTcpNoDelay(true);
            raw.setSoTimeout(CONNECT_MS);
            Socket used = raw;
            if (secure) {
                SSLSocket tls = (SSLSocket) ((SSLSocketFactory) SSLSocketFactory.getDefault()).createSocket(raw, uri.getHost(), port, true);
                SSLParameters wanted = tls.getSSLParameters();
                wanted.setEndpointIdentificationAlgorithm("HTTPS");  // Without this, any valid certificate would do.
                tls.setSSLParameters(wanted);
                tls.startHandshake();
                used = tls;
            }
            in = new DataInputStream(new BufferedInputStream(used.getInputStream()));
            out = used.getOutputStream();
            shake(uri.getRawAuthority(), address, path);
            raw.setSoTimeout(SILENT_MS);
        } catch (IOException | RuntimeException exc) {
            close();
            throw exc;
        }
    }

    private void shake(String host, String origin, String path) throws IOException {
        byte[] nonce = new byte[16];
        random.nextBytes(nonce);
        String key = Base64.getEncoder().encodeToString(nonce);
        out.write(("GET " + path + " HTTP/1.1\r\nHost: " + host + "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nOrigin: " + origin
                + "\r\nSec-WebSocket-Key: " + key + "\r\nSec-WebSocket-Version: 13\r\n\r\n").getBytes(StandardCharsets.US_ASCII));
        out.flush();
        String first = line(), accepted = null;
        for (String line = line(); !line.isEmpty(); line = line()) {
            int at = line.indexOf(':');
            if (at > 0 && line.substring(0, at).trim().equalsIgnoreCase("Sec-WebSocket-Accept")) accepted = line.substring(at + 1).trim();
        }
        if (!first.startsWith("HTTP/1.1 101")) throw new IOException("The dashboard refused the connection.");
        try {
            byte[] hash = MessageDigest.getInstance("SHA-1").digest((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").getBytes(StandardCharsets.US_ASCII));
            if (!Base64.getEncoder().encodeToString(hash).equals(accepted)) throw new IOException("This address is not a dashboard.");
        } catch (java.security.NoSuchAlgorithmException exc) {
            throw new IOException(exc);
        }
    }

    private String line() throws IOException {
        StringBuilder text = new StringBuilder();
        for (int c = in.read(); c != '\n'; c = in.read()) {
            if (c < 0) throw new EOFException();
            if (text.length() > 8000) throw new IOException("too long");
            if (c != '\r') text.append((char) c);
        }
        return text.toString();
    }

    /** Reads until the connection ends. Runs in a thread of its own. */
    void listen(Listener to) {
        try {
            ByteArrayOutputStream whole = new ByteArrayOutputStream();
            int kind = 0;
            while (true) {
                int head = in.readUnsignedByte(), code = head & 15;
                long length = in.readUnsignedByte() & 127;
                if (length == 126) length = in.readUnsignedShort();
                else if (length == 127) length = in.readLong();
                if (length < 0 || length + whole.size() > MOST) throw new IOException("too much at once");
                byte[] data = new byte[(int) length];
                in.readFully(data);
                if (code == 8) return;
                if (code == 9) send(10, data);
                if (code >= 8) continue;
                if (code != 0) kind = code;
                whole.write(data);
                if ((head & 128) == 0) continue;  // More of it follows.
                if (kind == 1) to.text(new String(whole.toByteArray(), StandardCharsets.UTF_8));
                else to.sound(whole.toByteArray());
                whole.reset();
            }
        } catch (IOException exc) {
            // The connection is gone, which is told below.
        } finally {
            close();
            to.closed();
        }
    }

    void text(String message) throws IOException { send(1, message.getBytes(StandardCharsets.UTF_8)); }

    void sound(byte[] bytes) throws IOException { send(2, bytes); }

    private synchronized void send(int code, byte[] data) throws IOException {
        byte[] mask = new byte[4];
        random.nextBytes(mask);
        int head = data.length < 126 ? 2 : data.length < 65536 ? 4 : 10;
        byte[] frame = new byte[head + 4 + data.length];
        frame[0] = (byte) (128 | code);
        frame[1] = (byte) (128 | (head == 2 ? data.length : head == 4 ? 126 : 127));
        for (int i = 0; i < head - 2; i++) frame[head - 1 - i] = (byte) ((long) data.length >> (8 * i));
        System.arraycopy(mask, 0, frame, head, 4);
        for (int i = 0; i < data.length; i++) frame[head + 4 + i] = (byte) (data[i] ^ mask[i & 3]);
        out.write(frame);
        out.flush();
    }

    /** Never waits, not even for a write that hangs. */
    void close() {
        try { raw.close(); } catch (IOException exc) { /* It is closed either way. */ }
    }
}
