#!/bin/sh
# init do guest do iDrive 8: lista mínima de serviços e o Hmi8 do firmware.
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
mount -t proc proc /proc; mount -t sysfs sys /sys; mount -t devtmpfs dev /dev; mount -t tmpfs tmp /tmp
echo "IDEMU-MEM $(grep MemTotal /proc/meminfo)"   # o IDEmu confere se o initramfs continua reservado (retain_initrd, só no Linux)
mkdir -p /run/wayland /var/run/wayland /var/run/someip /var/data /var/opt/public/hmi /var/begu/IBA /etc/idemu
ip link set lo up 2>/dev/null
echo 0 > /proc/sys/vm/compact_unevictable_allowed  # o host lê as páginas dos canais pelo endereço físico
H=/opt/ivi/rootfs/usr
cp /idemu/coding.tab /etc/idemu/coding.tab
echo "== coding applied $(wc -l < /etc/idemu/coding.tab)"
export VSOMEIP_CONFIGURATION=/etc/vsomeip VSOMEIP_APPLICATION_NAME=vsomeipd
(/usr/bin/vsomeipd > /tmp/vsomeipd.log 2>&1 &) ; sleep 2
unset VSOMEIP_APPLICATION_NAME
export XDG_RUNTIME_DIR=/var/run/wayland LC_ALL=C DISABLE_UPDATER_THREAD=1
t=$(sed -n 's/.*idemu.time=\([0-9]*\).*/\1/p' /proc/cmdline); [ -n "$t" ] && date -s "@$t" >/dev/null 2>&1
# no carro o IVI roda em contêiner: junta a /etc dele e sobe os daemons do firmware
for f in /opt/ivi/rootfs/etc/*; do [ -e /etc/$(basename $f) ] || ln -s $f /etc/; done
mkdir -p /run/etc /var/run/dbus /run/dbus /var/data/pim; printf 'ECU=MGU_02_L\nHWVAR=highf\n' > /run/etc/variant.env
(LD_LIBRARY_PATH=/usr/lib dbus-daemon --system --fork > /tmp/dbus.log 2>&1; LD_LIBRARY_PATH=/usr/lib dbus-daemon --session --address=unix:path=/run/dbus/session --fork >> /tmp/dbus.log 2>&1)
daemon() { n=$1; shift; (cd /; VSOMEIP_APPLICATION_NAME=$n ECU=MGU_02_L HWVAR=highf DBUS_SESSION_BUS_ADDRESS=unix:path=/run/dbus/session LD_LIBRARY_PATH=${XLD:+$XLD:}$H/lib/wicome:$H/lib/cinemo:$H/lib:/opt/ext/rootfs/usr/lib:/usr/lib CINEMO_PLUGIN_INIT=$H/lib/cinemo COMMONAPI_CONFIG=/etc/conn_commonapi.ini COMMONAPI_DBUS_CONFIG=/etc/conn_commonapi-dbus.ini exec "$@" > /tmp/d_$n.log 2>&1) & }
insmod /lib/modules/5.15.123/kernel/drivers/input/evdev.ko; insmod /lib/modules/5.15.123/kernel/drivers/input/misc/uinput.ko
# auxiliares do IDEmu: se um terminar, o console diz qual e por quê (sem o idemuwl o HMI não desenha nunca; sem o idemuinput não há toque)
helper() { n=$1; shift; ("$@" > /tmp/$n.log 2>&1; r=$?; : > /tmp/$n.dead; echo "IDEMU-HELPER-EXIT $n status=$r $(tail -n 2 /tmp/$n.log | tr '\n' ' ')") & }
# espera até 30 s por um auxiliar ficar pronto: um `sleep 1` fixo não basta num host lento (TCG no Windows, issue #30)
waithelper() { n=$1; shift; i=0; while ! "$@"; do if [ -e /tmp/$n.dead ] || [ $i -ge 30 ]; then echo "IDEMU-HELPER-MISSING $n ${i}s"; return 1; fi; sleep 1; i=$((i+1)); done; }
findtouch() { for e in /sys/class/input/event*; do if [ "$(cat $e/device/name 2>/dev/null)" = cid-touchscreen ]; then export HMI_TOUCH_INPUT_DEVICE=/dev/input/$(basename $e); return 0; fi; done; return 1; }
haswayland() { [ -S $XDG_RUNTIME_DIR/wayland-0 ]; }
LD_LIBRARY_PATH=/usr/lib; export LD_LIBRARY_PATH
helper idemuinput /idemu/idemuinput
waithelper idemuinput findtouch
echo "toque em $HMI_TOUCH_INPUT_DEVICE"
HMILOG=""; grep -q idemu.debug /proc/cmdline && HMILOG="-Ld -Ldl=info -Lo console"
export LD_LIBRARY_PATH=/idemu:/usr/lib
helper idemuwl /idemu/idemuwl
waithelper idemuwl haswayland
export LD_LIBRARY_PATH=/idemu:$H/lib/hmi:$H/lib:/opt/ext/rootfs/usr/lib:/usr/lib
# pen drive virtual: o usbDaemon e o NodeStateManager do firmware, com um udisks falso (idemuusb) e os arquivos vindos do host
USB=0; grep -q idemu.usb /proc/cmdline && USB=1  # pilha de USB experimental (IDEMU_MGU_USB=1), ver docs/PENDRIVE.md
mkdir -p /run/idemu-usb /var/data/node0/node-state /run/lifecycle /var/run/nsm /run/dlt-files /var/data/node0/dlt-daemon /media
if grep -q idemu.dlt /proc/cmdline; then  # registro DLT dos daemons do firmware, só para depuração
  grep -v '^#' /etc/dlt_MGU22.conf | grep -v '^ *$' | sed 's/^LoggingMode.*/LoggingMode = 0/;s/^TransportProtocol.*//;s/^DaemonFifoGroup.*//;s/^UdpDest.*//' > /tmp/dlt.conf
  (LD_LIBRARY_PATH=/usr/lib dlt-daemon -c /tmp/dlt.conf > /tmp/dltd.log 2>&1 &); sleep 1
  (LD_LIBRARY_PATH=/usr/lib dlt-receive -a 127.0.0.1 > /tmp/dlt.txt 2>&1 &)
fi
rdaemon() { n=$1; shift; (cd /; DBUS_SESSION_BUS_ADDRESS=unix:path=/run/dbus/session VSOMEIP_APPLICATION_NAME=$n ECU=MGU_02_L HWVAR=highf APP_BOOT_MAX_COUNTER=10000 RSU_BOOT_MAX_COUNTER=5 LD_LIBRARY_PATH=/usr/lib COMMONAPI_CONFIG=/etc/conn_commonapi.ini COMMONAPI_DBUS_CONFIG=/etc/conn_commonapi-dbus.ini exec "$@" > /tmp/d_$n.log 2>&1) & }
if [ $USB = 1 ]; then
  rdaemon idemuusb /idemu/idemuusb
  # IOC emulado no host (2a serial, ttyAMA1): inc-srv fala com ele e o ioc-abstraction publica o estado de energia que o NSM espera
  if [ -c /dev/ttyAMA1 ] && grep -q idemu.ioc /proc/cmdline; then
    mkdir -p /var/run/inc-server
    rdaemon inc-srv /usr/bin/inc-srv --baudrate=115200 --serial=/dev/ttyAMA1; sleep 2
    rdaemon ioc-abstraction /usr/bin/ioc-abstraction
  fi
  # estado de energia do carro (VehicleCondition): no carro vem de outra ECU; sem ele o NSM desliga o nó. A tabela é local (mgu22/vehicle.tab)
  [ -f /idemu/vehicle.tab ] && { rdaemon idemuveh /idemu/idemuveh /idemu/vehicle.tab; sleep 1; }
  # gerenciador de áudio (AudioManager GENIVI): a imagem só traz os clientes; antes deles, para o mediaapp achar o serviço no 1º pedido
  # sem placa de som (nem PulseAudio) no guest e com o HMI dono da única tela Wayland, o motor de mídia usa os dispositivos nulos dele: toca em tempo real, sem som nem vídeo
  if [ -f /idemu/audio.tab ]; then
    sed -i 's/NmeDeviceIKAudio/NmeDeviceNullAudio/;s/NmeDeviceALSA/NmeDeviceNullAudio/' /opt/ivi/rootfs/etc/mediaconfig/mediaengine_config_hu.xml
    sed -i 's/"?ivi-app-id="/"?device=NmeDeviceNullVideo\&amp;ivi-app-id="/' /opt/ivi/rootfs/etc/mediaconfig/mediaapp_config_hu.xml
    rdaemon idemuam /idemu/idemuam /idemu/audio.tab; sleep 1
  fi
  rdaemon nsm /usr/bin/NodeStateManagerFRONT
  rdaemon usbDaemon /usr/bin/usbDaemon
fi
daemon persod $H/bin/persod --ecu=MGU_02_L
daemon dataprivacyd $H/bin/dataprivacyd
if [ $USB = 1 ]; then XLD=/idemu/usbfake daemon devicemanager $H/bin/devicemanager; else daemon devicemanager $H/bin/devicemanager; fi
daemon pim $H/bin/pim
daemon telephonymanager $H/bin/telephonymanager
daemon mediaapp $H/bin/mediaapp -v /etc/mediaconfig/mediaapp_variant_select.xml -i MAPP
daemon NavController $H/bin/NavController
if [ $USB = 1 ]; then
  # Media on/off do firmware (necessario para o HMI liberar a midia): os pares reais que o mediaonoff espera + systemd falso (idemusysd).
  # HDD_PA vem de Keystore + IOSecureKvs (leitor e escritor) + Grim todos disponiveis; "lifecycle clients" vem dos 36 pares MediaOperatingState
  # (mediaapp/mediaengine/mediaindexer/hdcpmanager). Ver docs/IDRIVE8-MEDIAONOFF.md.
  mkdir -p /run/qseecomd /var/opt/ent/share/database /var/opt/ent/share/covers/hu /var/cache/mediaramdisk/external /var/cache/mediaramdisk/persistent /var/cache/mediaramdisk/covers /var/cache/mediaramdisk/online
  (LD_LIBRARY_PATH=/usr/lib /idemu/idemusysd > /tmp/d_idemusysd.log 2>&1 &)
  rdaemon partman /usr/bin/partman; rdaemon keystored /usr/bin/keystored; rdaemon skvsd /usr/bin/skvsd; rdaemon grim-daemon /usr/bin/grim-daemon
  daemon mediaengine $H/bin/mediaengine -c /etc/mediaconfig/mediaengine_config_hu.xml -i MENG
  daemon mediaindexer $H/bin/mediaindexer -c /etc/mediaconfig/mediaindexer_config_hu.xml -i MIDX
  daemon hdcpmanager $H/bin/hdcpmanager -c /etc/mediaconfig/hdcpmanager_config_hu.xml -i HDCP
  sleep 5
  daemon mediaonoff $H/bin/mediaonoff -c /etc/mediaconfig/mediaonoff_config_hu.xml -i MONO
fi
echo IDEMU-HMI-START
# como o systemd no carro: se o HMI cair, sobe de novo
(n=0; while :; do
  LD_PRELOAD=/idemu/libidemuhmi.so $H/bin/Hmi8 -bsc -ap=$H/lib/hmi/applet -ro=$H/share/hmi/data/ro/ -lm=ramses_thread $HMILOG >> /tmp/hmi.log 2>&1
  r=$?; n=$((n+1)); echo "IDEMU-HMI-EXIT status=$r vez=$n up=$(cut -d' ' -f1 /proc/uptime)"; sleep 1
done) &
(last=""; same=0
while :; do
  sleep 30; P=$(pidof Hmi8)
  rss=$(grep -E 'VmRSS' /proc/$P/status | tr -s ' \t' ' ')
  echo "IDEMU-HB $rss threads=$(ls /proc/$P/task | wc -l) up=$(cut -d' ' -f1 /proc/uptime)"
  # HMI vivo mas sem crescer por 2 min (4 batimentos): despeja no console o que ele e os daemons dizem, onde cada thread dorme e quem consome CPU; repete a cada 5 min
  if [ -n "$P" ] && [ "$rss" = "$last" ]; then same=$((same+1)); else same=0; fi; last="$rss"
  if [ $same -eq 4 ] || { [ $same -gt 4 ] && [ $((same % 10)) -eq 4 ]; }; then
    echo "IDEMU-STALL begin same=$same"
    for d in idemuwl idemuinput; do echo "-- $d.log"; tail -n 4 /tmp/$d.log 2>/dev/null; done
    echo "-- hmi.log"; tail -n 20 /tmp/hmi.log 2>/dev/null
    for d in mediaapp NavController persod devicemanager pim; do echo "-- d_$d.log"; tail -n 4 /tmp/d_$d.log 2>/dev/null; done
    echo "-- wchan das threads do Hmi8"; for t in /proc/$P/task/*; do echo "$(cat $t/comm 2>/dev/null) $(cat $t/wchan 2>/dev/null) $(sed 's/.*) //' $t/stat 2>/dev/null | cut -c1)"; done | sort | uniq -c | sort -rn | head -n 12
    echo "-- loadavg $(cat /proc/loadavg) meminfo $(grep -E 'MemFree|MemAvailable' /proc/meminfo | tr -s ' \n' ' ')"
    echo "IDEMU-STALL end"
  fi
done) &
exec /bin/sh
