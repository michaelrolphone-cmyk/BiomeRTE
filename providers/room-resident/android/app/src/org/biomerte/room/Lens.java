package org.biomerte.room;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.graphics.*;
import android.hardware.camera2.*;
import android.media.Image;
import android.media.ImageReader;
import android.os.*;
import android.util.Size;
import java.io.*;
import java.nio.ByteBuffer;
import java.util.Collections;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;

/** Capture one warm frame after displaying a short live viewfinder. Never switch sources silently. */
final class Lens {
    private final HandlerThread worker = new HandlerThread("Room lens");
    private final CountDownLatch done = new CountDownLatch(1);
    private volatile CameraDevice device;
    private CameraCaptureSession session;
    private ImageReader frames;
    private volatile Exception failure;
    private volatile byte[] result;
    private long first = -1, last;

    static Bitmap decode(byte[] bytes) throws IOException {
        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(bytes, 0, bytes.length, opts);
        if (opts.outWidth < 1 || opts.outHeight < 1 || opts.outWidth * (long) opts.outHeight > 8000000L
                || !"image/jpeg".equals(opts.outMimeType)) throw new IOException("Invalid camera frame");
        opts.inJustDecodeBounds = false;
        Bitmap b = BitmapFactory.decodeByteArray(bytes, 0, bytes.length, opts);
        if (b == null) throw new IOException("Cannot decode JPEG");
        return b;
    }

    private static byte[] live(RoomTransport link) throws Exception {
        long end = SystemClock.elapsedRealtime() + 3500;
        while (true) {
            try { return link.frame(); }
            catch (RoomTransport.Status e) {
                if (e.code != 503 || SystemClock.elapsedRealtime() >= end) throw e;
                Thread.sleep(250);
            }
        }
    }

    byte[] take(Context context, RoomTransport link, String source, Consumer<Bitmap> show) throws Exception {
        if ("renderer".equals(source)) {
            byte[] bytes;
            long start = SystemClock.elapsedRealtime();
            do {
                bytes = live(link);
                show.accept(decode(bytes));
                Thread.sleep(180);
            } while (SystemClock.elapsedRealtime() - start < 1200);
            return bytes;
        }
        if (context.checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED)
            throw new IOException("Camera permission missing");
        // A disconnected loopback device can continue to present its last image.
        // Check the live renderer independently. Use only HAL pixels for the actual photograph.
        decode(live(link));
        CameraManager cameras = context.getSystemService(CameraManager.class);
        String back = null;
        Size best = null;
        double rank = Double.POSITIVE_INFINITY;
        for (String id : cameras.getCameraIdList()) {
            CameraCharacteristics props = cameras.getCameraCharacteristics(id);
            if (!Integer.valueOf(CameraCharacteristics.LENS_FACING_BACK).equals(
                    props.get(CameraCharacteristics.LENS_FACING))) continue;
            Size[] sizes = props.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
                    .getOutputSizes(ImageFormat.YUV_420_888);
            if (sizes == null) continue;
            for (Size s : sizes) {
                if (s.getWidth() > 1920 || s.getHeight() > 1080) continue;
                double score = Math.abs(s.getWidth() / (double) s.getHeight() - 16.0 / 9.0) * 2000
                        + Math.abs(s.getWidth() - 1280);
                if (score < rank) { rank = score; best = s; back = id; }
            }
        }
        if (best == null) throw new IOException("No Camera2 rear YUV stream");
        worker.start();
        Handler h = new Handler(worker.getLooper());
        try {
            frames = ImageReader.newInstance(best.getWidth(), best.getHeight(), ImageFormat.YUV_420_888, 3);
            frames.setOnImageAvailableListener(reader -> {
                try (Image image = reader.acquireLatestImage()) {
                    long now = SystemClock.elapsedRealtime();
                    if (image == null || done.getCount() == 0 || now - last < 160) return;
                    if (first < 0) first = now;
                    last = now;
                    Bitmap preview = portrait(image);
                    show.accept(preview);
                    if (now - first >= 1150) {
                        ByteArrayOutputStream jpeg = new ByteArrayOutputStream();
                        if (!preview.compress(Bitmap.CompressFormat.JPEG, 91, jpeg))
                            throw new IOException("JPEG capture failed");
                        result = jpeg.toByteArray();
                        done.countDown();
                    }
                } catch (Exception e) { fail(e); }
            }, h);
            cameras.openCamera(back, new CameraDevice.StateCallback() {
                public void onDisconnected(CameraDevice d) { d.close(); fail(new IOException("Camera lost")); }
                public void onError(CameraDevice d, int code) { d.close(); fail(new IOException("Camera error " + code)); }
                public void onOpened(CameraDevice d) {
                    if (done.getCount() == 0) { d.close(); return; }
                    device = d;
                    try {
                        d.createCaptureSession(Collections.singletonList(frames.getSurface()),
                                new CameraCaptureSession.StateCallback() {
                            public void onConfigureFailed(CameraCaptureSession s) {
                                s.close(); fail(new IOException("Cannot configure viewfinder"));
                            }
                            public void onConfigured(CameraCaptureSession s) {
                                if (done.getCount() == 0) { s.close(); return; }
                                session = s;
                                try {
                                    CaptureRequest.Builder b = d.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
                                    b.addTarget(frames.getSurface());
                                    s.setRepeatingRequest(b.build(), null, h);
                                } catch (Exception e) { fail(e); }
                            }
                        }, h);
                    } catch (Exception e) { fail(e); }
                }
            }, h);
            if (!done.await(7, TimeUnit.SECONDS)) throw new IOException("Camera timed out");
            if (failure != null) throw failure;
            decode(link.frame());
            return result;
        } finally {
            done.countDown();
            h.post(() -> {
                if (session != null) session.close();
                if (device != null) device.close();
                if (frames != null) frames.close();
                worker.quitSafely();
            });
        }
    }

    private void fail(Exception e) {
        if (done.getCount() == 0) return;
        failure = e;
        done.countDown();
    }

    private static Bitmap portrait(Image image) throws IOException {
        int w = image.getWidth(), h = image.getHeight();
        byte[] nv21 = new byte[w * h * 3 / 2];
        Image.Plane[] planes = image.getPlanes();
        for (int k = 0; k < 3; k++) {
            Image.Plane p = planes[k];
            ByteBuffer buf = p.getBuffer();
            int cols = k == 0 ? w : w / 2, rows = k == 0 ? h : h / 2;
            int dest = k == 0 ? 0 : w * h + (k == 1 ? 1 : 0);
            int stride = p.getPixelStride();
            for (int y = 0; y < rows; y++) {
                int row = y * p.getRowStride();
                if (k == 0 && stride == 1) {
                    buf.position(row);
                    buf.get(nv21, dest, cols);
                    dest += cols;
                } else {
                    for (int x = 0; x < cols; x++, dest += (k == 0 ? 1 : 2))
                        nv21[dest] = buf.get(row + x * stride);
                }
            }
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        if (!new YuvImage(nv21, ImageFormat.NV21, w, h, null)
                .compressToJpeg(new Rect(0, 0, w, h), 95, out)) throw new IOException("YUV conversion failed");
        Bitmap raw = decode(out.toByteArray());
        Matrix turn = new Matrix();
        turn.postRotate(90); // Inverse of the bridge's FFmpeg transpose=cclock.
        return Bitmap.createBitmap(raw, 0, 0, w, h, turn, true);
    }
}
