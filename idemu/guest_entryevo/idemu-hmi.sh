#!/bin/sh
# HmiMain3D da Entry Evo no IDEmu (ExecStart do HmiMain3D.service): a persistência (codificação desta partida) pelo libpclhook.so e, com
# a porta virtio-serial idemu.gl do QEMU, o GL/EGL do IDEmu (/opt/idemu/gl, para o glhost). A saída vai para /var/log/idemu-hmi.log,
# o log DLT para /var/log/idemu-dlt.txt (idemu-dlt.service) e os marcos IDEMU-HMI para o console.
. /etc/idemu/env 2>/dev/null
port() {        # /dev da porta virtio-serial de nome $1 (sem depender da regra do udev para /dev/virtio-ports)
  [ -e /dev/virtio-ports/$1 ] && { echo /dev/virtio-ports/$1; return; }
  for n in /sys/class/virtio-ports/*/name; do [ "$(cat $n 2>/dev/null)" = "$1" ] && { d=${n%/name}; echo /dev/${d##*/}; return; }; done
}
PRE=/opt/idemu/libpclhook.so
GL=$(port idemu.gl)
if [ -n "$GL" ] && [ -f /opt/idemu/gl/libGLESv2.so.2 ]; then
  export IDEMU_GL_DEV=$GL
  PRE="$PRE /opt/idemu/gl/libGLESv2.so.2 /opt/idemu/gl/libEGL.so.1 /opt/idemu/gl/libpvr_wlegl.so"
fi
echo "IDEMU-HMI start $(date +%T) pid $$ gl=${GL:-nenhum}" > /dev/console
# o barramento D-Bus de sessão (dbus_session.socket); o firmware só o põe no ambiente dos shells (/etc/profile.d/dbus-session.sh)
export DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/session_bus_socket
export LD_PRELOAD="$PRE"
exec /opt/hmi/bin/HmiMain3D "$@" $IDEMU_HMI_ARGS >> /var/log/idemu-hmi.log 2>&1
