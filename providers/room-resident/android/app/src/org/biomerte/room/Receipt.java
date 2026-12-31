package org.biomerte.room;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;

/**
 * The server issues a single command at a time. Keep its exact result under the
 * private files directory until a different command supersedes it. A lost HTTP
 * response or a restarted app must not trigger a second shutter or key sequence.
 */
final class Receipt {
    final String id;
    final String source;
    final byte[] payload;

    Receipt(String id, String source, byte[] payload) {
        this.id = RoomTransport.id(id);
        this.source = source;
        this.payload = payload;
    }

    void deliver(RoomTransport link) throws IOException {
        if (source.isEmpty()) link.ack(new String(payload, StandardCharsets.UTF_8));
        else link.capture(id, payload, source);
    }

    void persist(File dir) throws IOException {
        if (!source.isEmpty()) persist(dir, "photo");
        persist(dir, "command");
    }
    private void persist(File dir, String name) throws IOException {
        File tmp = new File(dir, name + ".part");
        try (FileOutputStream file = new FileOutputStream(tmp);
             DataOutputStream d = new DataOutputStream(file)) {
            d.writeUTF(id);
            d.writeUTF(source);
            d.writeInt(payload.length);
            d.write(payload);
            d.flush();
            file.getFD().sync();
        }
        Files.move(tmp.toPath(), new File(dir, name).toPath(),
                StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
    }

    static Receipt load(File dir, String id) throws IOException {
        return load(dir, id, "command");
    }
    static Receipt loadPhoto(File dir, String id) throws IOException {
        return load(dir, id, "photo");
    }
    private static Receipt load(File dir, String id, String name) throws IOException {
        File saved = new File(dir, name);
        if (!saved.exists()) return null;
        try (DataInputStream d = new DataInputStream(new FileInputStream(saved))) {
            if (!id.equals(d.readUTF())) return null;
            String source = d.readUTF();
            int length = d.readInt();
            if (length <= 0 || length > RoomTransport.IMAGE_LIMIT) throw new IOException("Corrupt receipt");
            byte[] payload = new byte[length];
            d.readFully(payload);
            return new Receipt(id, source, payload);
        }
    }
}
