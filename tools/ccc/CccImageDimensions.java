package vdo.mex.out.pri;

import java.awt.Dimension;
import java.awt.image.ColorModel;
import java.awt.image.ImageConsumer;
import java.awt.image.ImageProducer;
import java.io.IOException;
import java.util.Hashtable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public final class CccImageDimensions implements ImageConsumer {
    private final CountDownLatch available = new CountDownLatch(1);
    private volatile Dimension size;

    public static Dimension read(ImageProducer producer) throws IOException {
        if (producer == null) {
            throw new IOException("No image producer");
        }

        CccImageDimensions probe = new CccImageDimensions();
        producer.startProduction(probe);
        try {
            if (!probe.available.await(1500, TimeUnit.MILLISECONDS) || probe.size == null) {
                throw new IOException("Image producer did not report dimensions");
            }
            return probe.size;
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new IOException("Interrupted while reading image dimensions", exception);
        } finally {
            producer.removeConsumer(probe);
        }
    }

    public void setDimensions(int width, int height) {
        if (width > 0 && height > 0) {
            size = new Dimension(width, height);
        }
        available.countDown();
    }

    public void imageComplete(int status) {
        available.countDown();
    }

    public void setProperties(Hashtable<?, ?> values) {}
    public void setColorModel(ColorModel model) {}
    public void setHints(int hints) {}
    public void setPixels(int x, int y, int w, int h, ColorModel model, byte[] data, int offset, int scanSize) {}
    public void setPixels(int x, int y, int w, int h, ColorModel model, int[] data, int offset, int scanSize) {}
}
