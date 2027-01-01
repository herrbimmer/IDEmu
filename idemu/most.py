"""Servidor MOST falso (lado do host) para o `most` do SWFL.

No hardware, o `most` da head unit roda em modo *client* (`--devmode=client --SIPCProtocol=tcp`) e depende de dois canais com o
processador MOST (J5): o papel DSI `MOSTSubSystemServer.DSYSMOSTServer` (registro, registry, mensagens) e uma conexão SIPC por TCP
(porta 5555, endereço em $IPC_IP_ADDRESS) com os telegramas MOST.  No IDEmu o guest escuta em 127.0.0.1:5555 (SIPC) e :5556 (DSI)
dentro de `ioipc-idemu.so` e tunela os bytes pela UART do V850; as classes daqui são a outra ponta de cada conexão.
"""
import threading
import time


class _Peer(object):
    name = 'peer'

    def __init__(self, link):
        self.link = link
        self.conns = {}                                  # conn -> bytearray (recepção)
        self.stats = {'connections': 0, 'bytes_from_guest': 0, 'bytes_to_guest': 0}
        self.recent = []

    @property
    def connected(self):
        return bool(self.conns)

    def on_open(self, conn):
        self.conns[conn] = bytearray()
        self.stats['connections'] += 1
        self.link.log('%s[%d]: conectou' % (self.name, conn))

    def on_close(self, conn):
        self.conns.pop(conn, None)
        self.link.log('%s[%d]: desconectou' % (self.name, conn))

    def on_data(self, conn, data):
        self.stats['bytes_from_guest'] += len(data)
        self.link.log('%s[%d] <- %d bytes: %s' % (self.name, conn, len(data), bytes(data[:128]).hex()))
        self.recent.append((round(time.time() - self.link.t0, 2), 'rx', bytes(data[:48]).hex()))
        del self.recent[:-40]

    def send(self, data, conn=None):
        conn = next(iter(self.conns), None) if conn is None else conn
        if conn is None:
            return
        self.stats['bytes_to_guest'] += len(data)
        self.link.log('%s[%d] -> %d bytes: %s' % (self.name, conn, len(data), bytes(data[:128]).hex()))
        self.link.conn_write(conn, data)

    def snapshot(self):
        d = dict(self.stats)
        d['connected'] = self.connected
        d['recent'] = list(self.recent[-12:])
        return d


class MostSipc(_Peer):
    """Telegramas MOST (`most` -> J5) em [len:4 LE][MessageType][padding até múltiplo de 4]."""
    name = 'SIPC'


class MostDsi(_Peer):
    """Papel DSI `MOSTSubSystemServer.DSYSMOSTServer` (versão 4.5): registrado no servicebroker do guest como interface TCP
    apontando para 127.0.0.1:5556, que o guest tunela até aqui.  O protocolo (MoCCA DSI sobre TCP) ainda está em estudo."""
    name = 'DSI'
    ROLE, PORT, VERSION = 'MOSTSubSystemServer.DSYSMOSTServer', 5556, (4, 5)

    def register(self, ip=0x7f000001):
        self.link.log('DSI: registrando %s v%d.%d (porta %d)' % (self.ROLE, self.VERSION[0], self.VERSION[1], self.PORT))
        self.link.sb_register(self.ROLE, self.PORT, self.VERSION[0], self.VERSION[1], ip)


class MostBridge(object):
    """Canal 25 do io-ipc: a ponte DSI do `most` (CDSYSMOSTServerDSIIPCBridgeStub) com o V850.

    Mensagem = cabeçalho de 20 bytes + payload (CHBByteStream: inteiros little-endian sem alinhamento):
        [0]   u8   1
        [2]   u16  chave da interface (0x04f1, a mesma que o `most` envia no "hello")
        [4]   u8   versão maior (4)     [5] u8 versão menor (5)
        [6]   u16  id da mensagem: requisição 1..0x13; assinatura/atualização = 0x8000|n e 0xC000|n (UpdateId 0x8000000n / 0xC000000n)
        [8]   u16  tamanho total (cabeçalho + payload)
        [0x10] u16 chave do cliente (o `most` guarda o valor recebido e o devolve nas respostas)
    Requisições (V850 -> `most`): 2/6/7 registrar dispositivos/controladores (id do cliente u32 + vetor), 4 `requestProcessMessage`,
    5 `registerMOSTClient` (sem payload), 8 `requestChangeInstID` (u32,u16,u8), 9 `requestCleanUp`...
    """
    KEY, VER = 0x04f1, (4, 5)

    def __init__(self, link):
        self.link = link
        self.hello = None
        self.msgs = []
        self.stats = {'rx': 0, 'tx': 0}
        self.subs = {}          # (FBlock, instância) -> {FktID: dispositivo ouvinte}
        self.counts = {}
        self.seen = {}          # (FBlock, instância, FktID) -> última mensagem Set/SetGet/Get do HMI (o que o HMI manda a Kombi, HUD etc.): {'op','data','t','n'}
        self.device_id = 0x2002
        self._acked = {}
        self._hold = False
        self.car = MostCar(self)
        self.registered = set()  # (FBlock, instance) registered with the guest's `most`
        # every message the head unit sends to the cluster's FBlocks (TAP_FBLOCKS), Notification subscriptions included, in order (GET /api/most/tap)
        import collections
        self.tap = collections.deque(maxlen=self.TAP_MAX)
        self.tap_seq = 0
        self.hud = MostHudTerminal(self)

    @staticmethod
    def parse(p):
        if len(p) < 20:
            return None
        import struct
        return {'b0': p[0], 'key': struct.unpack_from('<H', p, 2)[0], 'ver': (p[4], p[5]), 'id': struct.unpack_from('<H', p, 6)[0],
                'len': struct.unpack_from('<H', p, 8)[0], 'cf': struct.unpack_from('<H', p, 0x10)[0], 'payload': bytes(p[20:])}

    def on_message(self, payload):
        h = self.parse(payload)
        self.stats['rx'] += 1
        if h is None:
            self.link.log('ponte25: mensagem curta %s' % bytes(payload).hex())
            return
        if self.hello is None:
            self.hello = h
            if getattr(self.link, 'bridge_auto', True):
                self.start()
        if h['id'] == 0x8000 and len(h['payload']) >= 6:
            self.on_client_registered(*_st.unpack_from('<IH', h['payload']))
            return
        self.msgs.append(h)
        del self.msgs[:-60]
        # 29 = id do cliente (4) + cabeçalho da MessageType (25), sem dados. Com o mínimo antigo (33) os telegramas com menos de 4 bytes de dados (o Set do modo do mapa,
        # MapControl 0x222, leva 1 byte; os Get, 0 ou 1) iam só para o log e nunca eram respondidos: a tile Navegação da tela inicial ficava preta (docs/V850.md, "Mapa")
        if h['id'] == 0x8001 and len(h['payload']) >= 29:
            try:
                self.on_most(MostMessage.parse(h['payload'], 4))
            except Exception as e:          # um telegrama estranho nunca derruba o enlace
                self.link.log('ponte25: telegrama ilegível: %r' % (e,))
            return
        self.link.log('ponte25 <- id=%#x len=%d cf=%#x payload=%s' % (h['id'], h['len'], h['cf'], h['payload'][:64].hex()))

    # --- snapshot (boot rápido) ---------------------------------------------------------------------------------
    def hold(self, on):
        """Pausa/retoma o envio ao guest (na pausa os quadros esperam na fila): nada pode estar a caminho quando o QEMU salva o estado."""
        self._hold = on
        cv = getattr(self, '_cv', None)
        if cv is not None:
            with cv:
                cv.notify_all()

    def export_state(self):
        q = getattr(self, '_pending', None) or {}
        with getattr(self, '_cv', threading.Condition()):
            frames = [f.hex() for f in q.values()]
        return {'hello': self.hello is not None, 'client': self.CLIENT, 'device_id': self.device_id, 'subs': [[k[0], k[1], {'%x' % f: d for f, d in v.items()}] for k, v in self.subs.items()],
                'acked': [list(k) for k in self._acked], 'sent': [[k[0], k[1], k[2], v.hex()] for k, v in self.car._sent.items()], 'avg_speed': self.car.avg_speed, 'avg_cons': self.car.avg_cons,
                'trip': [self.car.trip_start, self.car.trip_odo], 'pending': frames, 'devices': sorted(self.registered)}

    def import_state(self, d):
        self.hello = {} if d['hello'] else None      # já registrado: o `most` não vai repetir o "hello"
        self.CLIENT, self.device_id = d['client'], d['device_id']
        self.subs = {(a, b): {int(f, 16): dev for f, dev in v.items()} for a, b, v in d['subs']}
        self.car._sent = {(a, b, c): bytes.fromhex(v) for a, b, c, v in d['sent']}
        self._acked = {tuple(k): time.time() for k in d.get('acked', ())}
        self.car.avg_speed, self.car.avg_cons = d['avg_speed'], d['avg_cons']
        self.car.trip_start, self.car.trip_odo = d.get('trip') or (None, None)
        self.registered = {tuple(x) for x in d.get('devices', ())}
        for f in d.get('pending', ()):
            self._enqueue(bytes.fromhex(f))

    # --- dispositivos MOST do V850 ----------------------------------------------------------------------------
    CLIENT = 2
    @staticmethod
    def hmi_devices():
        """(FBlock, instância) de todos os dispositivos MOST que o HMI sabe usar (idemu/data/hmi_most_map.json, extraído do HmiMain3D do SWFL
        007_051_002 por tools/hmi_most_map.py: FactoryInstID de cada grupo CPxy*)."""
        import json, os
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'hmi_most_map.json')) as f:
            m = json.load(f)
        return sorted({(d['fblock'], d['inst']) for d in m['devices'] if d['inst'] is not None})
    DEVCTRL = 0x0200
    # dispositivos do carro (FBlock, instância): Kombi (0xE0/0), Vehicle (0x05/0); `IDEMU_MOST_DEVICES=all` registra os 171 do HMI (satura a CPU do guest)
    # + blocos que o HMI assina e para os quais ha Status neutro validado (idemu/data/hmi_property_defaults.json); registrados no boot porque o HMI cria os CDevCar* na inicializacao
    CORE_DEVICES = ((0xE0, 0), (0x05, 0), (0xD1, 2), (0xD1, 4), (0xD1, 16), (0xD1, 17), (0xE5, 1), (0xE5, 3), (0xE5, 15), (0xC0, 3), (0x03, 0), (0x71, 0),
                    (0x15, 2), (0x15, 3), (0x15, 12), (0xE1, 0))
    # navegação (com NAVI_VARIANTE != keine_navi): Navigation (posição/GPS bruto) e NavigationInfo (posição+rumo+velocidade). IDEMU_NAV_DEVICES=0 não os registra no boot
    NAV_DEVICES = ((0x52, 0), (0xCD, 1), (0xCD, 3), (0xDA, 1))
    # telefone: Bluetooth (0x54/0), Telephone (0x50/1..4) e GeneralPhoneBook (0x51/0). No carro quem os serve é o processo Connectivity (/opt/conn, fora do disco do IDEmu).
    # Só têm efeito com PHONE_TYPE=internal_phone na codificação (sem ela o CDevCarBluetooth ignora o MOST e o HMI não assina nada). IDEMU_PHONE_DEVICES=0 não os registra
    PHONE_DEVICES = ((0x54, 0), (0x50, 1), (0x50, 2), (0x50, 3), (0x50, 4), (0x51, 0))
    # HUD terminal: FBlock 0x82 instance 0, which on an F-series car the instrument cluster hosts. HmiMain3D's CPxyHUD_Terminal (HUD settings) and the
    # navigation's HUD guidance talk to it; served by MostHudTerminal. Opt-in: IDEMU_HUD_DEVICES=1 registers it at boot (docs/API.md, "HUD terminal")
    HUD_DEVICES = ((0x82, 0),)
    # the cluster's FBlocks whose incoming messages GET /api/most/tap keeps: HUD terminal 0x82, Kombi 0xE0, HUD 0xE1
    TAP_FBLOCKS = (0x82, 0xE0, 0xE1)
    TAP_MAX = 4000

    def tap_add(self, m):
        """Keeps a message the head unit sent to one of the cluster's FBlocks (TAP_FBLOCKS) for GET /api/most/tap."""
        self.tap_seq += 1
        self.tap.append({'seq': self.tap_seq, 't': round(time.time(), 3), 'dst': m.dst, 'src': m.src, 'fblock': m.fblock, 'inst': m.inst,
                         'func': m.func, 'op': m.op, 'data': bytes(m.data).hex()})

    def tap_since(self, since=0, limit=500):
        """(seq, messages): the kept messages after `since`, at most `limit`. `seq` is the number of the last one returned, or the latest number when none
        is newer, so that a reader that asks again with since=seq misses nothing; a reader whose `since` is above `seq` is looking at an older ring."""
        out = [e for e in list(self.tap) if e['seq'] > since][:max(1, limit)]
        return (out[-1]['seq'] if out else self.tap_seq), out

    def register_devices(self, devs):
        self.registered |= set(devs)
        keys = [(fb << 8) | inst for fb, inst in devs]
        for i in range(0, len(keys), 40):
            ch = keys[i:i + 40]
            self.send(2, _st.pack('<IHI', self.CLIENT, 0, len(ch)) + b''.join(_st.pack('<H', k) for k in ch))

    def start(self):
        """Chamado no "hello" do `most`: registra o V850 como cliente MOST; o resto segue na resposta (id 0x8000)."""
        self.send(5)

    def on_client_registered(self, client_id, device_id):
        self.CLIENT = client_id
        self.device_id = device_id
        self.link.log('ponte25: cliente MOST %d, dispositivo %#06x' % (client_id, device_id))
        self.send(3, _st.pack('<IHI', client_id, 0, 1) + _st.pack('<H', self.DEVCTRL))
        import os
        sel = os.environ.get('IDEMU_MOST_DEVICES', 'core')
        devs = self.hmi_devices() if sel == 'all' else self.CORE_DEVICES + (self.NAV_DEVICES if os.environ.get('IDEMU_NAV_DEVICES', '1') != '0' else ()) + \
            (self.PHONE_DEVICES if os.environ.get('IDEMU_PHONE_DEVICES', '1') != '0' else ()) + \
            (self.HUD_DEVICES if os.environ.get('IDEMU_HUD_DEVICES', '0') == '1' else ()) if sel == 'core' else ()
        self.register_devices(devs)

    RETRY_ACK_S = 30.0       # intervalo mínimo entre acks de Notification de uma propriedade sem valor conhecido

    def on_most(self, m):
        """Telegrama do HMI/MSS para um dos FBlocks que registramos."""
        k = (m.fblock, m.inst, m.func, m.op)
        self.counts[k] = self.counts.get(k, 0) + 1
        if m.fblock in self.TAP_FBLOCKS:
            self.tap_add(m)
        if m.func != 1:
            import time as _t
            sk = (m.fblock, m.inst, m.func); old = self.seen.get(sk)
            self.seen[sk] = {'op': m.op, 'data': bytes(m.data), 't': _t.time(), 'n': (old['n'] if old else 0) + 1}
        if m.func == 1 and m.op == MostMessage.OP_SET and len(m.data) == 5 and m.data[0] == 1:      # FktID 0x001 = Notification
            fkt = _st.unpack('>H', m.data[3:5])[0]
            self.subs.setdefault((m.fblock, m.inst), {})[fkt] = _st.unpack('>H', m.data[1:3])[0]     # fkt -> dispositivo ouvinte
            data = self.car.status_for(m.fblock, m.inst, fkt) if self.car is not None else None        # valor inicial da propriedade assinada
            if data is None and (m.fblock, m.inst) == MostHudTerminal.TARGET:
                data = self.hud.status_for(fkt)
            # O HMI repete a assinatura ("notification retry") até receber um Status. Para as propriedades sem valor conhecido (~50, ~30 repetições/s no total), responder a cada repetição
            # saturava o canal 25: o guest descartava mensagens ("rx: fila cheia") com o `most` sob pressão. Elas recebem o ack só de vez em quando; repetir não adianta nada.
            now, key = time.time(), (m.fblock, m.inst, fkt)
            if data is not None or now - self._acked.get(key, 0) >= self.RETRY_ACK_S:
                self._acked[key] = now
                self.send_most(MostMessage(m.src, m.dst, m.fblock, m.inst, 1, MostMessage.OP_STATUS, m.data))
            if data is not None:
                self.publish(m.fblock, fkt, data, m.inst)
                self.car._sent[(m.fblock, m.inst, fkt)] = data
        elif (m.fblock, m.inst) == MostHudTerminal.TARGET:                            # HUD terminal call or property
            self.hud.on_message(m)
        elif m.fblock == 0xDA and self.car is not None and self.car.map_set(m.inst, m.func, m.op, m.data):
            self.link.log('ponte25 mapa <- %03x op=%d %s' % (m.func, m.op, m.data.hex()))
            data = self.car.status_for(m.fblock, m.inst, m.func)
            if data is not None:
                self.send_most(MostMessage(m.src, m.dst, m.fblock, m.inst, m.func, MostMessage.OP_STATUS, data))
                self.publish(m.fblock, m.func, data, m.inst)
                self.car._sent[(m.fblock, m.inst, m.func)] = data
        elif (m.fblock, m.inst) == MostCar.KOMBI and m.func in (0x203, 0x302) and self.car is not None and len(m.data) >= 2:
            ident = _st.unpack('>H', m.data[:2])[0]        # CRequestCCMsg / CRequestCBSServiceHint: o HMI pede os detalhes da mensagem (0x200) ou do serviço (0x303) selecionado
            fkt, data = (0x200, self.car.cc_detail(ident)) if m.func == 0x203 else (0x303, self.car.cbs_hint(ident))
            if data is not None:
                self.publish(m.fblock, fkt, data, m.inst)
            self.send_most(MostMessage(m.src, m.dst, m.fblock, m.inst, m.func, MostMessage.OP_STATUS, m.data[:2]))
        elif m.fblock == 0xDA and m.op == MostMessage.OP_GET and self.car is not None and self.car.status_for(m.fblock, m.inst, m.func) is not None:
            self.send_most(MostMessage(m.src, m.dst, m.fblock, m.inst, m.func, MostMessage.OP_STATUS, self.car.status_for(m.fblock, m.inst, m.func)))   # Get de MapControl (0x222, 0x21E...)
        elif self.counts[k] <= 2:
            self.link.log('ponte25 MOST <- %r' % (m,))

    def send_most(self, m):
        # Status (inclusive o ack de Notification, função 1) só vale pelo valor mais recente: coalesce na fila de envio em vez de empilhar (ver _enqueue)
        key = (m.fblock, m.inst, m.func, m.data if m.func == 1 else None) if m.op == MostMessage.OP_STATUS else None
        self.send(4, _st.pack('<I', self.CLIENT) + m.pack(), coalesce=key)

    def publish(self, fblock, fkt, data, inst=1):
        """Envia `Status` de uma propriedade a quem a assinou (Notification); devolve o número de ouvintes atendidos."""
        n = 0
        dev = self.subs.get((fblock, inst), {}).get(fkt)
        if dev is not None:
            self.send_most(MostMessage(dev, getattr(self, 'device_id', 0x2002), fblock, inst, fkt, MostMessage.OP_STATUS, data)); n = 1
        return n

    def send(self, msgid, payload=b'', cf=0xffff, b0=1, coalesce=None):
        import struct
        hdr = bytearray(20)
        hdr[0] = b0
        struct.pack_into('<H', hdr, 2, self.KEY)
        hdr[4], hdr[5] = self.VER
        struct.pack_into('<H', hdr, 6, msgid)
        struct.pack_into('<H', hdr, 8, 20 + len(payload))     # o `most` grava aqui o tamanho TOTAL (cabeçalho + payload)
        struct.pack_into('<H', hdr, 0x10, cf)
        self.stats['tx'] += 1
        self.link.log('ponte25 -> id=%#x len=%d payload=%s' % (msgid, len(payload), bytes(payload)[:64].hex()))
        self._enqueue(bytes(hdr) + bytes(payload), coalesce)

    # Ritmo de envio ao guest: com muitos dispositivos registrados, o HMI assina ~170 propriedades de uma vez e cada uma recebe ack + valor inicial
    # (~350 mensagens em segundos); isso estourava a fila rx25 do io-ipc e o `most` morria (HMI: "ComponentDisconnected" -> SVC_FatalError em cascata).
    RATE = 30.0      # mensagens/s (IDEMU_MOST_RATE; 0 = sem limite). Era 10/s com o relógio do guest 10x adiantado (ver runtime.CPU); o limite segue porque o io-ipc tem fila finita (rx25)
    BURST = 4

    # Sem coalescer, o HMI repetia as assinaturas ("notification retry", ~1,6 s por propriedade) mais rápido do que RATE as atendia: a fila crescia sem limite (chegou a ~30 min de atraso), o HMI
    # recebia valores velhos e, como a resposta atrasava, repetia ainda mais. Agora a fila guarda só o último Status de cada propriedade, na posição do primeiro ainda pendente.
    def _enqueue(self, frame, key=None):
        import collections, os
        if getattr(self, '_pending', None) is None:
            try:
                self._rate = float(os.environ.get('IDEMU_MOST_RATE', self.RATE))
            except ValueError:
                self._rate = self.RATE
            self._pending, self._cv, self._seq = collections.OrderedDict(), threading.Condition(), 0
            if self._rate > 0:
                threading.Thread(target=self._pump, daemon=True, name='most-tx').start()
        if self._rate <= 0:
            self.link.send(25, frame)
            return
        with self._cv:
            if key is None:
                self._seq += 1
                key = ('seq', self._seq)
            self._pending[key] = frame
            self._cv.notify()

    def stop(self):
        """Encerra os threads da ponte (most-car e most-tx) quando o ambiente para."""
        self._closed = True
        self.car.stop()
        cv = getattr(self, '_cv', None)
        if cv is not None:
            with cv:
                cv.notify_all()

    def _pump(self):
        import time
        tokens, last = float(self.BURST), time.time()
        while not getattr(self, '_closed', False):
            with self._cv:
                while (not self._pending or self._hold) and not getattr(self, '_closed', False):
                    self._cv.wait()
                if getattr(self, '_closed', False):
                    return
            while True:
                now = time.time()
                tokens = min(float(self.BURST), tokens + (now - last) * self._rate); last = now
                if tokens >= 1.0:
                    tokens -= 1.0
                    break
                time.sleep((1.0 - tokens) / self._rate)
            with self._cv:                                  # só tira da fila na hora de enviar: um Status mais novo ainda substitui este durante a espera do limitador
                if self._hold or not self._pending:
                    continue
                _, frame = self._pending.popitem(last=False)
            try:
                self.link.send(25, frame)
            except Exception:
                pass

    def snapshot(self):
        return {'hello': bool(self.hello), 'rx': self.stats['rx'], 'tx': self.stats['tx'], 'client': self.CLIENT, 'car': {'speed_avg': round(self.car.avg_speed, 1), 'cons_avg': round(self.car.avg_cons, 1)},
                'tx_pending': len(getattr(self, '_pending', None) or ()),
                'subscriptions': {'%02X%02X' % k: sorted(v) for k, v in self.subs.items()},
                'recent': [{'id': m['id'], 'len': m['len'], 'payload': m['payload'][:24].hex()} for m in self.msgs[-10:]]}


import struct as _st


class MostMessage(object):
    """`DSYSMOSTTypes::MessageType` serializada (CHBByteStream, little-endian, sem alinhamento), como trafega na ponte do canal 25:
        i32 eTransmissionType | i32 variante (0 = TXControl normal) | u16 destino | u16 origem | u8 FBlock | u8 instância |
        u16 função | u8 OpType | u32 (=1) | u32 n | n bytes de dados
    (`informationProcessMessage` traz um u32 antes: id do cliente, 0 = difusão.)"""
    OP_SET, OP_GET, OP_SETGET, OP_STATUS = 0, 1, 2, 0x0C

    def __init__(self, dst, src, fblock, inst, func, op, data=b'', ttype=2, var=0, hlen=1):
        self.dst, self.src, self.fblock, self.inst, self.func, self.op = dst, src, fblock, inst, func, op
        self.data, self.ttype, self.var, self.hlen = bytes(data), ttype, var, hlen

    def pack(self):
        return (_st.pack('<ii', self.ttype, self.var) + _st.pack('<HHBBHBI', self.dst, self.src, self.fblock, self.inst, self.func, self.op, self.hlen)
                + _st.pack('<I', len(self.data)) + self.data)

    @classmethod
    def parse(cls, p, off=0):
        ttype, var = _st.unpack_from('<ii', p, off); o = off + 8
        dst, src, fb, inst, func, op, hlen = _st.unpack_from('<HHBBHBI', p, o); o += 13
        n, = _st.unpack_from('<I', p, o); o += 4
        return cls(dst, src, fb, inst, func, op, p[o:o + n], ttype, var, hlen)

    def __repr__(self):
        return 'MOST %04X->%04X %02X%02X %04X op=%d %s' % (self.src, self.dst, self.fblock, self.inst, self.func, self.op, self.data.hex())


class MostCar(object):
    """Alimenta o HMI com os dados do carro virtual (CAN) publicando `Status` das propriedades MOST que ele assinou.

    Propriedades conhecidas (layout lido do código do HMI, tools/hmi_most_map.py; semântica confirmada na tela):
      Kombi (0xE0, instância 0) 0x509 `CBordcomputerAverage`: u16 A | u12 B | u12 velocidade média (0,1 km/h) | u12 D |
          u12 consumo médio (0,1 l/100 km) | u8 unidade (1 = métrico) | u8 unidade  ->  tile "Meu Veículo" da tela inicial.
      Kombi 0x504/0x512 autonomia e 0x510/0x511 início, tempo e distância da viagem (ver _kombi_status).
    """
    KOMBI = (0xE0, 0)
    VEHICLE = (0x05, 0)
    POWER = (0xD1, 2)              # SystemFunctionPowerMode
    NAV = (0x52, 0)                # Navigation
    NAVINFO = (0xCD, 3)            # NavigationInfo
    BLUETOOTH = (0x54, 0)          # Bluetooth (o Connectivity no carro)

    def __init__(self, bridge):
        self.bridge = bridge
        self.can = None
        self.lang = 'en'               # idioma dos textos que o Kombi manda (Check Control e serviços); o runtime põe o da codificação
        self.gps = None
        self.map = None
        self._map_scale = 2
        self._map_vals = {}
        self.avg_speed = 0.0
        self.avg_cons = 0.0
        self.trip_start = None         # início da viagem do computador de bordo (epoch); fixado no primeiro Status com o CAN ligado
        self.trip_odo = None           # hodômetro (km) nesse instante
        self._stop = False
        self._sent = {}

    _DEFAULTS = None

    @classmethod
    def _defaults(cls):
        """Status neutro (zeros) por propriedade: sem ele o HMI repete o pedido de Notification ~1x/s para cada uma (carga no guest)."""
        if cls._DEFAULTS is None:
            import json, os
            try:
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'hmi_property_defaults.json')) as f:
                    cls._DEFAULTS = json.load(f)['defaults']
            except Exception:
                cls._DEFAULTS = {}
        return cls._DEFAULTS

    def attach_can(self, can):
        """Liga ao CAN virtual (idemu.canbus.CanBus) e passa a publicar a cada segundo."""
        import threading
        self.can = can
        threading.Thread(target=self._run, daemon=True, name='most-car').start()

    def stop(self):
        self._stop = True

    def _sig(self, name, default=0.0):
        try:
            v = self.can.get_signal(name) if self.can else None
            return default if v is None else float(v)
        except Exception:
            return default


    LATLON_LSB = 180.0 / 2 ** 31        # s32 em 180/2^31 graus (confirmado: HmiMain3D 0x165c288 divide por 2^31/180 para obter graus)

    def _gps(self):
        """(fix, lat, lon, alt_m, rumo_graus, velocidade_kmh, satélites, hdop) do GPS virtual, ou None sem GPS."""
        g = self.gps
        if g is None:
            return None
        try:
            st = g.state()
            return (bool(st['fix']), float(st['lat']), float(st['lon']), float(st['alt']), float(st['heading']), float(st['speed_kmh']), int(st['sats']), float(st['hdop']))
        except Exception:
            return None

    def _nav_status(self, fblock, fkt):
        """Status das propriedades de posição do HMI (Navigation 0x52/0 e NavigationInfo 0xCD/3); layout lido do HmiMain3D (/tmp/layout.py)."""
        import os, time
        if '%x' % fkt in os.environ.get('IDEMU_NAV_SKIP', '').split(','):           # depuração: não envia esta propriedade (IDEMU_NAV_SKIP=20b,440)
            return None
        ov = os.environ.get('IDEMU_NAV_OVERRIDE')                                    # depuração: arquivo JSON {"<fblock hex>:<fkt hex>": "<hex do payload>"} lido a cada Status
        if ov:
            try:
                import json
                with open(ov) as f:
                    h = json.load(f).get('%x:%x' % (fblock, fkt))
                if h is not None:
                    return bytes.fromhex(h)
            except Exception:
                pass
        if fblock == 0x52 and fkt == 0x23c:                  # CNav_StateOfOperation: u8. 2 = totalmente operável (log do HMI: isNaviFullyOperable='true'; abre o menu Navegação e o mapa). IDEMU_NAV_STATE troca o valor
            return bytes((int(os.environ.get('IDEMU_NAV_STATE', '2'), 0) & 0xFF,))
        g = self._gps()
        if g is None:
            return None
        fix, lat, lon, alt, hdg, spd, sats, hdop = g
        ilat = max(-2**31, min(2**31 - 1, int(round(lat / self.LATLON_LSB)))); ilon = max(-2**31, min(2**31 - 1, int(round(lon / self.LATLON_LSB))))   # lon = 180,0 dava 2^31 e quebrava o pack
        alt = max(-0x8000, min(0x7FFF, alt))
        hdg8 = int(round(hdg % 360.0 * 256 / 360)) & 0xFF      # rumo em u8: 360/256 graus (CNaviSplitscreenPositionView, HmiMain3D 0x127a868)
        if fblock == 0x52 and fkt == 0x243:                  # CPos_Position: u16 | s32 lat | s32 lon | u8 | s16
            return _st.pack('>HiiBh', 0, ilat, ilon, hdg8, max(-0x8000, min(0x7FFF, int(round(spd)))))     # mesmos campos de 0x20b, sem o seletor (semântica dos três últimos por analogia, não confirmada)
        if fblock == 0x52 and fkt == 0x440:                  # CGPS_RawData: s32 lat | s32 lon | u8 | u8<=80 usados | u8<=80 visiveis | s16 | u8 | s16 | u16 ano | mes | dia | h | min | s
            t = time.gmtime()
            return _st.pack('>iiBBBhBhHBBBBB', ilat, ilon, 3 if fix else 0, min(80, sats), min(80, sats + 2), int(round(alt)), int(round(hdop * 10)) & 0xFF,
                            int(round(hdg)) & 0x7FFF, t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min, t.tm_sec)
        if fblock == 0xCD and fkt == 0x20b:                  # CPositionHeadingSpeed (handler em 0x23b8468): u8 seletor (0 = todos os campos) | u8 == 0 | u16 ? | s32 lat | s32 lon | u8 rumo | s16 (velocidade? unidade não confirmada)
            return _st.pack('>BBHiiBh', 0, 0, 0, ilat, ilon, hdg8, max(-0x8000, min(0x7FFF, int(round(spd)))))
        if fblock == 0xCD and fkt == 0x202:                  # CGPSPosition (handler em 0x23b8624): u32 lon | u32 lat em milissegundos de arco, deslocados de 2^31; 0xFFFFFFFF = inválido (getter em 0x1602ee0). É o que a tela de posição usa na instância 3
            if not fix:
                return b'\xff' * 8
            return _st.pack('>II', 0x80000000 + int(round(lon * 3600000)), 0x80000000 + int(round(lat * 3600000)))
        if fblock == 0xCD and fkt == 0x203:                  # CGPSPositionExtension (handler em 0x23b6a60): u8 rumo | u16 ? | u16<=0xFFF ? | u16 ?
            return _st.pack('>BHHH', hdg8, 0, 0, 0)
        return None

    # ---- MapControl (0xDA): o HMI pede escala, vista, modo... ao processo de navegação. Quem desenha é src/glhost/map.c (idemu/mapsvc.py); layouts lidos do HmiMain3D.
    MAPCTL = {0x200: bytes(8) + _st.pack('>II', 1440, 540), 0x201: b'\x01', 0x221: b'\x00', 0x222: b'\x00', 0xc21: b'\x01', 0xcd2: bytes(8) + _st.pack('>II', 1440, 540), 0x813: b'\x00'}
    MAP_EDITABLE = (0x200, 0x201, 0x220, 0x221, 0x222, 0xc21, 0xcd2)

    def map_set(self, inst, fkt, op, data):
        """Set/SetGet do HMI numa propriedade de MapControl. Devolve True se a função é conhecida."""
        if inst != 1 or op not in (MostMessage.OP_SET, 2) or fkt not in self.MAP_EDITABLE:
            return False
        if fkt == 0x220 and len(data) >= 1:
            self._map_scale = data[0]
            if self.map is not None:
                from . import mapsvc
                self.map.set(zoom=mapsvc.ZOOMS[min(data[0], len(mapsvc.ZOOMS) - 1)])
        elif fkt == 0x221 and data and self.map is not None:
            self.map.set(headup=data[0] != 0)
        self._map_vals[fkt] = bytes(data)
        return True

    def _map_status(self, fkt):
        from . import mapsvc
        if fkt in self._map_vals:
            return self._map_vals[fkt]
        if fkt == 0x21f:      # CMC_AvailableScales: u16 posição=0 | u8 0, depois (u16 id | u8 ? | u32 valor)..., terminado por id 0xFFFF
            b = _st.pack('>HB', 0, 0)
            for i, m in enumerate(mapsvc.SCALES_M):
                b += _st.pack('>HBI', i, 0, m)
            return b + _st.pack('>HBI', 0xFFFF, 0, 0)
        if fkt == 0x220:      # CMC_MapScale: u8 | u32
            i = self._map_scale
            return _st.pack('>BI', i, mapsvc.SCALES_M[min(i, len(mapsvc.SCALES_M) - 1)])
        if fkt == 0x21e:      # CMC_MapScaleLengthInPixel: u8 | u32
            return _st.pack('>BI', self._map_scale, 100)
        return self.MAPCTL.get(fkt)

    def range_km(self):
        """Autonomia (km) = combustível do CAN / consumo médio. Sem média ainda (logo após ligar), usa o consumo instantâneo; piso de 4 l/100 km como o painel (idemu/cluster.py)."""
        cons = self.avg_cons if self.avg_cons >= 0.1 else self._sig('fuel_consumption', 7.5)
        return int(max(0.0, self._sig('fuel_level')) / max(4.0, cons or 7.5) * 100.0)

    def _trip(self):
        """(início epoch, hodômetro no início) da viagem; fixado na primeira consulta com o CAN ligado (cada boot do ambiente é uma viagem nova)."""
        import time
        if self.trip_start is None and self.can is not None:
            self.trip_start, self.trip_odo = time.time(), self._sig('odometer')
        return self.trip_start, self.trip_odo

    def _kombi_status(self, fkt):
        """Computador de bordo do Kombi (0xE0/0). Layouts lidos dos tratadores `Status` (vtable[8]) e dos getters chamados por CDevCarOnBoardComputer (0xfea29c)
        e CDevCarTripComputer (0xfec880, 0xfecac4) no HmiMain3D 2720 (docs/V850.md, "Autonomia e computador de viagem")."""
        import os, time
        if '%x' % fkt in os.environ.get('IDEMU_KOMBI_SKIP', '').split(','):        # depuração: deixa esta propriedade no padrão de zeros (IDEMU_KOMBI_SKIP=510,511)
            return None
        if fkt == 0x509:      # CBordcomputerAverage: u16 | u16 B | u16 C | u16 D | u16 E (<= 0xFFF) | u8<=3 | u8<=7. B/D = velocidade/consumo médios do computador de bordo,
                              # C/E = os da viagem (tile "Meu Veículo"), em 0,1 km/h e 0,1 l/100 km
            spd = max(0, min(4095, int(round(self.avg_speed * 10))))
            con = max(0, min(4095, int(round(self.avg_cons * 10))))
            return _st.pack('>HHHHHBB', 0, spd, spd, con, con, 1, 1)
        if fkt == 0x504:      # CKombiExternalDisplay: u16 | u16<=0xFFF autonomia (km) | u16<=0xFFF | u8<=3. É desta que vem a autonomia mostrada no "Computador de bordo"
                              # (CDevCarOnBoardComputer 0xfea520: <= 0xFA0 válida, 0xFFD inválida); o padrão de zeros mostrava "0 km". O 3º campo (<= 0x1A0) e o u8 (0/1) são lidos
                              # por outro dispositivo (0xf35608, semântica desconhecida) e continuam 0 como no padrão
            return _st.pack('>HHHB', 0, max(0, min(0xFA0, self.range_km())), 0, 0)
        if fkt == 0x512:      # CRangeTankStatus: u16 | u8<=3 | u8 | u8 | u8 | u8<=3 estado | u16<=0xFFF autonomia (km). O HMI só lê os dois últimos: estado 0/1 (2 e 3 descartam o
                              # Status inteiro) e autonomia (0xFFF = inválida, mantém a anterior). Os bytes 3..5 não são lidos por ninguém; vai o tanque em litros no 3º por completude
            tank = max(0, min(255, int(round(self._sig('fuel_level')))))
            return _st.pack('>HBBBBBH', 0, 0, tank, 0, 0, 0, max(0, min(0xFFE, self.range_km())))
        if fkt in (0x510, 0x511):
            t0, odo0 = self._trip()
            if t0 is None:
                return None
            if fkt == 0x510:  # CBordcomputerTravelStart: u16 | u16 ano (<= 3000) | u8 dia (<= 31) | u8 hora (<= 23) | u8 minuto (<= 59) | u8 mês (<= 12); fora disso = inválido
                t = time.localtime(t0)
                return _st.pack('>HHBBBB', 0, t.tm_year, t.tm_mday, t.tm_hour, t.tm_min, t.tm_mon)
            # CBordcomputerTravelData: u16 | u16 horas de viagem (< 2400) | u8 minutos (<= 59) | u16 distância (km, <= 0xFFFC) | s16 (não lido)
            el = max(0, int(time.time() - t0))
            dist = max(0, min(0xFFFC, int(self._sig('odometer') - odo0)))
            return _st.pack('>HHBHh', 0, min(2399, el // 3600), el // 60 % 60, dist, 0)
        return None

    # Check Control: alerta do cluster virtual (cluster.warnings) -> (id, {idioma: (título, detalhe)}). Os ids são do IDEmu, não os da BMW.
    CC_TEXT = {
        'belt_driver': (0x7001, {'pt': ('Cinto do motorista', 'Coloque o cinto de segurança.'), 'en': ("Driver's seat belt", 'Fasten the seat belt.')}),
        'belt_passenger': (0x7002, {'pt': ('Cinto do passageiro', 'Coloque o cinto de segurança.'), 'en': ('Passenger seat belt', 'Fasten the seat belt.')}),
        'parking_brake': (0x7003, {'pt': ('Freio de estacionamento', 'Solte o freio de estacionamento antes de dirigir.'), 'en': ('Parking brake', 'Release the parking brake before driving.')}),
        'door': (0x7004, {'pt': ('Porta aberta', 'Feche todas as portas.'), 'en': ('Door open', 'Close all doors.')}),
        'trunk': (0x7005, {'pt': ('Porta-malas aberto', 'Feche o porta-malas.'), 'en': ('Trunk open', 'Close the trunk.')}),
        'hood': (0x7006, {'pt': ('Capô aberto', 'Pare e feche o capô.'), 'en': ('Hood open', 'Stop and close the hood.')}),
        'coolant_hot': (0x7007, {'pt': ('Motor superaquecido', 'Pare com segurança e desligue o motor. Deixe esfriar.'), 'en': ('Engine overheating', 'Stop safely, switch off the engine and let it cool down.')}),
        'fuel_low': (0x7008, {'pt': ('Reserva de combustível', 'Abasteça em breve.'), 'en': ('Fuel reserve', 'Refuel soon.')}),
        'tire_low': (0x7009, {'pt': ('Pressão dos pneus baixa', 'Verifique e corrija a pressão dos pneus.'), 'en': ('Low tyre pressure', 'Check and correct the tyre pressure.')}),
    }
    # Serviços (CBS): id (1 e 2 acendem o motor e o freio dianteiro no carro 3D), nome, intervalo em km (None = só data), mês do vencimento (0 = só km), dica
    CBS = ((1, {'pt': 'Óleo do motor', 'en': 'Engine oil'}, 15000, 6, {'pt': 'Próxima troca de óleo do motor.', 'en': 'Next engine oil change.'}),
           (2, {'pt': 'Freio dianteiro', 'en': 'Front brakes'}, 40000, 0, {'pt': 'Próxima troca das pastilhas dianteiras.', 'en': 'Next front brake pad replacement.'}),
           (3, {'pt': 'Fluido de freio', 'en': 'Brake fluid'}, None, 6, {'pt': 'Próxima troca do fluido de freio.', 'en': 'Next brake fluid change.'}),
           (0x20, {'pt': 'Inspeção veicular', 'en': 'Vehicle inspection'}, None, 10, {'pt': 'Próxima inspeção veicular obrigatória.', 'en': 'Next statutory vehicle inspection.'}))

    def _text(self, d):
        return d['pt' if str(self.lang).startswith('pt') else 'en']

    @staticmethod
    def _mstr(t):
        return b'\x02' + t.encode('utf-8') + b'\0'        # string MOST: 0x02 = UTF-8, terminada em zero

    def _cc_active(self):
        """Alertas ativos que viram mensagem de Check Control: [(id, cor, textos)]; cor 1 = vermelho, 2 = amarelo."""
        if self.can is None:
            return []
        from . import cluster
        v = {}
        for n in cluster.SIGNALS:
            x = self._sig(n, None)
            if x is not None: v[n] = x
        out = []
        for name, level in cluster.warnings(v):
            if level == 'info' or name not in self.CC_TEXT or (name == 'parking_brake' and v.get('vehicle_speed', 0) <= 3): continue
            out.append((self.CC_TEXT[name][0], 1 if level == 'red' else 2, self._text(self.CC_TEXT[name][1])))
        return out

    def _cc_roll(self):
        """CCCRolle (0x204): posX, posY (0, 0 = lista inteira) e registros u16 id | string <= 60 | u8<=2 | u8<=5 cor (1 vermelho, 2 amarelo, 3 OK, 0/5 branco). Sem registros = nenhuma mensagem."""
        return b'\0\0' + b''.join(_st.pack('>H', i) + self._mstr(t[0]) + bytes((0, c)) for i, c, t in self._cc_active())

    def cc_detail(self, ident):
        """CNewCCMessage (0x200) com os detalhes de uma mensagem da lista: posX, posY | u8<=3 (0 = remover) | u16 id | u16 | u8<=5 cor | string <= 100 | string <= 512 |
        u8<=2 tipo (0/1 = A/B abre o aviso na tela, 2 = C só preenche os detalhes) | bool."""
        for i, c, t in self._cc_active():
            if i == ident:
                return b'\0\0\x01' + _st.pack('>HHB', i, 0, c) + self._mstr(t[0]) + self._mstr(t[1]) + b'\x02\0'
        return None

    def _cbs(self):
        """Serviços do carro virtual: [(id, estado, nome, distância, data, ano-2000, mês, dica)]; estado 1 = vencido, 2 = próximo, 3 = OK."""
        odo, now, out = self._sig('odometer'), time.localtime(), []
        for i, name, step, month, hint in self.CBS:
            st, way, date, y = 3, '', '', 0
            if step:
                left = step - int(odo) % step
                way = '%d km' % (left // 100 * 100)
                if left <= 1500: st = 2
            if month:
                y = now.tm_year + (1 if month <= now.tm_mon else 0)
                if (y - now.tm_year) * 12 + month - now.tm_mon <= 1: st = 2
                date = '%02d/%d' % (month, y)
            out.append((i, st, self._text(name), way, date, y - 2000 if y else 0, month, self._text(hint)))
        return out

    def _cbs_list(self):
        """CCBSDataServiceList (0x300): posX, posY e até 33 registros u16 id | u8<=4 estado | string <= 100 nome | string <= 24 distância | string <= 24 data | u8 ano-2000 | u8 mês."""
        return b'\0\0' + b''.join(_st.pack('>HB', i, st) + self._mstr(n) + self._mstr(w) + self._mstr(d) + bytes((y, mo)) for i, st, n, w, d, y, mo, _h in self._cbs())

    def cbs_hint(self, ident):
        """CCBSServiceHint (0x303): posX, posY | u16 id | bool | u16 | u8<=4 estado | string <= 240 dica | string <= 24 distância | string <= 24 data."""
        for i, st, _n, w, d, _y, _m, hint in self._cbs():
            if i == ident:
                return b'\0\0' + _st.pack('>HBHB', i, 0, 0, st) + self._mstr(hint) + self._mstr(w) + self._mstr(d)
        return None

    def status_for(self, fblock, inst, fkt):
        """Bytes do Status de uma propriedade (ou None se ainda não sabemos montar)."""
        if (fblock, inst) in (self.NAV, self.NAVINFO):
            return self._nav_status(fblock, fkt)
        if (fblock, inst) == (0xDA, 1):
            return self._map_status(fkt)
        if (fblock, inst) == self.KOMBI and fkt in (0x504, 0x509, 0x510, 0x511, 0x512):
            data = self._kombi_status(fkt)
            if data is not None:
                return data
        if (fblock, inst) == self.KOMBI and fkt == 0x204:
            return self._cc_roll()
        if (fblock, inst) == self.KOMBI and fkt == 0x300 and self.can is not None:
            return self._cbs_list()
        if (fblock, inst) == self.VEHICLE:
            # Tamanhos confirmados no HMI (/tmp/sizes.json); a SEMÂNTICA dos bytes ainda não foi confirmada na tela.
            if fkt == 0x621:                       # CCarSpeed2: u16 em 0,01 km/h (hipótese)
                return _st.pack('>H', max(0, min(0xFFFF, int(round(self._sig('vehicle_speed') * 100)))))
            if fkt == 0x228:                       # CGearBox: u8 posição (P/R/N/D como no sinal CAN)
                return _st.pack('>B', int(self._sig('gear_position')) & 0xFF)
            if fkt == 0x22c:                       # CReverseGear: u8 0/1
                return _st.pack('>B', 1 if int(self._sig('gear_position')) == 1 else 0)
            if fkt == 0xcc2:                       # CGearIndicator: u8
                return _st.pack('>B', int(self._sig('gear_position')) & 0xFF)
            if fkt == 0x21f:                       # CTerminalStatus: 3 x u8 <= 15. O 1o byte e o estado do terminal que o CDevCarClamp converte (6,7 = desligado; 8,9 = KL R; 10,12 = KL 15; 13 = motor/KL 50;
                                                   # qualquer outro valor deixa o clamp em "desligado" e os itens de "Meu Veiculo" ficam cinzas). Verificado na tela: 12 habilita os 5 itens.
                ts = int(self._sig('terminal_state', 69))
                first = 6 if ts == 0 else 8 if ts <= 65 else 13 if ts >= 85 else 12
                return _st.pack('>BBB', first, 1 if ts >= 69 else 0, 1 if ts >= 85 else 0)
            if fkt == 0x224:                       # CIgnitionKey: u16 | u8<=15 | u8<=15 | u8<=3 | u8<=3 (6 bytes); semantica por hipotese (chave presente)
                k = 1 if self._sig('key_present', 1) else 0
                return _st.pack('>HBBBB', k, k, k, k, k)
            if fkt == 0xc01:                       # CTyresStatus: u8 | u8<=15 | u8 | u8 | u8. CDevCarTpmStatusImpl so considera o RDC ativo se o 3o byte (b2) & 0xfc for um dos codigos
                                                   # 0x20/0x60/0x80/0xa0/0xa8/0xb0/0xb8/0xe0/0xe8 e o 4o (b3) != 0xff (senao o painel mostra "Controle da pressao dos pneus inoperante").
                return bytes((0, 0, 0xa0, 0x80, 0))   # semantica de 0xa0 por hipotese (RDC ativo); o temporizador de 'sem dados' do TPM e neutralizado no guest (src/shim/hook.c)
            if fkt == 0xc18:                       # CTyreState: 12 bytes: 9 x u8, enum, u16. O 1o byte alimenta CDevCarTpmStatusImpl::updateStatus (0xd98d5c):
                                                   # 0xfd -> estado interno 1, 0xfe -> 2 (os unicos que o gate de CDevCarTpmMeasurementsImpl (0xd9a9b4 via IDevCarTpmStatus slot 0x1c) aceita; <=0x64 e 0xff -> 0 e as pressoes viram 0xfffe).
                return bytes((0xfd,)) + bytes(11)
            if fkt == 0xc09:                       # CTyreTemperature: 4 x u16 (decoder 0x2464600); raw = graus C + 40 (raw 0 mostra -40 C na tela)
                t = int(round(self._sig('outside_temp') or 20)) + 15    # sem sensor de pneu no CAN virtual: ambiente + 15 C de aquecimento
                return _st.pack('>HHHH', *(max(0, min(0xFFFF, t + 40)),) * 4)
            if fkt == 0xcfa:                       # CTargetTyrePressure: 4 x u16, bar*10 (getTargetTyrePressure 0xd9a43c multiplica por 0,1); so a tela ERFS usa
                return _st.pack('>HHHH', 24, 24, 24, 24)
            if fkt == 0xc02:                       # CTyrePressure: 4 x u16 (FL, FR, RL, RR) raw = bar*10 (o iDrive 6 mostra raw/10 'bar' no teste: 24 -> 2.4)
                v = [max(0, min(0xFFFF, int(round(self._sig(n) * 10)))) for n in
                     ('tire_pressure_fl', 'tire_pressure_fr', 'tire_pressure_rl', 'tire_pressure_rr')]
                return _st.pack('>HHHH', *v)
        if (fblock, inst) == self.POWER and fkt == 0xc10:   # CSyncMarker: 4 bytes; bit 4 do 4o byte = "chave no carro" (CDevApplicationAvailability::onSyncMarkerStatus -> bKeyInCar)
            return bytes((0, 0, 0, 0x10 if self._sig('key_present', 1) else 0))
        if (fblock, inst) == self.POWER and fkt in (0x430, 0x434):
            # 0x430 = estado de energia (u8<=16: 3 = PM_fullon_useron) e CPowerStateDetailed (u8: 0x64 -> PMD_Entertainmentmode_useron, logo 0x63 = PMD_Fullon_useron). Sem isso o HMI acha PM_alloff /
            # PMD_Sleepmode_Alloff (log "CDevCarPowerMode::onPxyPowerState ... PM_alloff") e os estados de menu que exigem terminal ligado ficam cinzas.
            on = int(self._sig('terminal_state', 69)) != 0
            return bytes((3 if on else 0,)) if fkt == 0x430 else bytes((0x63 if on else 0,))
        if (fblock, inst) == self.BLUETOOTH:
            # Layouts dos decodificadores (vtable[6] de CPxyBluetooth::C…): 0x200 CBluetoothEnable = u8 bool (log "Bluetooth enabled"); 0xC0B CBTServiceUnavailable e
            # 0xC0D CBluetoothServiceActivationState = 2 x u8 (log "All available" / "New bits: 0x0000"). Com isso aparecem "Últimas chamadas" e "Discar número" em
            # Comunicação e abrem as telas de telefone e de pareamento. Não há rádio Bluetooth: nenhum telefone conecta de verdade.
            return {0x200: b'\x01', 0xC0B: b'\x00\x00', 0xC0D: b'\x00\x00'}.get(fkt)
        d = self._defaults().get('%02x:%d:%03x' % (fblock, inst, fkt))
        return bytes.fromhex(d) if d else None

    def _run(self):
        import time
        while not self._stop:
            a = 0.05           # média móvel (constante de ~5 s a 4 Hz)
            self.avg_speed += a * (self._sig('vehicle_speed') - self.avg_speed)
            self.avg_cons += a * (self._sig('fuel_consumption') - self.avg_cons)
            try:
                self.publish_all()       # só manda o que mudou; o limite de 30 msg/s da ponte continua valendo
            except Exception as e:       # um valor fora da faixa não pode matar o thread: velocidade, marcha e autonomia parariam sem aviso
                try: self.bridge.link.log('most-car: %r' % (e,))
                except Exception: pass
            time.sleep(0.25)             # 4 Hz: velocidade e marcha acompanham o CAN virtual sem o atraso de até 1 s

    def publish_all(self):
        """Envia o Status das propriedades assinadas, mas só as que mudaram desde o último envio (o valor inicial vai na própria assinatura)."""
        n = 0
        for (fb, inst), fkts in list(self.bridge.subs.items()):
            for fkt in list(fkts):
                data = self.status_for(fb, inst, fkt)
                if data is not None and self._sent.get((fb, inst, fkt)) != data:
                    self._sent[(fb, inst, fkt)] = data
                    n += self.bridge.publish(fb, fkt, data, inst)
        return n


class MostHudTerminal(object):
    """Stand-in for the instrument cluster's HUD terminal, FBlock 0x82 instance 0 (docs/API.md, "HUD terminal"); registered only with
    IDEMU_HUD_DEVICES=1 (or IDEMU_MOST_DEVICES=all).

    On an F-series car the cluster hosts it and draws what the head unit asks for in the HUD, or in its own display, from elements the
    cluster owns (panel, texts, pictures, bars, polygons), each addressed by a 16-bit handle in the first two bytes of every call. Calls
    are methods sent as StartResultAck (op 6); the cluster answers ResultAck (op 0x0D) or ErrorAck (op 9, `handle code param`). Here:

      * every call is answered CALL_DELAY_S later, in order, with a ResultAck carrying the call's own data (as a 6WB cluster echoes
        227), except: C04 ImageGetSize in the 2-byte form `handle` -> `handle width height` from SIZES, an unknown handle -> ErrorAck
        `handle 06 01` (handle not valid for that function); C04 in the 3-byte form `handle 01` -> Error (op 0x0F) `05`, at once;
        C05 ImageAddBitmap -> `handle id 01` (id = the call's tenth byte);
      * properties (Set 0, Get 1, SetGet 2) keep the last value per function and answer Status (op 0x0C) to the asker and to the
        subscriber; C01 (HUD selection) starts as `5c 78`;
      * `state()` keeps a light model of the calls (CreateInstance names, visibility, texts, bars, bitmap and polygon counts) and the
        last calls with their answers; `scene()` keeps what is needed to draw the terminal (polygons and circles with their colours,
        texts, visibility, bitmaps decoded from RLE32, positions), which the Cluster tab paints (web/cluster.js).

    C01, SIZES, the C04 forms and the 0.25 s answer time are what an F80 M3's cluster (6WA) answered on a real car; other clusters
    differ (a 6WB answers other sizes). The handles and the call formats follow what the factory navigation and open-source HUD
    senders use. How a given cluster draws each call, and where, only the car shows."""
    TARGET = (0x82, 0)
    OP_SET, OP_GET, OP_SETGET, OP_STARTRESULTACK = 0, 1, 2, 6
    OP_ERRORACK, OP_STATUS, OP_RESULTACK, OP_ERROR = 9, 0x0C, 0x0D, 0x0F
    PROPERTY_DEFAULTS = {0xC01: bytes.fromhex('5c78')}
    # C04 sizes (width, height) by handle: h1 the panel, h2-h4 and h9-h10 text areas, h5-h8 the 120 x 72 navigation picture
    SIZES = {1: (250, 89), 2: (250, 27), 3: (68, 25), 4: (31, 22), 5: (120, 72), 6: (120, 72), 7: (120, 72), 8: (120, 72), 9: (184, 17), 10: (184, 17)}
    CALL_DELAY_S = 0.25
    RECENT = 200
    SCENE_ITEMS = 400          # drawn items kept per handle (a polygon or a circle each)
    SCENE_BITMAPS = 2          # bitmaps kept per handle, the newest
    # names of the calls (FktID) for state(); 20E and 219 are named after what they do, 218 and C09 are not known
    NAMES = {0x200: 'CreateInstance', 0x201: 'GetInstanceId', 0x203: 'Reset', 0x204: 'SetVisibility', 0x205: 'GetVisibility', 0x20E: 'SwitchVisibility',
             0x210: 'TextareaSetText', 0x218: 'Unknown218', 0x219: 'LineWidth', 0x21B: 'FillColour', 0x21C: 'FillMode', 0x21D: 'ImageAddPolygon',
             0x220: 'ImageRemoveAllItems', 0x226: 'BargraphType', 0x227: 'PotentiometerSetValue', 0x229: 'BargraphRange',
             0x22B: 'FrameAddItem', 0xC01: 'HUDSelection', 0xC04: 'ImageGetSize', 0xC05: 'ImageAddBitmap', 0xC06: 'ImageMove',
             0xC07: 'AnimationSetGuidingStep', 0xC09: 'C09'}

    def __init__(self, bridge):
        import collections
        self.bridge = bridge
        self.props = dict(self.PROPERTY_DEFAULTS)
        self.elements = {}                 # handle -> {'name','visible','text','bar','bitmaps','polygons'}
        self.drawn = {}                    # handle -> {'items','bitmaps','fill','line','width','mode','pos'}
        self.created = []                  # CreateInstance names in order
        self.counts = {}                   # FktID -> number of calls
        self.recent = collections.deque(maxlen=self.RECENT)
        self._q = None
        self._last_due = 0.0

    def enabled(self):
        """True when 0x82/0 is registered with the guest's `most` (the HMI only talks to a registered terminal)."""
        return self.TARGET in self.bridge.registered

    def status_for(self, fkt):
        return self.props.get(fkt)

    def _el(self, h):
        return self.elements.setdefault(h, {'name': None, 'visible': None, 'text': None, 'bar': None, 'bitmaps': 0, 'polygons': 0})

    def _sc(self, h):
        return self.drawn.setdefault(h, {'items': {}, 'bitmaps': [], 'fill': None, 'line': None, 'width': 1, 'mode': None, 'pos': None})

    @staticmethod
    def _rle32(data, w, hmax):
        """RLE32 pictures: [0x80|n][A B G R] repeats a pixel n times, [n][n pixels] are literals, rows run on, zero padding at the end.
        Returns (RGBA bytes, rows); stops at anything short or at w x hmax pixels."""
        out, i, total = bytearray(), 0, w * hmax
        while i < len(data) and len(out) < total * 4:
            c = data[i]; i += 1
            n = c & 0x7F
            if n == 0:
                break
            if c & 0x80:
                if i + 4 > len(data):
                    break
                a, b, g, r = data[i:i + 4]; i += 4
                out += bytes((r, g, b, a)) * n
            else:
                if i + 4 * n > len(data):
                    break
                for _ in range(n):
                    a, b, g, r = data[i:i + 4]; i += 4
                    out += bytes((r, g, b, a))
        rows = min(hmax, len(out) // (4 * w)) if w else 0
        return bytes(out[:rows * w * 4]), rows

    def _draw(self, f, d):
        """The drawing calls, into the scene; every length is checked, anything short is left out."""
        if len(d) < 2:
            return
        h = int.from_bytes(d[0:2], 'big')
        s16 = lambda b: int.from_bytes(b, 'big', signed=True)
        if f == 0x203:                                                       # Reset: start over
            self.drawn = {}
        elif f in (0x218, 0x219, 0x21B, 0x21C) and len(d) >= 3:              # styles for what follows: line colour (218, a guess), line width, fill colour, fill mode
            self._sc(h)[{0x218: 'line', 0x219: 'width', 0x21B: 'fill', 0x21C: 'mode'}[f]] = d[2]
        elif f == 0x21D and len(d) >= 6 and d[4] in (2, 3) and 1 <= d[5] <= 99 and len(d) >= 6 + 4 * d[5]:
            e, item = self._sc(h), int.from_bytes(d[2:4], 'big')               # `handle item type(2 line, 3 filled) n x1 y1 ... xn yn`
            pts = [[s16(d[6 + 4 * i:8 + 4 * i]), s16(d[8 + 4 * i:10 + 4 * i])] for i in range(d[5])]
            if len(e['items']) < self.SCENE_ITEMS or item in e['items']:
                e['items'][item] = {'kind': 'poly', 'filled': d[4] == 3, 'pts': pts, 'fill': e['fill'], 'line': e['line'], 'width': e['width']}
        elif f in (0x21E, 0xC09) and len(d) >= 19 and d[4] in (2, 3):         # `handle item type cx cy size a0 a1` (angles in tenths of a degree)
            e, item, size = self._sc(h), int.from_bytes(d[2:4], 'big'), s16(d[9:11])
            if len(e['items']) < self.SCENE_ITEMS or item in e['items']:
                e['items'][item] = {'kind': 'circle', 'filled': d[4] == 3, 'cx': s16(d[5:7]), 'cy': s16(d[7:9]),
                                    'r': size if f == 0x21E else size / 2.0,     # 21E takes a radius, C09 a diameter
                                    'a0': int.from_bytes(d[11:15], 'big', signed=True) / 10.0,
                                    'a1': int.from_bytes(d[15:19], 'big', signed=True) / 10.0,
                                    'fill': e['fill'], 'line': e['line'], 'width': e['width']}
        elif f == 0x220:
            e = self._sc(h); e['items'] = {}; e['bitmaps'] = []
        elif f == 0xC05 and len(d) >= 10 and h in self.SIZES:                 # `handle x y ... id RLE32`, decoded at the handle's width
            import base64
            w, hmax = self.SIZES[h]
            rgba, rows = self._rle32(d[10:], w, hmax)
            if rows:
                e = self._sc(h)
                e['bitmaps'] = (e['bitmaps'] + [{'x': s16(d[2:4]), 'y': s16(d[4:6]), 'w': w, 'h': rows, 'id': d[9],
                                                 'rgba': base64.b64encode(rgba).decode('ascii')}])[-self.SCENE_BITMAPS:]
        elif f == 0xC06 and len(d) >= 6:
            self._sc(h)['pos'] = [s16(d[2:4]), s16(d[4:6])]

    def scene(self):
        """What the terminal would show: per handle its size, visibility, text, bar and drawn items."""
        out = {}
        for h in sorted(set(self.elements) | set(self.drawn)):
            e, sc = self.elements.get(h, {}), self.drawn.get(h, {})
            out['%d' % h] = {'size': list(self.SIZES[h]) if h in self.SIZES else None, 'visible': e.get('visible'), 'text': e.get('text'),
                             'bar': e.get('bar'), 'pos': sc.get('pos'), 'items': list(sc.get('items', {}).values()), 'bitmaps': sc.get('bitmaps', [])}
        return {'handles': out, 'c01': self.props.get(0xC01, b'').hex(), 'enabled': self.enabled()}

    @staticmethod
    def _text(enc, raw):
        """210 text: encoding 00 = UTF-16BE ending 00 00, 01 = ISO-8859-15 ending 00."""
        try:
            if enc == 0:
                raw = raw[:len(raw) & ~1]
                return raw.decode('utf-16-be', 'replace').split('\0')[0]
            return raw.decode('iso-8859-15', 'replace').split('\0')[0]
        except Exception:
            return raw.hex()

    def _model(self, m):
        d, f = bytes(m.data), m.func
        h = int.from_bytes(d[0:2], 'big') if len(d) >= 2 else None
        if f == 0x200 and len(d) > 5:
            name = d[5:].split(b'\0')[0].decode('latin-1', 'replace'); self.created.append(name)
            self._el(h)['name'] = name
        elif f == 0x203:
            self.elements.clear()
        elif f == 0x204 and len(d) >= 3:
            self._el(h)['visible'] = d[2]
        elif f == 0x20E and len(d) >= 4:                                     # SwitchVisibility `hide show` (a double buffer's swap)
            self._el(h)['visible'] = 0
            self._el(int.from_bytes(d[2:4], 'big'))['visible'] = 1
        elif f == 0x210 and len(d) >= 3:
            self._el(h)['text'] = self._text(d[2], d[3:])
        elif f == 0x227 and len(d) >= 3:
            self._el(h)['bar'] = int.from_bytes(d[2:6], 'big', signed=True) if len(d) >= 6 else d[2]
        elif f == 0xC05 and h is not None:
            self._el(h)['bitmaps'] += 1
        elif f == 0x21D and h is not None:
            self._el(h)['polygons'] += 1
        elif f == 0x220 and h is not None:
            e = self._el(h); e['bitmaps'] = 0; e['polygons'] = 0

    def _answer(self, m, op, data, delay=0.0):
        """Sends the answer now, or `delay` s after the call through one ordered queue (answers keep the calls' order, as the cluster's do)."""
        msg = MostMessage(m.src, m.dst, m.fblock, m.inst, m.func, op, data)
        if delay <= 0:
            self.bridge.send_most(msg)
            return op, data
        if self._q is None:
            import queue
            self._q = queue.Queue()
            threading.Thread(target=self._sender, name='hud-terminal', daemon=True).start()
        due = max(time.time() + delay, self._last_due); self._last_due = due
        self._q.put((due, msg))
        return op, data

    def _sender(self):
        while True:
            due, msg = self._q.get()
            wait = due - time.time()
            if wait > 0:
                time.sleep(wait)
            try:
                self.bridge.send_most(msg)
            except Exception:
                pass

    def on_message(self, m):
        d = bytes(m.data)
        self.counts[m.func] = self.counts.get(m.func, 0) + 1
        ans = None
        if m.op == self.OP_STARTRESULTACK:
            self._model(m)
            try:
                self._draw(m.func, d)
            except Exception:                                              # a malformed call never stops the answers
                pass
            dl = self.CALL_DELAY_S
            if m.func == 0xC04 and len(d) != 2:
                ans = self._answer(m, self.OP_ERROR, b'\x05')
            elif m.func == 0xC04:
                h = int.from_bytes(d[0:2], 'big')
                if h in self.SIZES:
                    w, hh = self.SIZES[h]; ans = self._answer(m, self.OP_RESULTACK, d[0:2] + _st.pack('>HH', w, hh), dl)
                else:
                    ans = self._answer(m, self.OP_ERRORACK, d[0:2] + b'\x06\x01', dl)
            elif m.func == 0xC05 and len(d) >= 10:
                ans = self._answer(m, self.OP_RESULTACK, d[0:2] + d[9:10] + b'\x01', dl)
            else:
                ans = self._answer(m, self.OP_RESULTACK, d, dl)
        elif m.op in (self.OP_SET, self.OP_SETGET):
            self.props[m.func] = d
            ans = self._answer(m, self.OP_STATUS, d)
            dev = self.bridge.subs.get(self.TARGET, {}).get(m.func)
            if dev is not None and dev != m.src:
                self.bridge.publish(m.fblock, m.func, d, m.inst)
        elif m.op == self.OP_GET and m.func in self.props:
            ans = self._answer(m, self.OP_STATUS, self.props[m.func])
        self.recent.append({'t': round(time.time(), 3), 'src': m.src, 'func': m.func, 'name': self.NAMES.get(m.func), 'op': m.op, 'data': d.hex(),
                            'answer_op': ans[0] if ans else None, 'answer': ans[1].hex() if ans else None})

    def state(self, n=50):
        return {'fblock': self.TARGET[0], 'inst': self.TARGET[1], 'enabled': self.enabled(),
                'calls': {'%03x' % k: v for k, v in sorted(self.counts.items())},
                'properties': {'%03x' % k: v.hex() for k, v in sorted(self.props.items())}, 'created': list(self.created),
                'elements': {'%04x' % k: v for k, v in sorted(self.elements.items())},
                'subscriptions': sorted('%03x' % f for f in self.bridge.subs.get(self.TARGET, {})),
                'recent': list(self.recent)[-max(1, min(int(n), self.RECENT)):], 'scene': self.scene()}
