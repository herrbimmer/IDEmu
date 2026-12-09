#!/bin/sh
# IDEmu: rede de usuário do QEMU (guest 10.0.2.15, host 10.0.2.2; o IPU virtual em 10.0.2.100:5701/5702, por guestfwd)
ifconfig eth0 10.0.2.15 netmask 255.255.255.0 up && route add default gw 10.0.2.2
exit 0
