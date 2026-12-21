package org.biomerte.room;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** The only peer is the loopback socket forwarded by adb reverse. */
final class RoomTransport {
    static final int IMAGE_LIMIT = 4 * 1024 * 1024;
    private final String base, bearer;

    RoomTransport(int port, String token) {
        if (token == null || token.isEmpty() || token.contains("\n") || token.contains("\r"))
            throw new IllegalArgumentException("Invalid pairing token");
        base = "http://127.0.0.1:" + port + "/api/";
        bearer = "Bearer " + token;
    }

    static String id(String value) {
        if (value == null || !value.matches("[A-Za-z0-9_-]{1,160}"))
            throw new IllegalArgumentException("Invalid command ID");
        return value;
    }

    String poll() throws IOException {
        return new String(request("phone", "GET", null, null), StandardCharsets.UTF_8);
    }

    void ack(String json) throws IOException {
        request("ack", "POST", json.getBytes(StandardCharsets.UTF_8), null);
    }

    byte[] image(String id) throws IOException {
        return request("image/" + id(id), "GET", null, null);
    }

    byte[] frame() throws IOException {
        return request("camera.jpg", "GET", null, null);
    }

    void capture(String id, byte[] jpeg, String source) throws IOException {
        if (!"camera2".equals(source) && !"renderer".equals(source))
            throw new IllegalArgumentException("Unknown camera source");
        if (jpeg.length == 0 || jpeg.length > IMAGE_LIMIT) throw new IOException("Invalid photo size");
        request("capture/" + id(id), "PUT", jpeg, source);
    }

    static final class Status extends IOException {
        final int code;
        Status(int code) { super("Room HTTP " + code); this.code = code; }
    }

    private byte[] request(String path, String method, byte[] body, String source) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(base + path).openConnection(Proxy.NO_PROXY);
        c.setConnectTimeout(2000);
        c.setReadTimeout(4000);
        c.setInstanceFollowRedirects(false);
        c.setUseCaches(false);
        c.setRequestMethod(method);
        c.setRequestProperty("Authorization", bearer);
        if (path.equals("phone")) c.setRequestProperty("X-Room-Participants", "1");
        try {
            if (body != null) {
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(body.length);
                c.setRequestProperty("Content-Type", source == null ? "application/json" : "image/jpeg");
                if (source != null) c.setRequestProperty("X-Camera-Source", source);
                try (OutputStream out = c.getOutputStream()) { out.write(body); }
            }
            int code = c.getResponseCode();
            if (code < 200 || code >= 300) throw new Status(code);
            if (code == 204) return new byte[0];
            try (InputStream in = c.getInputStream()) {
                return read(in, path.equals("phone") ? 1024 * 1024 : IMAGE_LIMIT);
            }
        } finally { c.disconnect(); }
    }

    static byte[] read(InputStream in, int limit) throws IOException {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        byte[] chunk = new byte[8192];
        for (int n; (n = in.read(chunk)) != -1;) {
            if (bytes.size() + n > limit) throw new IOException("Room response too large");
            bytes.write(chunk, 0, n);
        }
        return bytes.toByteArray();
    }
}
