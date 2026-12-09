#!/bin/sh
# IDEmu: a rede interna do carro que o net-init.sh do firmware monta (ponte vbr0 com as VLANs 73, 77 e 80), sem o Ethernet de verdade:
# a ponte tem uma porta "dummy" (portadora no ar) e o eth0 segue na rede de usuário do QEMU (idemu-net.sh). O sd-daemon (SOME/IP-SD)
# exige a vbr0.73 no ar; sem ele o HMI fica parado em "Waiting for sd_standby" (StackApplication.cpp).
ip link add idemu0 type dummy 2>/dev/null
brctl addbr vbr0
brctl setfd vbr0 0
ifconfig vbr0 hw ether 00:0a:08:18:14:6c
brctl addif vbr0 idemu0
ifconfig idemu0 up
vconfig add vbr0 73; vconfig add vbr0 77; vconfig add vbr0 80
ifconfig vbr0 0.0.0.0 up
ifconfig vbr0.73 160.48.199.119 netmask 255.255.255.128 up
ifconfig vbr0.77 160.48.199.225 netmask 255.255.255.248 up
ifconfig vbr0.80 160.48.199.185 netmask 255.255.255.248 up
for i in vbr0.73 vbr0.80 vbr0 idemu0; do echo 1 > /proc/sys/net/ipv6/conf/$i/disable_ipv6; done
echo 0 > /proc/sys/net/ipv4/icmp_echo_ignore_broadcasts
echo "idemu-netinit: vbr0.73 $(cat /sys/class/net/vbr0.73/operstate)" > /dev/console
exit 0
