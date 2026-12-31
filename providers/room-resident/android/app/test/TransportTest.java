package org.biomerte.room;

import com.sun.net.httpserver.*;
import java.io.*;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

/** JVM integration test using the actual transport and on-device receipt code. */
public final class TransportTest {
    private static final String TOKEN = "unit-test-credential";
    private static final String ACK = "{\"id\":\"tx1\",\"ok\":true,\"text\":\"Hi 🌱\"}";
    private static final byte[] PHOTO = {(byte) 255, (byte) 216, 0, 1, (byte) 255, (byte) 217};
    private static final AtomicInteger accepted = new AtomicInteger();
    private static final AtomicReference<Throwable> failure = new AtomicReference<>();
    private static final AtomicInteger sends = new AtomicInteger();
    private static final AtomicInteger captures = new AtomicInteger();
    private static final AtomicInteger attempts = new AtomicInteger();
    private static final AtomicInteger redirects = new AtomicInteger();

    private static void check(boolean ok, String message) {
        if (!ok) throw new AssertionError(message);
    }
    private static void handle(HttpExchange e) throws IOException {
        try {
            if (!("Bearer " + TOKEN).equals(e.getRequestHeaders().getFirst("Authorization"))) {
                e.sendResponseHeaders(403, -1);
                return;
            }
            accepted.incrementAndGet();
            String path = e.getRequestURI().getPath();
            String verb = e.getRequestMethod();
            byte[] bytes = RoomTransport.read(e.getRequestBody(), 8192);
            if (!verb.equals("GET")) {
                check(Integer.parseInt(e.getRequestHeaders().getFirst("Content-Length")) == bytes.length,
                        "content length");
                check(e.getRequestHeaders().getFirst("Transfer-Encoding") == null, "no chunked body");
            }
            byte[] response = new byte[0];
            switch (path) {
                case "/api/phone":
                    response = "{\"command\":null}".getBytes(StandardCharsets.UTF_8);
                    break;
                case "/api/ack":
                    check(verb.equals("POST"), "ack verb");
                    check(new String(bytes, StandardCharsets.UTF_8).equals(ACK), "exact UTF-8 acknowledgement");
                    check("application/json".equals(e.getRequestHeaders().getFirst("Content-Type")), "json");
                    sends.incrementAndGet();
                    break;
                case "/api/capture/shot-1":
                    check(verb.equals("PUT"), "upload verb");
                    check("camera2".equals(e.getRequestHeaders().getFirst("X-Camera-Source")), "provenance");
                    check("image/jpeg".equals(e.getRequestHeaders().getFirst("Content-Type")), "jpeg");
                    check(Arrays.equals(bytes, PHOTO), "exact persisted bytes");
                    if (attempts.incrementAndGet() == 1) {
                        e.sendResponseHeaders(503, -1);
                        return;
                    }
                    captures.incrementAndGet();
                    break;
                case "/api/image/r":
                    e.getResponseHeaders().add("Location", "/api/redirected");
                    e.sendResponseHeaders(302, -1);
                    return;
                case "/api/redirected":
                    redirects.incrementAndGet();
                    break;
                case "/api/image/1":
                case "/api/camera.jpg":
                    check(verb.equals("GET"), "GET image");
                    response = PHOTO;
                    break;
                default: throw new AssertionError("wrong path " + path);
            }
            e.sendResponseHeaders(200, response.length);
            e.getResponseBody().write(response);
        } catch (Throwable t) {
            failure.compareAndSet(null, t);
            e.sendResponseHeaders(500, -1);
        } finally { e.close(); }
    }

    public static void main(String[] args) throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", TransportTest::handle);
        server.start();
        File dir = Files.createTempDirectory("phone-receipt").toFile();
        try {
            int port = server.getAddress().getPort();
            RoomTransport link = new RoomTransport(port, TOKEN);
            check(link.poll().equals("{\"command\":null}"), "poll response");
            check(Arrays.equals(link.frame(), PHOTO), "live camera frame");
            check(Arrays.equals(link.image("1"), PHOTO), "received photo");
            try {
                new RoomTransport(port, "invalid").poll();
                throw new AssertionError("Missing rejection");
            } catch (RoomTransport.Status e) { check(e.code == 403, "invalid token"); }
            try {
                link.image("r");
                throw new AssertionError("Redirect accepted");
            } catch (RoomTransport.Status e) {
                check(e.code == 302 && redirects.get() == 0, "do not forward credentials");
            }
            try {
                link.image("../phone");
                throw new AssertionError("Path traversal");
            } catch (IllegalArgumentException expected) { }
            try {
                RoomTransport.read(new ByteArrayInputStream(new byte[1025]), 1024);
                throw new AssertionError("Oversize frame");
            } catch (IOException expected) { }
            new Receipt("tx1", "", ACK.getBytes(StandardCharsets.UTF_8)).persist(dir);
            Receipt.load(dir, "tx1").deliver(link);
            check(sends.get() == 1, "composer response");
            check(Receipt.load(dir, "shot-1") == null, "no cross-command match");
            new Receipt("shot-1", "camera2", PHOTO).persist(dir);
            try {
                Receipt.load(dir, "shot-1").deliver(link);
                throw new AssertionError("Transient outage ignored");
            } catch (RoomTransport.Status e) { check(e.code == 503, "transient rejection"); }
            // New process, same disk. No camera object or freshly encoded photo is involved.
            Receipt saved = Receipt.load(dir, "shot-1");
            check(saved != null && saved.source.equals("camera2"), "source survived restart");
            saved.deliver(new RoomTransport(port, TOKEN));
            check(Receipt.load(dir, "tx1") == null, "stale record replaced");
            check(attempts.get() == 2 && captures.get() == 1, "exact replay");
            new Receipt("tx2", "", ACK.getBytes(StandardCharsets.UTF_8)).persist(dir);
            check(Receipt.loadPhoto(dir, "shot-1") != null, "latest photo retained");
            check(Receipt.loadPhoto(dir, "wrong") == null, "no stale preview");
            check(accepted.get() == 7, "unexpected requests " + accepted.get());
            System.out.println("PASS: handset transport, pairing, UTF-8, media, bounds, redirects, atomic receipt replay");
        } finally {
            server.stop(0);
            Files.deleteIfExists(new File(dir, "command").toPath());
            Files.deleteIfExists(new File(dir, "photo").toPath());
            Files.deleteIfExists(dir.toPath());
            if (failure.get() != null) throw new AssertionError(failure.get());
        }
    }
}
