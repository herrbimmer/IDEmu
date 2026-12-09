"""IPU virtual da Entry Evo: a outra ponta dos sockets IMC do `vmostd` (o lado "FADO" do libvmostpluginimc). Detalhes em docs/ENTRYEVO.md.

Quadro IMC (os dois sentidos): u32le 0x5D1D42B6, u32be (0x67 << 24 | tamanho), u32be tipo, dados.
Tipos do vmostd para o IPU: 2 mensagem MOST (controle), 4 registro de FBlock local, 5/6 desregistro, 7 sombra (proxy) local.
Tipos do IPU para o vmostd (ImcConnection::handleIncomingMessage): 0 endereço do nó (u16 BE; avisa "rede no ar"), 1 estado (u8),
2 mensagem MOST de controle, 3 mensagem MOST High, 9 estado da configuração da rede (u8: 1 = OK; o vmostd a repassa aos clientes como o
Status do NetBlock), 10 ping, 12 registro central (u16 FBlocks, u16 sombras, entradas de 3 bytes), 13 memória MOST High, 14 "mande seu
registro de sombras".
Mensagem MOST (tipos 2 e 3): os dados e um rodapé de 8 bytes: endereço (u16 BE; destino na ida, origem na volta), FBlock, instância,
função (u16 BE), tipo de operação, 0.

As propriedades do carro vêm do MostCar do iDrive 5/6 (idemu/most.py): mesmo HMI (família ID5), mesmos FBlocks e layouts."""
import socket, struct, threading, time

MAGIC = 0x5D1D42B6
OP_SET, OP_GET, OP_SETGET, OP_STATUS, OP_ERROR = 0x0, 0x1, 0x2, 0xC, 0xF


class Msg(object):
    __slots__ = ('addr', 'fblock', 'inst', 'func', 'op', 'data')
    def __init__(self, addr, fblock, inst, func, op, data=b''):
        self.addr, self.fblock, self.inst, self.func, self.op, self.data = addr, fblock, inst, func, op, bytes(data)
    @classmethod
    def unpack(cls, b):
        if len(b) < 8: return None
        addr, fb, inst, func, op = struct.unpack_from('>HBBHB', b, len(b) - 8)
        return cls(addr, fb, inst, func, op, b[:-8])
    def pack(self):
        return self.data + struct.pack('>HBBHBB', self.addr, self.fblock, self.inst, self.func, self.op, 0)
    def __repr__(self):
        return '%04x %02x.%02x %03x op%x %s' % (self.addr, self.fblock, self.inst, self.func, self.op, self.data.hex())


def frame(typ, payload=b''):
    return struct.pack('<I', MAGIC) + struct.pack('>II', 0x67000000 | len(payload), typ) + payload


class VmostIpu(object):
    """Serve os dois sockets unix ligados por guestfwd ao imcrelay do guest. Registra tudo em `logp` (logs/ipu.log)."""
    NODE = 0x0100           # endereço do nó da head unit (tipo 0); o vmostd o usa como ouvinte nas assinaturas
    DEVICE = 0x0101         # nó dos FBlocks do carro (Vehicle, SystemFunctionPowerMode...) no registro central
    # FBlocks do carro anunciados no registro central (NetworkMaster 0x02, função 0xA01): sem eles os proxies do HMI não assinam nada.
    # SystemFunctionPowerMode d1.02 (estado de energia, marcador de sincronia com a chave), Vehicle 05.00 (terminal, marcha...), Kombi e0.01.
    # Monitor 6f.01 (o CID, "CHAMP2"): sem ele o CHmiDisplayService fica com m_bMonitorHardwareOn = 0 e mostra a tela preta.
    # CentralControlSystem e5.01 (ZGW_01): o controlador iDrive (rotor, aperto, inclinação e teclas), ver Zbe abaixo.
    # CCSVirtualFBlock e5.0F (do gateway): o estado do controlador (CccsState), que o torna "vivo" para o HMI.
    CAR = ((0xD1, 0x02), (0x05, 0x00), (0xE0, 0x01), (0x6F, 0x01), (0xE5, 0x01), (0xE5, 0x0F))

    def __init__(self, run_paths, logp, car=None):
        self.paths = run_paths
        self.logf = open(logp, 'a', buffering=1)
        self.stop_ev = threading.Event(); self.socks = []; self.conns = {}; self.lock = threading.Lock()
        self.frames = 0; self.rx = 0; self.tx = 0
        self.subs = {}            # (FBlock, instância) -> {função: ouvinte}
        self.local = set()        # FBlocks que o próprio guest registrou (HMI, rádio...): não respondemos por eles
        self.shadows = set()      # FBlocks remotos que o guest usa (sombras, tipo 7): anunciados no registro central
        self.acked = {}
        # propriedades que o próprio IPU mantém (o HMI as muda com Set): SystemFunctionPowerMode.UserMonitorControl (0x432) = 1, tela ligada.
        # Com 0 o CHmiDisplayService acha a tela desligada (m_bDisplayEnabled=0) e usa cada toque só para pedir UserMonitorControl.set(1).
        # Monitor.MonitorStatusFront (0x100, CPxyMonitor::CMonitorStatusFront::onIncomingMessage): Pos u16, StatusDisplay, PositionMonitor,
        # Screenformat, TypeMonitor, Resolution, StatusPicture, ColorResolution, StatusMonitorReady, SyncError (1 byte cada).
        # StatusPicture = 2 é o que o CHmiDisplayService::onPxyMonitorStatusFront entende como monitor ligado (m_bMonitorHardwareOn).
        self.props = {(0xD1, 0x02, 0x432): b'\x01', (0x6F, 0x01, 0x100): bytes((0, 0, 1, 0, 1, 0, 0, 2, 0, 1, 0)),
                      (0xE5, 0x0F, 0xC06): bytes((1, 0x1d, 1, 6))}       # CccsState: controlador 01 vivo (estado 6), ver Zbe
        self.car = car
        self.counts = {}
        self.zbe = Zbe(self)

    # ---------- E/S ----------
    def start(self):
        import os
        for name, p in self.paths.items():
            try: os.unlink(p)
            except OSError: pass
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(p); s.listen(2); self.socks.append(s)
            threading.Thread(target=self._serve, args=(s, name), daemon=True).start()
        return self

    def w(self, s):
        try: self.logf.write('%.3f %s\n' % (time.time(), s))
        except ValueError: pass

    def send(self, name, typ, payload=b''):
        with self.lock:
            c = self.conns.get(name)
            if c is None: return False
            try: c.sendall(frame(typ, payload)); self.tx += 1; return True
            except OSError: return False

    def send_most(self, m, name='ctrl'):
        if self.counts.setdefault(('tx', m.fblock, m.inst, m.func, m.op), 0) < 3: self.w('%s <- %r' % (name, m))
        self.counts[('tx', m.fblock, m.inst, m.func, m.op)] += 1
        return self.send(name, 2 if name == 'ctrl' else 3, m.pack())

    def _serve(self, ls, name):
        while not self.stop_ev.is_set():
            try: c, _ = ls.accept()
            except OSError: return
            with self.lock: self.conns[name] = c
            self.w('%s ligado' % name); buf = b''; self.greeted = False
            while not self.stop_ev.is_set():
                try: d = c.recv(65536)
                except OSError: d = b''
                if not d: self.w('%s fechado' % name); break
                buf += d
                while len(buf) >= 12:
                    mg = struct.unpack_from('<I', buf)[0]; ln, ty = struct.unpack_from('>II', buf, 4); n = ln & 0xffffff
                    if mg != MAGIC: self.w('%s quadro inválido %s' % (name, buf[:16].hex())); buf = b''; break
                    if len(buf) < 12 + n: break
                    p = buf[12:12 + n]; buf = buf[12 + n:]; self.frames += 1
                    try: self.on_frame(name, ty, p)
                    except Exception as e: self.w('erro %r' % (e,))
            with self.lock:
                if self.conns.get(name) is c: self.conns.pop(name)
            try: c.close()
            except OSError: pass

    def close(self):
        self.stop_ev.set()
        if self.car is not None:
            try: self.car.stop()
            except Exception: pass
        for s in self.socks + list(self.conns.values()):
            try: s.close()
            except OSError: pass
        try: self.logf.close()
        except OSError: pass

    # ---------- protocolo ----------
    def on_connect(self):
        """O IPU de verdade configura a rede MOST e avisa o vmostd. Aqui: endereço do nó e configuração OK."""
        self.send('ctrl', 0, struct.pack('>H', self.NODE))
        self.send('ctrl', 9, b'\x01')
        self.w('ctrl -> endereço %04x, configuração OK' % self.NODE)

    def on_frame(self, name, ty, p):
        # o chardev do QEMU liga ao abrir, bem antes do vmostd: a configuração vai no primeiro quadro que o vmostd manda
        if name == 'ctrl' and not getattr(self, 'greeted', False): self.greeted = True; self.on_connect()
        if ty in (2, 3):
            m = Msg.unpack(p)
            if m is None: self.w('%s tipo %d curto %s' % (name, ty, p.hex())); return
            self.rx += 1
            k = (m.fblock, m.inst, m.func, m.op)
            self.counts[k] = self.counts.get(k, 0) + 1
            if self.counts[k] <= 3: self.w('%s -> %r' % (name, m))
            self.on_most(m, name)
        elif ty == 4:
            if len(p) >= 2: self.local.add((p[0], p[1]))
            self.w('%s registro local %s' % (name, p.hex()))
        elif ty == 7:
            if len(p) >= 2: self.shadows.add((p[0], p[1]))
        elif ty == 10:
            self.send(name, 10, p)
        else:
            self.w('%s tipo %d tam %d %s' % (name, ty, len(p), p[:96].hex()))

    def attach_car(self, car):
        """Liga o MostCar (idemu/most.py). O publicador dele (a cada 0,25 s, com o CAN virtual) usa o próprio status_for: as propriedades que o IPU
        mantém (self.props) têm de valer lá também, senão o padrão neutro do iDrive 5/6 (UserMonitorControl = 0) desliga a tela de novo."""
        own = car.status_for
        car.status_for = lambda fb, inst, func: self.props[(fb, inst, func)] if (fb, inst, func) in self.props else own(fb, inst, func)
        self.car = car
        return car

    def status_for(self, fb, inst, func):
        if self.car is not None: return self.car.status_for(fb, inst, func)
        return self.props.get((fb, inst, func))

    def registry(self):
        """NetworkMaster.CentralRegistry.Status: (endereço u16, FBlock, instância) de cada FBlock do carro: os de CAR e todas as sombras do
        guest que não são dele mesmo nem de fornecedor (0xF0..0xFF, internos do IPU) nem o NetworkMaster."""
        devs = set(self.CAR) | {d for d in self.shadows if d[0] < 0xF0 and d[0] != 0x02}
        devs -= self.local
        return b''.join(struct.pack('>HBB', self.DEVICE, fb, inst) for fb, inst in sorted(devs))

    def on_most(self, m, name):
        if (m.fblock, m.inst) == Zbe.FB and self.zbe.on_most(m): return
        if m.fblock == 0x02 and m.func == 0xA01 and m.op == OP_GET:                                      # NetworkMaster.CentralRegistry
            self.send_most(Msg(self.NODE, 0x02, m.inst, 0xA01, OP_STATUS, self.registry()), name); return
        if (m.fblock, m.inst) in self.local: return
        if m.func == 1 and m.op in (OP_SET, OP_SETGET) and len(m.data) >= 5 and m.data[0] == 1:          # Notification.Set: [1][ouvinte u16][função u16]...
            listener = struct.unpack_from('>H', m.data, 1)[0]
            funcs = [struct.unpack_from('>H', m.data, i)[0] for i in range(3, len(m.data) - 1, 2)]
            subs = self.subs.setdefault((m.fblock, m.inst), {})
            known = [f for f in funcs if self.status_for(m.fblock, m.inst, f) is not None]
            # o HMI repete a assinatura até receber um Status: sem valor conhecido o ack vai só de vez em quando (como no iDrive 5/6, idemu/most.py)
            now = time.time(); key = (m.fblock, m.inst, tuple(funcs))
            if known or now - self.acked.get(key, 0) >= 30:
                self.acked[key] = now
                self.send_most(Msg(listener, m.fblock, m.inst, 1, OP_STATUS, m.data), name)        # ack
            for f in funcs:
                subs[f] = listener
                data = self.status_for(m.fblock, m.inst, f)
                if data is not None: self.publish(m.fblock, f, data, m.inst)
        elif m.op in (OP_SET, OP_SETGET) and (m.fblock, m.inst, m.func) in self.props:
            self.props[(m.fblock, m.inst, m.func)] = m.data
            self.w('%s Set %02x.%02x %03x = %s' % (name, m.fblock, m.inst, m.func, m.data.hex()))
            if not self.publish(m.fblock, m.func, m.data, m.inst) or m.op == OP_SETGET:
                self.send_most(Msg(m.addr if m.addr not in (self.NODE, 0xFFFF) else self.DEVICE, m.fblock, m.inst, m.func, OP_STATUS, m.data), name)
        elif m.op == OP_GET:
            data = self.status_for(m.fblock, m.inst, m.func)
            if data is not None: self.send_most(Msg(m.addr if m.addr != self.NODE else self.DEVICE, m.fblock, m.inst, m.func, OP_STATUS, data), name)

    def publish(self, fblock, fkt, data, inst=0):
        """Status de uma propriedade a quem a assinou (interface do MostCar: bridge.publish)."""
        listener = self.subs.get((fblock, inst), {}).get(fkt)
        if listener is None: return 0
        self.send_most(Msg(listener, fblock, inst, fkt, OP_STATUS, data))
        if self.car is not None: self.car._sent[(fblock, inst, fkt)] = data
        return 1

    # interface que o MostCar espera da ponte (bridge.link.log)
    @property
    def link(self): return self

    def log(self, s): self.w(s)


class Zbe(object):
    """Controlador iDrive virtual: o FBlock MOST CentralControlSystem (0xE5, instância 1 = ZGW_01), como o VirtualZBE do CIC (idemu/cic.py), com
    os layouts do HMI ID5 (CPxyCentralControlSystem::Cccs*::onIncomingMessage no libhmil6services). Cada mensagem começa por dois Eccs,
    remetente e destinatário: 01 = o controlador (o "drivingZbe" do HMI), 1D = a head unit (o RotaryEncoderConfig.Set do HMI vem como 1D 01):
      0xC10 RotaryEncoder        01 1D cnt pos_hi pos_lo 1E 00 (posição absoluta u16; o HMI anda pela diferença). O decodificador pula o
                                 campo de estouro nesta versão: com 8 bytes o HMI acusa SVC_NumberOutOfRange (E5.01.C10, offset 7)
      0xC20 PushButton           01 1D cnt estado dir campo bits (campo 0x1E + bits 1 = aperto; 0x1D + dir 1/2/4/8 = inclinação cima/direita/
                                 baixo/esquerda; campo 0 + bits = teclas 1 MENU, 2 BACK, 4 OPTION, 8 RADIO, 16 CD/MEDIA, 32 NAV, 64 TEL)
      0xC30 RotaryEncoderConfig  01 1D nn 00 (confirma o Set do HMI com o mesmo contador). O Set é 1D 01 nn opções u16 detentes u16 início
                                 sensor (1D 01 nn 00 0000 7FFF 1E): o rotor recomeça na posição de início; abaixo dela o HMI só reconfigura
                                 (log "[CCS] (ePU, h, #d, s, o)") e não anda
    O HMI só usa o controlador "vivo": CCSVirtualFBlock (e5.0F, do gateway) CccsState = 01 1D cnt 06 (remetente = drivingZbe, estado 6;
    CHmiCCSController::onCCSState). cnt é o contador de mensagens do controlador (o HMI ignora repetição)."""
    FB = (0xE5, 0x01)
    KEYS = {1: (0, 0, 1), 2: (0, 0, 2), 3: (0, 0, 4), 4: (0, 0, 16), 5: (0, 0, 8), 6: (0, 0, 64), 7: (0, 0, 32), 8: (0x1e, 0, 1),
            9: (0x1d, 1, 0), 10: (0x1d, 4, 0), 11: (0x1d, 8, 0), 12: (0x1d, 2, 0)}

    def __init__(self, ipu):
        self.ipu = ipu; self.cnt = 0; self.pos = 0x1000; self.lock = threading.Lock(); self.listener = None; self.configured = False

    def _next(self):
        self.cnt = (self.cnt + 1) & 0xff
        if self.cnt == 0xff: self.cnt = 0
        return self.cnt

    def _tel(self, func, data):
        if self.listener is None: return False
        return self.ipu.send_most(Msg(self.listener, self.FB[0], self.FB[1], func, OP_STATUS, bytes(data)))

    def _rotary(self):
        return self._tel(0xC10, [1, 0x1d, self._next(), self.pos >> 8, self.pos & 0xff, 0x1e, 0])

    def on_most(self, m):
        if m.func == 1 and m.op in (OP_SET, OP_SETGET) and len(m.data) >= 5 and m.data[0] == 1:
            self.listener = struct.unpack_from('>H', m.data, 1)[0]
            funcs = [struct.unpack_from('>H', m.data, i)[0] for i in range(3, len(m.data) - 1, 2)]
            self.ipu.send_most(Msg(self.listener, self.FB[0], self.FB[1], 1, OP_STATUS, m.data))
            if 0xC10 in funcs:                                     # o 1º Status do rotor faz o HMI mandar o RotaryEncoderConfig.Set
                with self.lock: self._rotary()
            return True
        if m.func == 0xC30 and m.op in (OP_SET, OP_SETGET) and len(m.data) >= 3:
            with self.lock:
                if len(m.data) >= 8: self.pos = struct.unpack_from('>H', m.data, 6)[0]        # posição de início pedida pelo HMI
                self._tel(0xC30, [1, 0x1d, m.data[2], 0]); self._rotary()
            if not self.configured: self.ipu.w('controlador iDrive configurado pelo HMI')
            self.configured = True
            return True
        return False

    def rotate(self, delta):
        with self.lock:
            for _ in range(min(abs(int(delta)), 20)):
                self.pos = (self.pos + (1 if delta > 0 else -1)) & 0xffff
                self._rotary()

    def key(self, code, down):
        k = self.KEYS.get(code)
        if not k: return False
        field, direction, bits = k
        with self.lock:
            return self._tel(0xC20, [1, 0x1d, self._next(), 1 if down else 0, direction if down else 0, field, bits])
