package org.biomerte.room;

import java.awt.image.BufferedImage;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import javax.imageio.ImageIO;

/** Exercises the real APK transport on the host JDK. No Android framework or camera is emulated here. */
public final class Probe {
    private static byte[] fixture() throws Exception {
        BufferedImage image = new BufferedImage(180, 320, BufferedImage.TYPE_INT_RGB);
        for (int y = 0; y < image.getHeight(); y++)
            for (int x = 0; x < image.getWidth(); x++) image.setRGB(x, y, (x << 16) | (y << 7) | 45);
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        ImageIO.write(image, "jpeg", bytes);
        return bytes.toByteArray();
    }
    public static void main(String[] args) throws Exception {
        BufferedReader reader = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        RoomTransport link = new RoomTransport(Integer.parseInt(args[0]), reader.readLine());
        File storage = new File(args[1]);
        switch (args[2]) {
            case "fixture":
                System.out.write(fixture());
                break;
            case "poll":
                System.out.println(link.poll());
                break;
            case "ack":
                new Receipt(args[3], "", reader.readLine().getBytes(StandardCharsets.UTF_8)).persist(storage);
                Receipt.load(storage, args[3]).deliver(link);
                break;
            case "capture":
                byte[] jpeg = link.frame();
                if (!Arrays.equals(jpeg, fixture())) throw new AssertionError("Renderer frame changed in transit");
                new Receipt(args[3], "renderer", jpeg).persist(storage);
                Receipt.load(storage, args[3]).deliver(link);
                break;
            case "replay":
                Receipt.load(storage, args[3]).deliver(link);
                break;
            case "attachment":
                if (!Arrays.equals(link.image(args[3]), fixture())) throw new AssertionError("Broken attachment");
                break;
            default: throw new IllegalArgumentException("Unknown probe");
        }
    }
}
