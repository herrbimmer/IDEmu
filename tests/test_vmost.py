"""IPU virtual da Entry Evo (idemu/vmost.py): quadros IMC, registro central, controlador iDrive e propriedades, sem guest."""
import os, struct, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu import vmost, most


class Capture(vmost.VmostIpu):
    def __init__(self, tmp):
        vmost.VmostIpu.__init__(self, {}, os.path.join(tmp, 'ipu.log'))
        self.sent = []
    def send(self, name, typ, payload=b''):
        self.sent.append((name, typ, payload)); return True


def mm(addr, fb, inst, func, op, data=b''):
    return vmost.Msg(addr, fb, inst, func, op, data)


class FrameTest(unittest.TestCase):
    def test_msg_roundtrip(self):
        m = mm(0x0101, 0xE5, 0x01, 0xC30, vmost.OP_SET, bytes.fromhex('1d01010000007fff1e'))
        b = m.pack()
        self.assertEqual(b[-8:], bytes.fromhex('0101e5010c300000'))
        u = vmost.Msg.unpack(b)
        self.assertEqual((u.addr, u.fblock, u.inst, u.func, u.op, u.data), (m.addr, m.fblock, m.inst, m.func, m.op, m.data))

    def test_frame_header(self):
        f = vmost.frame(9, b'\x01')
        self.assertEqual(struct.unpack('<I', f[:4])[0], vmost.MAGIC)
        self.assertEqual(struct.unpack('>II', f[4:12]), (0x67000001, 9))


class IpuTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.ipu = Capture(self.tmp.name)
    def tearDown(self):
        self.ipu.close(); self.tmp.cleanup()

    def msgs(self):
        return [vmost.Msg.unpack(p) for _, t, p in self.ipu.sent if t == 2]

    def test_configuration_ok_on_first_frame(self):
        self.ipu.on_frame('ctrl', 7, b'\x05\x00')
        types = [(t, p) for _, t, p in self.ipu.sent]
        self.assertIn((0, b'\x01\x00'), types)
        self.assertIn((9, b'\x01'), types)

    def test_central_registry(self):
        self.ipu.greeted = True
        self.ipu.on_frame('ctrl', 7, b'\x52\x00')            # sombra do guest: anunciada
        self.ipu.on_frame('ctrl', 7, b'\xf1\x2a')            # de fornecedor: não
        self.ipu.on_frame('ctrl', 2, mm(0xFFFF, 0x02, 0x00, 0xA01, vmost.OP_GET).pack())
        r = self.msgs()[-1]
        self.assertEqual((r.fblock, r.func, r.op), (0x02, 0xA01, vmost.OP_STATUS))
        entries = {(r.data[i + 2], r.data[i + 3]) for i in range(0, len(r.data), 4)}
        for d in vmost.VmostIpu.CAR + ((0x52, 0x00),): self.assertIn(d, entries)
        self.assertNotIn((0xF1, 0x2A), entries)

    def test_ipu_properties_win_over_mostcar(self):
        self.ipu.attach_car(most.MostCar(self.ipu))
        self.assertEqual(self.ipu.car.status_for(0xD1, 0x02, 0x432), b'\x01')      # UserMonitorControl: tela ligada
        self.assertEqual(self.ipu.car.status_for(0xD1, 0x02, 0x430), b'\x03')      # PM_fullon_useron (do MostCar)
        self.assertEqual(self.ipu.status_for(0x6F, 0x01, 0x100)[7], 2)            # StatusPicture = 2

    def test_set_updates_property(self):
        self.ipu.greeted = True
        self.ipu.on_frame('ctrl', 2, mm(0xFFFF, 0xD1, 0x02, 1, vmost.OP_SET, bytes.fromhex('01ffff0432')).pack())
        self.ipu.on_frame('ctrl', 2, mm(0x0101, 0xD1, 0x02, 0x432, vmost.OP_SET, b'\x00').pack())
        self.assertEqual(self.ipu.props[(0xD1, 0x02, 0x432)], b'\x00')
        self.assertEqual(self.msgs()[-1].data, b'\x00')

    def test_controller_handshake_and_layouts(self):
        z = self.ipu.zbe; self.ipu.greeted = True
        self.ipu.on_frame('ctrl', 2, mm(0xFFFF, 0xE5, 0x01, 1, vmost.OP_SET, bytes.fromhex('01ffff0c10')).pack())
        self.ipu.on_frame('ctrl', 2, mm(0x0101, 0xE5, 0x01, 0xC30, vmost.OP_SET, bytes.fromhex('1d01040000007fff1e')).pack())
        out = self.msgs()
        ack = [m for m in out if m.func == 0xC30][-1]
        self.assertEqual(ack.data, bytes.fromhex('011d0400'))
        ref = out[-1]
        self.assertEqual((ref.func, len(ref.data), ref.data[:2], ref.data[3:5], ref.data[5]), (0xC10, 7, b'\x01\x1d', b'\x7f\xff', 0x1e))
        z.rotate(2)
        last = self.msgs()[-1]
        self.assertEqual(struct.unpack('>H', last.data[3:5])[0], 0x8001)
        z.key(2, True)
        self.assertEqual(self.msgs()[-1].data[3:], bytes((1, 0, 0, 2)))           # BACK apertado
        z.key(8, True)
        self.assertEqual(self.msgs()[-1].data[5:], bytes((0x1e, 1)))              # aperto do controlador


if __name__ == '__main__':
    unittest.main()
