#!/bin/sh
# IDEmu: dlt-daemon com a configuração do IDEmu (nível dos contextos = IDEMU_DLT do ambiente, 4 = info). O IDEmu lê o log pela porta 3490
# (encaminhada pelo QEMU) e o grava em logs/dlt.log; com IDEMU_DLT_GUEST=1 o texto também fica no guest, em /var/log/idemu-dlt.txt.
. /etc/idemu/env 2>/dev/null
mkdir -p /tmp/logdata
sed "s/^ContextLogLevel = .*/ContextLogLevel = ${IDEMU_DLT:-4}/" /etc/idemu/idemu-dlt.conf > /tmp/idemu-dlt.conf
if [ -n "$IDEMU_DLT_GUEST" ]; then (sleep 2; exec /usr/bin/dlt-receive -a localhost >> /var/log/idemu-dlt.txt 2>&1) & fi
exec /usr/bin/dlt-daemon -c /tmp/idemu-dlt.conf > /var/log/idemu-dlt-daemon.log 2>&1
