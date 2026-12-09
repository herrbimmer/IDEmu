#!/bin/sh
# IDEmu: estado do sistema no console serial (logs/console.log) 45 s e 120 s depois do boot
for t in 45 75; do
  sleep $t
  {
    echo "=== IDEMU-DIAG $(cut -d' ' -f1 /proc/uptime) s"
    systemctl --no-pager --failed 2>/dev/null | grep -E "failed" | head -n 20
    for u in ipcvmost vmostd winston HmiMain3D PersistencyManager dlt; do printf '%-20s %s\n' $u "$(systemctl is-active $u.service 2>/dev/null)"; done
    p=$(pidof HmiMain3D)
    if [ -n "$p" ]; then for q in $p; do echo "HmiMain3D $q $(grep -E '^(State|VmRSS|Threads)' /proc/$q/status | tr -s ' \t' ' ' | tr '\n' ' ')"; done; else echo "HmiMain3D não está rodando"; fi
    [ -f /tmp/pclhook.log ] && echo "pclhook: $(wc -l < /tmp/pclhook.log) leituras, $(grep -c ' file' /tmp/pclhook.log) dos arquivos do IDEmu"
    tail -n 8 /var/log/idemu-hmi.log 2>/dev/null
    tail -n 6 /var/log/idemu-wl.log 2>/dev/null
    journalctl --no-pager -n 12 -u HmiMain3D.service 2>/dev/null | cut -c1-200
    echo "=== IDEMU-DIAG fim"
  } > /dev/console 2>&1
done
