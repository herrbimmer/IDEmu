import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.zip.ZipFile;

import jdk.internal.org.objectweb.asm.ClassReader;
import jdk.internal.org.objectweb.asm.ClassVisitor;
import jdk.internal.org.objectweb.asm.ClassWriter;
import jdk.internal.org.objectweb.asm.MethodVisitor;
import jdk.internal.org.objectweb.asm.Opcodes;

public final class PatchCccImageConsumer {
    public static void main(String[] args) throws IOException {
        boolean splash = args.length == 3 && args[2].equals("splash");
        String consumer = splash ? "vdo/e60/app/login/std/SplashScreen" : "vdo/mex/out/pri/ImageCacheImpl$Consumer";
        byte[] original;
        try (ZipFile source = new ZipFile(args[0])) {
            try (var input = source.getInputStream(source.getEntry(consumer + ".class"))) {
                original = input.readAllBytes();
            }
        }
        ClassReader reader = new ClassReader(original);
        ClassWriter writer = new ClassWriter(reader, 0);
        int[] replacements = {0};
        reader.accept(new ClassVisitor(Opcodes.ASM8, writer) {
            @Override
            public MethodVisitor visitMethod(int flags, String name, String descriptor,
                                             String signature, String[] exceptions) {
                if (splash ? !(name.equals("setSplashOnOff") && descriptor.equals("(I)V"))
                           : !(name.equals("getSize") && descriptor.equals("()Ljava/awt/Dimension;"))) {
                    return super.visitMethod(flags, name, descriptor, signature, exceptions);
                }
                replacements[0]++;
                MethodVisitor method = super.visitMethod(flags & ~(Opcodes.ACC_SYNCHRONIZED | Opcodes.ACC_NATIVE),
                    name, descriptor, signature, exceptions);
                method.visitCode();
                if (splash) {
                    method.visitInsn(Opcodes.RETURN);
                    method.visitMaxs(0, 2);
                    method.visitEnd();
                    return null;
                }
                method.visitVarInsn(Opcodes.ALOAD, 0);
                method.visitFieldInsn(Opcodes.GETFIELD, consumer, "m_source",
                                      "Ljava/awt/image/ImageProducer;");
                method.visitMethodInsn(Opcodes.INVOKESTATIC, "vdo/mex/out/pri/CccImageDimensions",
                                       "read", "(Ljava/awt/image/ImageProducer;)Ljava/awt/Dimension;", false);
                method.visitInsn(Opcodes.ARETURN);
                method.visitMaxs(1, 1);
                method.visitEnd();
                return null;
            }
        }, 0);
        if (replacements[0] != 1) {
            throw new IllegalStateException("Expected exactly one OEM image dimension method");
        }
        Path output = Path.of(args[1], consumer + ".class");
        Files.createDirectories(output.getParent());
        Files.write(output, writer.toByteArray());
    }
}
