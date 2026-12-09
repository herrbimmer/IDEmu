#!/bin/sh
# IDEmu: compositor Wayland mínimo (idemu-wl) com o tamanho da tela do ambiente e a entrada da porta virtio-serial idemu.input
. /etc/idemu/env 2>/dev/null
port() {
  [ -e /dev/virtio-ports/$1 ] && { echo /dev/virtio-ports/$1; return; }
  for n in /sys/class/virtio-ports/*/name; do [ "$(cat $n 2>/dev/null)" = "$1" ] && { d=${n%/name}; echo /dev/${d##*/}; return; }; done
}
mkdir -p $XDG_RUNTIME_DIR
d=${IDEMU_DISPLAY##*_}
export IDEMU_WL_SIZE=${d:-1280x480}
i=$(port idemu.input); [ -n "$i" ] && export IDEMU_INPUT=$i
exec /usr/local/bin/idemu-wl >> /var/log/idemu-wl.log 2>&1
