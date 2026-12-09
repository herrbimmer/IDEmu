"""Leitor de DLT (GENIVI Diagnostic Log and Trace) pelo TCP do dlt-daemon do guest (porta 3490): cada mensagem vira uma linha de texto.

Usado pela Entry Evo (o QEMU encaminha uma porta local do Mac para a 3490 do guest, idemu/entryevo.py). Formato no fio: cabeçalho padrão
[htyp][mcnt][u16 BE tamanho total] + ECU (WEID) + sessão (WSID) + carimbo de tempo em 0,1 ms (WTMS), cabeçalho estendido (UEH: msin, noar,
APID, CTID) e a carga. Carga verbosa: para cada argumento, u32 de tipo (TYLE nos bits 0..3, BOOL 4, SINT 5, UINT 6, FLOA 7, STRG 9, RAWD 10)
e o valor; não verbosa: u32 do id da mensagem e os bytes."""
import socket, struct, threading, time

LEVELS = {1: 'fatal', 2: 'error', 3: 'warn', 4: 'info', 5: 'debug', 6: 'verbose'}


def _args(p, n, be):
    e = '>' if be else '<'; out = []; i = 0
    for _ in range(n):
        if i + 4 > len(p): break
        ti = struct.unpack_from(e + 'I', p, i)[0]; i += 4; tyle = ti & 15; size = {1: 1, 2: 2, 3: 4, 4: 8, 5: 16}.get(tyle, 0)
        if ti & 0x200 or ti & 0x400:                                    # STRG / RAWD
            ln = struct.unpack_from(e + 'H', p, i)[0]; i += 2; d = p[i:i + ln]; i += ln
            out.append(d.rstrip(b'\0').decode('utf-8', 'replace') if ti & 0x200 else d.hex())
        elif ti & 0x10:
            out.append(str(bool(p[i]))); i += 1
        elif ti & 0x60 and size:
            fmt = {1: 'b', 2: 'h', 4: 'i', 8: 'q'}.get(size)
            if fmt is None: out.append(p[i:i + size].hex())
            else: out.append(str(struct.unpack_from(e + (fmt if ti & 0x20 else fmt.upper()), p, i)[0]))
            i += size
        elif ti & 0x80 and size in (4, 8):
            out.append('%g' % struct.unpack_from(e + ('f' if size == 4 else 'd'), p, i)[0]); i += size
        else:
            out.append('<%x:%s>' % (ti, p[i:].hex()[:64])); break
    return ' '.join(out)


def parse(buf):
    """Mensagens completas de `buf`: ([(ecu, apid, ctid, nível, tempo em s, texto)], bytes consumidos)."""
    out = []; off = 0
    while len(buf) - off >= 4:
        if buf[off:off + 4] == b'DLS\x01': off += 4; continue        # cabeçalho serial (SendSerialHeader)
        htyp, mcnt, ln = buf[off], buf[off + 1], struct.unpack_from('>H', buf, off + 2)[0]
        if ln < 4 or (htyp >> 5) != 1:                               # versão 1 apenas: lixo -> procura o próximo byte
            off += 1; continue
        if len(buf) - off < ln: break
        m = buf[off:off + ln]; off += ln; i = 4; ecu = ''; tm = 0.0
        if htyp & 4: ecu = m[i:i + 4].rstrip(b'\0').decode('latin1'); i += 4
        if htyp & 8: i += 4
        if htyp & 16: tm = struct.unpack_from('>I', m, i)[0] / 10000.0; i += 4
        apid = ctid = ''; lvl = 0; noar = 0; verbose = False; mstp = 0
        if htyp & 1:
            msin, noar = m[i], m[i + 1]; apid = m[i + 2:i + 6].rstrip(b'\0').decode('latin1'); ctid = m[i + 6:i + 10].rstrip(b'\0').decode('latin1'); i += 10
            verbose = bool(msin & 1); mstp = (msin >> 1) & 7; lvl = (msin >> 4) & 15
        p = m[i:]
        if mstp == 3: continue                                        # mensagens de controle
        if verbose: txt = _args(p, noar, bool(htyp & 2))
        else: txt = ('[%d] ' % struct.unpack_from('>I' if htyp & 2 else '<I', p)[0] if len(p) >= 4 else '') + p[4:].hex()
        out.append((ecu, apid, ctid, LEVELS.get(lvl, str(lvl)) if mstp == 0 else 'trace', tm, txt))
    return out, off


class DltReader:
    """Liga a 127.0.0.1:porta (o dlt-daemon do guest) e grava as mensagens em `path`, reconectando enquanto o ambiente roda."""
    def __init__(self, port, path):
        self.port, self.path = port, path; self.stop_ev = threading.Event(); self.count = 0; self.sock = None
    def start(self): threading.Thread(target=self._run, daemon=True).start(); return self
    def _run(self):
        with open(self.path, 'a', buffering=1, encoding='utf-8', errors='replace') as f:
            while not self.stop_ev.is_set():
                try: s = socket.create_connection(('127.0.0.1', self.port), timeout=2)
                except OSError: time.sleep(1); continue
                self.sock = s; s.settimeout(1.0); buf = b''; got = False
                while not self.stop_ev.is_set():
                    try: d = s.recv(65536)
                    except socket.timeout: continue
                    except OSError: break
                    if not d: break
                    got = True; buf += d; msgs, used = parse(buf); buf = buf[used:]
                    for ecu, apid, ctid, lvl, tm, txt in msgs:
                        self.count += 1; f.write('%10.4f %-4s %-4s %-7s %s\n' % (tm, apid, ctid, lvl, txt.replace('\n', ' | ')))
                try: s.close()
                except OSError: pass
                self.sock = None
                time.sleep(0.5 if got else 1.0)       # o QEMU aceita a conexão antes do dlt-daemon existir e a fecha: tenta de novo
    def close(self):
        self.stop_ev.set()
        s = self.sock
        if s is not None:
            try: s.close()
            except OSError: pass
