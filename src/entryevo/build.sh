#!/bin/bash
# Peças do IDEmu para o guest da Entry Evo (ARMv7 hard-float, glibc 2.15 do Ubuntu): clang + ld.lld (o do Rust serve), sem headers do sistema.
# Saída em idemu/guest_entryevo/ (vai ao repositório: é código nosso, ligado só pelo soname às bibliotecas da head unit).
#   ENTRY_ROOT=<raiz extraída da Entry Evo> src/entryevo/build.sh
# Com ENTRY_ROOT as bibliotecas são ligadas contra a libc/libdl da própria head unit com -z defs (um nome que ela não exporta falha aqui);
# sem ele, contra bibliotecas vazias com o mesmo soname.
set -e
cd "$(dirname "$0")"
OUT=../../idemu/guest_entryevo
B=out; mkdir -p "$B/stubs" "$OUT/gl"          # os objetos de out/ são regravados a cada compilação
LLD=${LLD:-$(command -v ld.lld || ls $HOME/.rustup/toolchains/*/lib/rustlib/*/bin/gcc-ld/ld.lld 2>/dev/null | head -1)}
[ -x "$LLD" ] || { echo "ld.lld não encontrado (defina LLD=)"; exit 1; }
# -mcpu=cortex-a15 (o núcleo do Jacinto 6): divisão inteira em hardware, sem __aeabi_uidiv
CF=(-target armv7-unknown-linux-gnueabihf -mcpu=cortex-a15 -mfpu=vfpv3-d16 -mfloat-abi=hard -ffreestanding -fPIC -Os -fno-stack-protector
    -mno-unaligned-access -nostdlib -Wno-incompatible-library-redeclaration -Wno-builtin-requires-header)
ROOT=${ENTRY_ROOT:-}
if [ -n "$ROOT" ] && [ -f "$ROOT/lib/libc-2.15.so" ]; then
  LIBS=(-z defs -L"$ROOT/lib" -l:libc.so.6 -l:libdl.so.2 -l:librt.so.1)
else
  echo > "$B/stubs/empty.c"; clang "${CF[@]}" -c "$B/stubs/empty.c" -o "$B/stubs/empty.o"
  for so in libc.so.6 libdl.so.2 librt.so.1; do "$LLD" -shared -soname $so -o "$B/stubs/$so" "$B/stubs/empty.o"; done
  LIBS=(--allow-shlib-undefined -L"$B/stubs" -l:libc.so.6 -l:libdl.so.2 -l:librt.so.1)
fi
# imcrelay: estático, chamadas de sistema diretas (roda no lugar do ipcvmost)
clang "${CF[@]}" -fno-PIC -c imcrelay.c -o $B/imcrelay.o
"$LLD" -static -e _start -o $OUT/imcrelay $B/imcrelay.o
# libpclhook.so: LD_PRELOAD do HmiMain3D (persistência: codificação de cada partida)
clang "${CF[@]}" -c pclhook.c -o $B/pclhook.o
"$LLD" -shared --hash-style=both -soname libpclhook.so -o $OUT/libpclhook.so $B/pclhook.o "${LIBS[@]}"
# idemu-wl: compositor Wayland mínimo (executável dinâmico da libc da head unit)
clang "${CF[@]}" -c wlstub.c -o $B/wlstub.o
"$LLD" -pie -e _start --dynamic-linker /lib/ld-linux-armhf.so.3 --hash-style=both -o $OUT/idemu-wl $B/wlstub.o "${LIBS[@]}"
# GL: o codificador da NBT Evo (src/shim/gles.c + gen_stub.c, ops de glops.h) com a ponte virtio-serial e o EGL/wl_egl_window daqui,
# tudo em libGLESv2.so.2; libEGL.so.1 e libpvr_wlegl.so só a exigem (o HMI os recebe por LD_PRELOAD, idemu-hmi.sh)
(cd ../shim && python3 gen.py >/dev/null)
GCF=("${CF[@]}" -Wno-int-conversion -Wno-pointer-sign -Wno-incompatible-pointer-types -Wno-int-to-pointer-cast -Wno-pointer-to-int-cast)
clang "${GCF[@]}" -c ../shim/gles.c -o $B/gles.o
clang "${GCF[@]}" -c bridge.c -o $B/bridge.o
clang "${GCF[@]}" -c egl.c -o $B/egl.o
"$LLD" -shared --hash-style=both -soname libGLESv2.so.2 -o $OUT/gl/libGLESv2.so.2 $B/gles.o $B/bridge.o $B/egl.o "${LIBS[@]}"
echo 'int idemu_gl_alias;' > $B/alias.c; clang "${CF[@]}" -c $B/alias.c -o $B/alias.o
for so in libEGL.so.1 libpvr_wlegl.so; do "$LLD" -shared --hash-style=both -soname $so -o $OUT/gl/$so $B/alias.o -L$OUT/gl -l:libGLESv2.so.2; done
ls -l $OUT/imcrelay $OUT/libpclhook.so $OUT/idemu-wl $OUT/gl/*
