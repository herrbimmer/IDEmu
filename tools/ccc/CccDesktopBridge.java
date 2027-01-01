import java.awt.EventQueue;
import java.awt.Graphics2D;
import java.awt.Window;
import java.awt.image.BufferedImage;
import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.PrintWriter;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.nio.ByteOrder;
import java.nio.MappedByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.Arrays;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicBoolean;

import org.osgi.framework.BundleContext;
import org.osgi.framework.ServiceReference;
import vdo.rio.impl.fwk.Main;

public final class CccDesktopBridge {
    private static final String WINDOW = "vdo.mex.impl.gfx.MGraphicPresMgr";
    private static final String ERGO = "vdo.e60.in.egc.ErgoCommander";
    private static final String INPUT = "vdo.mex.in.InputDeviceInterface";
    private static final String POWER = "vdo.bsl.pwr.sys.PowerAdministration";
    private static final String LAUNCHER = "MexicoLauncher";
    private static final int WIDTH = 640;
    private static final int HEIGHT = 240;
    private static final int FRAME_SIZE = 32 + WIDTH * HEIGHT * 3;

    private final BundleContext context;
    private final ClassLoader oem;
    private final Object ergo;
    private final Method sendEvent;
    private final Method mapErgoEvent;
    private final Class<?> actionEvent;
    private final Object fwk;
    private final Method getHandler;
    private final Class<?> displayable;

    private CccDesktopBridge(BundleContext context, Object ergo) throws Exception {
        this.context = context;
        this.ergo = ergo;
        oem = ergo.getClass().getClassLoader();
        actionEvent = type("vdo.mex.ker.evt.ActionEvent");
        sendEvent = ergo.getClass().getMethod("sendLogicalEvent", actionEvent);
        mapErgoEvent = ergo.getClass().getDeclaredMethod("rawToLogicalEvent", String.class);
        mapErgoEvent.setAccessible(true);
        Class<?> fwkType = type("vdo.mex.fwk.std.MexFwkImpl");
        Method getFramework = fwkType.getMethod("getMexFwk");
        Object presentation = null;
        long deadline = System.nanoTime() + 20_000_000_000L;
        while (presentation == null && System.nanoTime() < deadline) {
            presentation = getFramework.invoke(null);
            if (presentation == null) {
                Thread.sleep(100);
            }
        }
        if (presentation == null) {
            throw new IllegalStateException("OEM presentation framework has not registered");
        }
        fwk = presentation;
        getHandler = fwkType.getMethod("getPSHandler", String.class);
        displayable = type("vdo.mex.fwk.Displayable");
    }

    private Class<?> type(String name) throws ClassNotFoundException {
        return Class.forName(name, false, oem);
    }

    private static Object declared(Object owner, String name) throws Exception {
        Method method = owner.getClass().getDeclaredMethod(name);
        method.setAccessible(true);
        return method.invoke(owner);
    }

    private static BundleContext startFramework() throws Exception {
        Main.main(new String[]{"-launch"});
        Field field = Main.class.getDeclaredField("framework");
        field.setAccessible(true);
        return (BundleContext) declared(declared(field.get(null), "getSystemBundle"), "getBundleContext");
    }

    private static Object waitForService(BundleContext context, String service, String implementation) throws Exception {
        long end = System.nanoTime() + 25_000_000_000L;
        while (System.nanoTime() < end) {
            ServiceReference[] refs = context.getServiceReferences(service, null);
            if (refs != null) {
                for (ServiceReference ref : refs) {
                    Object instance = context.getService(ref);
                    if (instance != null && (implementation == null
                            || instance.getClass().getName().equals(implementation))) {
                        return instance;
                    }
                    context.ungetService(ref);
                }
            }
            Thread.sleep(100);
        }
        throw new IllegalStateException("OEM service missing: " + service + " " + implementation);
    }

    private void startup(String language) throws Exception {
        // Do not change the power state while Mexico is still reading its UI registry.
        waitForService(context, "vdo.e60.app.emp.E60MainHandlerInterface", null);
        Object power = waitForService(context, POWER, null);
        Class<?> state = type("vdo.bsl.pwr.sys.PowerState");
        type(POWER).getMethod("setPowerState", state, boolean.class)
            .invoke(power, state.getField("FullPower").get(null), false);
        Object main = waitForService(context, "vdo.e60.app.emp.E60MainHandlerInterface", null);
        Class<?> application = type("vdo.app.fwk.ApplicationInterface");
        if (!application.getMethod("getStatus").invoke(main).equals(application.getField("OPEN").get(null))) {
            type("vdo.app.fwk.Launchable").getMethod("open").invoke(main);
        }
        Class<?> userType = type("vdo.app.fwk.UserContext");
        Object user = userType.getMethod("getCurrentUserContext").invoke(null);
        Locale target = Locale.forLanguageTag(language.replace('_', '-'));
        userType.getMethod("setLocale", Locale.class).invoke(user, target);
        System.out.println("CCC OEM locale " + userType.getMethod("getLocale").invoke(user));
        long end = System.nanoTime() + 5_000_000_000L;
        Object launcher = null;
        while (System.nanoTime() < end) {
            launcher = getHandler.invoke(fwk, LAUNCHER);
            if (launcher != null && (shown(LAUNCHER) || shown("Disclaimer") || shown("CheckControlsDP"))) {
                prepareSettings();
                return;
            }
            Thread.sleep(100);
        }
        if (launcher == null) {
            throw new IllegalStateException("OEM launcher presentation is unavailable");
        }
        prepareSettings();
        displayable.getMethod("show", String.class).invoke(launcher, "");
        displayable.getMethod("focus", String.class).invoke(launcher, "");
    }

    // The OEM aggregator can navigate asynchronously after MexicoLauncher first appears.
    private void home(String reason) throws Exception {
        Object launcher = getHandler.invoke(fwk, LAUNCHER);
        if (launcher == null) throw new IllegalStateException("Missing MexicoLauncher");
        if (shown("CheckControlsDP")) {
            Object popup = getHandler.invoke(fwk, "CheckControlsDP");
            displayable.getMethod("hide", String.class).invoke(popup, "");
        }
        displayable.getMethod("show", String.class).invoke(launcher, "");
        displayable.getMethod("focus", String.class).invoke(launcher, "");
        System.out.println("CCC restored MexicoLauncher: " + reason);
    }

    private void settleHome() throws Exception {
        long end = System.nanoTime() + 3_800_000_000L;
        int recovery = 0;
        while (System.nanoTime() < end) {
            Thread.sleep(100);
            if (shown("CheckControlsDP") && !shown(LAUNCHER) && recovery++ < 3) {
                home("late CheckControlsDP");
                Thread.sleep(180);
            }
        }
        if (!shown(LAUNCHER) && !shown("Disclaimer")) {
            home("initial screen"); Thread.sleep(200);
        }
        System.out.println("CCC home ready=" + shown(LAUNCHER) + " check=" + shown("CheckControlsDP"));
    }

    private void prepareSettings() throws Exception {
        Method getManager = fwk.getClass().getMethod("getPSManager", String.class);
        Object settings = getManager.invoke(fwk, "FifthMenuPSM");
        Object entry = getManager.invoke(fwk, "FifthMenuEntryPSM");
        if (settings != null && entry == null) {
            Method create = fwk.getClass().getMethod("createPSManager", String.class,
                                                       type("vdo.mex.fwk.PSManager"));
            create.invoke(fwk, "FifthMenuEntryPSM", settings);
            System.out.println("CCC registered OEM settings entry");
        }
    }

    private boolean shown(String name) throws Exception {
        Object handler = getHandler.invoke(fwk, name);
        return handler != null && Boolean.TRUE.equals(displayable.getMethod("isShown").invoke(handler));
    }

    private void event(String name) throws Exception {
        String logical = name.equals("Plus") || name.equals("Minus")
            ? (String) mapErgoEvent.invoke(ergo, "EGC" + name)
            : name;
        if (logical == null) {
            throw new IllegalStateException("The OEM controller has no mapping for " + name);
        }
        Object event = actionEvent.getConstructor(Object.class, String.class).newInstance(ergo, logical);
        sendEvent.invoke(ergo, event);
        System.out.println("CCC input " + name + " mapped to " + logical);
    }

    private boolean handledEscape;
    private void key(int code, boolean held) throws Exception {
        if (code == 1 || code == 2) {
            if (held) {
                handledEscape = code == 1 || shown("CheckControlsDP");
                if (handledEscape) { home("controller"); return; }
            } else if (handledEscape) { handledEscape = false; return; }
        }
        String name = switch (code) {
            case 1, 2 -> held ? "EscapePressed" : "EscapeReleased";
            case 8 -> held ? "Press" : "Release";
            case 9 -> held ? "NorthSlope" : "NorthReleased";
            case 10 -> held ? "SouthSlope" : "SouthReleased";
            case 11 -> held ? "WestSlope" : "WestReleased";
            case 12 -> held ? "EastSlope" : "EastReleased";
            default -> null;
        };
        if (name != null) {
            event(name);
        }
    }

    private void run(Path work) throws Exception {
        Path frames = work.resolve("frame.rgb");
        try (ServerSocket input = new ServerSocket(0, 8, InetAddress.getByName("127.0.0.1"));
             FileChannel file = FileChannel.open(frames, StandardOpenOption.CREATE,
                 StandardOpenOption.READ, StandardOpenOption.WRITE, StandardOpenOption.TRUNCATE_EXISTING)) {
            input.setSoTimeout(55);
            MappedByteBuffer frame = file.map(FileChannel.MapMode.READ_WRITE, 0, FRAME_SIZE);
            frame.order(ByteOrder.LITTLE_ENDIAN);
            BufferedImage image = new BufferedImage(WIDTH, HEIGHT, BufferedImage.TYPE_INT_RGB);
            int[] pixels = new int[WIDTH * HEIGHT];
            int[] previous = new int[pixels.length];
            byte[] rgb = new byte[WIDTH * HEIGHT * 3];
            int[] seq = {0};
            AtomicBoolean scheduled = new AtomicBoolean();

            Files.writeString(work.resolve("ccc-input.port"), Integer.toString(input.getLocalPort()));
            System.out.println("CCC OEM display ready");

            while (true) {
                try (Socket client = input.accept()) {
                    client.setSoTimeout(250);
                    BufferedReader reader = new BufferedReader(new InputStreamReader(client.getInputStream()));
                    PrintWriter reply = new PrintWriter(client.getOutputStream(), true);
                    String command = reader.readLine();
                    if (command != null) {
                        String[] args = command.split(" ");
                        if (args.length == 3 && args[0].equals("key")) {
                            key(Integer.parseInt(args[1]), args[2].equals("1"));
                        } else if (args.length == 2 && args[0].equals("rotor")) {
                            int delta = Math.max(-24, Math.min(24, Integer.parseInt(args[1])));
                            for (int i = 0; i < Math.abs(delta); i++) {
                                event(delta > 0 ? "Plus" : "Minus");
                            }
                        } else if (command.equals("stop")) {
                            reply.println("ok");
                            break;
                        } else {
                            reply.println("unsupported");
                            continue;
                        }
                        reply.println("ok");
                    }
                } catch (SocketTimeoutException | NumberFormatException ignored) {}

                if (scheduled.compareAndSet(false, true)) {
                    EventQueue.invokeLater(() -> {
                        try {
                            publish(image, pixels, previous, rgb, seq, frame);
                        } catch (RuntimeException failure) {
                            failure.printStackTrace();
                        } finally {
                            scheduled.set(false);
                        }
                    });
                }
            }
        }
    }

    private static void publish(BufferedImage image, int[] pixels, int[] previous,
                                byte[] rgb, int[] seq, MappedByteBuffer frame) {
        Window display = null;
        for (Window window : Window.getWindows()) {
            if (window.isVisible() && window.getClass().getName().equals(WINDOW)) {
                display = window;
                break;
            }
        }
        if (display == null) {
            return;
        }
        Graphics2D canvas = image.createGraphics();
        display.printAll(canvas);
        canvas.dispose();
        image.getRGB(0, 0, WIDTH, HEIGHT, pixels, 0, WIDTH);
        if (seq[0] != 0 && Arrays.equals(previous, pixels)) {
            return;
        }
        System.arraycopy(pixels, 0, previous, 0, pixels.length);
        for (int i = 0, out = 0; i < pixels.length; i++) {
            int color = pixels[i];
            rgb[out++] = (byte) (color >> 16);
            rgb[out++] = (byte) (color >> 8);
            rgb[out++] = (byte) color;
        }
        frame.putInt(16, ++seq[0]);
        frame.position(32);
        frame.put(rgb);
        frame.putInt(0, 0x52464449);
        frame.putInt(8, WIDTH);
        frame.putInt(12, HEIGHT);
        frame.putInt(4, seq[0]);
    }

    public static void main(String[] arguments) {
        try {
            BundleContext context = startFramework();
            Object ergo = waitForService(context, INPUT, ERGO);
            CccDesktopBridge bridge = new CccDesktopBridge(context, ergo);
            bridge.startup(arguments[1]);
            bridge.settleHome();
            bridge.run(Path.of(arguments[0]));
            System.exit(0);
        } catch (Throwable failure) {
            failure.printStackTrace();
            System.exit(1);
        }
    }
}
