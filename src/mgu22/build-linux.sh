#!/usr/bin/env bash
# Compila as peças do iDrive 8 no Linux: o equivalente de build.sh (zsh, macOS).
#   guest : aarch64 (glibc do firmware) com clang + ld.lld -> <saida>/libcod.so.0, libEGL.so.1, idemuwl, idemuinput, ...
#   host  : bin/mguhost (renderizador no EGL/GLES do sistema, ou no ANGLE com IDEMU_ANGLE)
# Uso:  build-linux.sh <sysroot> <saida>   guest + host   (chamado por tools/mgu/build_image.py)
#       build-linux.sh host                só bin/mguhost (linux/build-linux.sh)
# Variáveis: PYTHON (padrão python3), CLANG, LLD, CC.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
ROOT=$(cd ../.. && pwd)
CLANG=${CLANG:-clang}; LLD=${LLD:-ld.lld}
need() { command -v "$1" >/dev/null 2>&1 || { echo "ERRO: $1 não encontrado: rode  linux/build-linux.sh deps id8  (Arch/CachyOS: sudo pacman -S --needed clang lld)" >&2; exit 1; }; }

build_host() {
  local cc=${CC:-} simd=()
  [[ -n $cc ]] || { if command -v gcc >/dev/null 2>&1; then cc=gcc; else need "$CLANG"; cc=$CLANG; fi; }
  [[ $(uname -m) == x86_64 ]] && simd=(-mssse3)       # a cópia RGBA->RGB usa pshufb
  mkdir -p "$ROOT/bin"
  "$cc" -O2 -w ${simd[@]+"${simd[@]}"} mguhost.c -o "$ROOT/bin/mguhost.new" -pthread -ldl -lrt
  mv -f "$ROOT/bin/mguhost.new" "$ROOT/bin/mguhost"   # troca atômica: o antigo pode estar em execução
}
if [[ ${1:-} == host ]]; then build_host; exit 0; fi

[[ $# -ge 2 ]] || { echo "uso: build-linux.sh <sysroot> <saida>  |  build-linux.sh host" >&2; exit 2; }
need "$CLANG"; need "$LLD"
SYS=$(realpath "$1"); mkdir -p "$2"; OUT=$(realpath "$2")
L=(-L"$SYS/lib" -L"$SYS/usr/lib")
cc() { local src=$1 name=$2; shift 2; "$CLANG" -target aarch64-linux-gnu -ffreestanding -fPIC -O2 -fno-stack-protector -fno-builtin-malloc -Wno-everything "$@" -c "$src" -o "$OUT/$name.o"; }
so() { local name=$1 obj=$2; shift 2; "$LLD" -shared -z noexecstack --hash-style=gnu -soname "$name" -o "$OUT/$name" "$OUT/$obj.o" "$@"; }
ex() { local name=$1; shift; "$LLD" --dynamic-linker=/lib/ld-linux-aarch64.so.1 -z noexecstack --hash-style=gnu --unresolved-symbols=ignore-in-shared-libs -o "$OUT/$name" "$OUT/crt.o" "$OUT/$name.o" "$@"; }
C=-l:libc.so.6
"${PYTHON:-python3}" gen.py
cc crt.c crt
cc libcod.c libcod;       so libcod.so.0 libcod "${L[@]}" $C
cc ustk.c ustk;           ex ustk "${L[@]}" $C
cc guest_egl.c guest_egl; so libEGL.so.1 guest_egl "${L[@]}" $C -l:libwayland-client.so.0
echo 'int idemu_gles_stub;' > "$OUT/empty.c"
cc "$OUT/empty.c" empty;  so libGLESv2.so.2 empty -L"$OUT" -l:libEGL.so.1
cc idemuinput.c idemuinput; ex idemuinput "${L[@]}" $C
cc idemuusb.c idemuusb;     ex idemuusb "${L[@]}" $C -l:libdbus-1.so.3
cc idemusysd.c idemusysd;   ex idemusysd "${L[@]}" $C -l:libdbus-1.so.3
cc ../mgu/fakesvc.c idemuveh -DVSOMEIP35; ex idemuveh "${L[@]}" $C
cc idemuam.c idemuam;       ex idemuam "${L[@]}" $C
cc usbfake/libusb_fake.c libusb_fake;   so libusb-1.0.so.0 libusb_fake "${L[@]}" $C
cc usbfake/libudev_fake.c libudev_fake; so libudev.so.1 libudev_fake --version-script=usbfake/libudev.map "${L[@]}" $C
cc hmihook.c hmihook;       so libidemuhmi.so hmihook "${L[@]}" $C
cc idemuwl.c idemuwl;       ex idemuwl "${L[@]}" $C -l:libwayland-server.so.0 -l:libivi-application.so.1 -l:libivi-controller.so.1
build_host
echo "[ok] peças do iDrive 8 compiladas"
