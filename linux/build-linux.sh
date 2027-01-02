#!/usr/bin/env bash
# Compila o IDEmu para Linux NATIVO: bin/qemu-system-arm (QEMU 11.1.2 + omap5-uevm) e bin/glhost.
#
#   linux/build-linux.sh [deps|build|all]          iDrive 5/6
#   linux/build-linux.sh [deps|build|all] id8      só o iDrive 8: QEMU aarch64 da distribuição + clang/lld, e bin/mguhost (menos de 1 min)
#
#   deps   instala os pacotes do sistema (apt, dnf, pacman ou zypper; pede sudo)
#   build  compila o QEMU e o renderizador (10 a 40 min na primeira vez)
#   all    deps + build   (padrão)
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
STEP=${1:-all}
GEN=${2:-id6}
case $GEN in id6|id8) ;; *) echo "geração desconhecida: $GEN (id6|id8)" >&2; exit 2 ;; esac

deps8() {
  local SUDO=""
  [[ $(id -u) -eq 0 ]] || SUDO="sudo"
  if command -v apt-get >/dev/null; then $SUDO apt-get update; $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y python3 gcc libc6-dev clang lld qemu-system-arm libegl1 libgles2 libgl1-mesa-dri
  elif command -v dnf >/dev/null; then $SUDO dnf install -y python3 gcc clang lld qemu-system-aarch64-core libglvnd-egl libglvnd-gles mesa-dri-drivers
  elif command -v pacman >/dev/null; then $SUDO pacman -S --needed --noconfirm python gcc clang lld qemu-system-aarch64 libglvnd mesa
  elif command -v zypper >/dev/null; then $SUDO zypper --non-interactive install python3 gcc clang lld qemu-arm Mesa-libEGL1 Mesa-libGLESv2-devel Mesa-dri
  else echo "Gerenciador de pacotes não reconhecido: instale à mão python3, gcc, clang, lld, qemu-system-aarch64, EGL e GLES." >&2; exit 1; fi
  echo "[ok] dependências do iDrive 8 instaladas"
}
build8() {
  bash src/mgu22/build-linux.sh host
  echo "[ok] compilado: $ROOT/bin/mguhost (as peças do guest são compiladas ao montar o ambiente)"
}

deps() {
  local SUDO=""
  [[ $(id -u) -eq 0 ]] || SUDO="sudo"
  if command -v apt-get >/dev/null; then
    $SUDO apt-get update
    $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y \
      python3 curl patch xz-utils tar openssl openssh-server openssh-client \
      build-essential clang ninja-build pkg-config libglib2.0-dev libpixman-1-dev \
      freeglut3-dev libgl1-mesa-dev libgl1-mesa-dri libpng-dev xvfb
  elif command -v dnf >/dev/null; then
    $SUDO dnf install -y python3 curl patch xz tar openssl openssh-server openssh-clients \
      gcc gcc-c++ clang make ninja-build pkgconf-pkg-config glib2-devel pixman-devel \
      freeglut-devel mesa-libGL-devel mesa-dri-drivers libpng-devel xorg-x11-server-Xvfb
  elif command -v pacman >/dev/null; then
    $SUDO pacman -S --needed --noconfirm python curl patch xz tar openssl openssh \
      base-devel clang ninja pkgconf glib2 pixman freeglut libglvnd mesa libpng xorg-server-xvfb
  elif command -v zypper >/dev/null; then
    $SUDO zypper --non-interactive install python3 curl patch xz tar openssl openssh \
      gcc gcc-c++ clang make ninja pkg-config glib2-devel libpixman-1-0-devel \
      freeglut-devel Mesa-libGL-devel libpng16-devel xorg-x11-server-Xvfb
  else
    echo "Gerenciador de pacotes não reconhecido: instale à mão python3, gcc/clang, ninja, pkg-config, glib2, pixman, freeglut, GL, libpng e xvfb." >&2
    exit 1
  fi
  echo "[ok] dependências instaladas"
}

build() {
  export QEMU_JOBS=${QEMU_JOBS:-$(nproc)}
  echo "[..] compilando o QEMU 11.1.2 (baixa ~130 MB)"
  bash tools/qemu/build-arm-linux.sh
  echo "[..] compilando o renderizador glhost"
  bash src/glhost/build.sh
  [[ -x bin/qemu-system-arm && -x bin/glhost ]] || { echo "ERRO: bin/qemu-system-arm ou bin/glhost não foi gerado." >&2; exit 1; }
  echo "[ok] compilado: $ROOT/bin"
}

if [[ $GEN == id8 ]]; then
  case $STEP in
    deps) deps8 ;; build) build8 ;; all) deps8; build8 ;;
    *) echo "passo desconhecido: $STEP (deps|build|all)" >&2; exit 2 ;;
  esac
  exit 0
fi
case $STEP in
  deps)  deps ;;
  build) build ;;
  all)   deps; build ;;
  *)     echo "passo desconhecido: $STEP (deps|build|all)" >&2; exit 2 ;;
esac
