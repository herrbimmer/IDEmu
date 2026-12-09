"""Entry Evo: partes que não precisam do firmware (DLT, codificação por partida, arquivos do guest, cpio, APN)."""
import gzip, os, struct, sys, tempfile, unittest, zlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu import entryevo, dlt, apn


def dlt_msg(apid, ctid, level, *strings):
    """Mensagem DLT verbosa com ECU e carimbo de tempo (como o dlt-daemon manda pela porta 3490)."""
    pay = b''
    for s in strings:
        d = s.encode() + b'\0'; pay += struct.pack('<IH', 0x200, len(d)) + d
    pay += struct.pack('<Ii', 0x23, -5)                          # SINT de 32 bits (TYLE 3)
    ext = bytes([(level << 4) | 1, len(strings) + 1]) + apid.ljust(4, '\0').encode() + ctid.ljust(4, '\0').encode()
    body = b'EEvA' + struct.pack('>I', 12345) + ext + pay
    return bytes([0x20 | 1 | 4 | 16, 7]) + struct.pack('>H', 4 + len(body)) + body


class DltTest(unittest.TestCase):
    def test_parse_verbose(self):
        m = dlt_msg('HMI', 'ebab', 4, 'mainProcess.run()')
        out, used = dlt.parse(m + m[:5])                            # a segunda, incompleta, fica para depois
        self.assertEqual(used, len(m))
        self.assertEqual(out, [('EEvA', 'HMI', 'ebab', 'info', 1.2345, 'mainProcess.run() -5')])

    def test_control_messages_skipped(self):
        m = bytearray(dlt_msg('DA1', 'DC1', 4, 'x')); m[12] = (3 << 1) | 1     # MSIN (depois de cabeçalho, ECU e tempo): MSTP 3 = controle
        self.assertEqual(dlt.parse(bytes(m))[0], [])


class CodingTest(unittest.TestCase):
    def test_blocks_from_base_and_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = entryevo.OUT; entryevo.OUT = tmp
            try:
                base = os.path.join(tmp, 'coding-mini', 'Rueko'); os.makedirs(base)
                open(os.path.join(base, 'HMI'), 'wb').write(b'\x11' * 4)
                env = {'id': 'e', 'brand': 'mini', 'chassis': 'F54', 'coding': {'display': '8_8_1280x480', 'hmi_version': 'id5_plus_plus', 'navi': 'ece'}}
                blocks, n, changed, warn = entryevo.coding_blocks(env, 'mini')
            finally:
                entryevo.OUT = old
        self.assertEqual(len(blocks), len(entryevo.BLOCKS))
        self.assertEqual(blocks['HMI'][1:4], b'\x11\x11\x11')        # bytes da base que o perfil não toca
        self.assertGreaterEqual(len(blocks['HMI']), 4)
        self.assertGreater(n, 10)
        self.assertGreater(len(blocks['KOMBI']), 0)


    def test_touch_coded_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = entryevo.OUT; entryevo.OUT = tmp
            try:
                env = {'id': 'e', 'chassis': 'F54', 'coding': {'display': '8_8_1280x480'}}
                on = entryevo.coding_blocks(env, 'mini')[0]
                env['coding']['touch'] = False
                off = entryevo.coding_blocks(env, 'mini')[0]
            finally:
                entryevo.OUT = old
        self.assertNotEqual(on['DISPLAY_PIP_CONFIG'], off['DISPLAY_PIP_CONFIG'])     # CID_TOUCH (bloco 0x3005)
        self.assertNotEqual(on['TOUCH_COMMAND'], off['TOUCH_COMMAND'])               # CID_HMI_TOUCH (bloco 0x300b)


class GuestTest(unittest.TestCase):
    def test_guest_file_layout(self):
        files = {rel: mode for rel, mode, _ in entryevo.guest_files()}
        self.assertIn('usr/local/bin/imcrelay', files)
        self.assertIn('usr/local/bin/idemu-hmi.sh', files)
        self.assertIn('etc/systemd/system/idemu-wl.service', files)
        self.assertIn('etc/idemu/idemu-dlt.conf', files)
        self.assertIn('opt/idemu/libpclhook.so', files)
        self.assertIn('opt/idemu/gl/libGLESv2.so.2', files)
        self.assertNotIn('usr/local/bin/init', files)
        self.assertEqual(files['usr/local/bin/idemu-hmi.sh'] & 0o777, 0o755)

    def test_run_overlay_is_gzip_cpio(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = entryevo.OUT; entryevo.OUT = tmp
            try: ov, info = entryevo.run_overlay({'id': 'e', 'chassis': 'F54', 'coding': {'display': '8_8_1280x480'}}, 'mini')
            finally: entryevo.OUT = old
        raw = gzip.decompress(ov)
        self.assertTrue(raw.startswith(b'070701'))
        for name in (b'idemu/opt/idemu/pcl/0/coding/HMI\0', b'idemu/opt/idemu/pcl/0/CSM4/OperationMode\0', b'idemu/etc/idemu/env\0', b'TRAILER!!!\0'):
            self.assertIn(name, raw)
        self.assertIn(b'IDEMU_DISPLAY=8_8_1280x480', raw)

    def test_required_packages(self):
        ids = [p['id'] for p in entryevo.required_packages('bmw')]
        self.assertEqual(ids, ['00003bb8', '00003bbf', '00003bc0', '00003bc2', '00003bbd'])


class ApnTest(unittest.TestCase):
    def rec(self, idx, typ, name, data=b'', mode=0o100644, flags=0x10, link=0):
        n = name.encode() + b'\0'; h = bytearray(96)
        struct.pack_into('<HBBHH', h, 0, idx, flags, typ, len(n), link)
        struct.pack_into('<II', h, 12, 0 if link else len(data), len(data)); struct.pack_into('<H', h, 68, mode)
        if typ == 0x21: struct.pack_into('<I', h, 8, len(data))
        return bytes(h) + n + data

    def test_extract(self):
        z = zlib.compress(b'hello world')
        body = (self.rec(0, 0x21, '/tmp/rootfs', b'dev0') + self.rec(1, 0x41, '/tmp/rootfs/etc', mode=0o40755)
                + self.rec(2, 0x12, '/tmp/rootfs/etc/a.txt', z, mode=0o100755)
                + self.rec(3, 0x11, '/tmp/rootfs/etc/l', b'a.txt\0', mode=0o120777, link=6))
        blob = b'junk' + apn.MAGIC + b'\0' * (0x40 - len(apn.MAGIC)) + body
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, 'swfl.bin'); open(p, 'wb').write(blob); out = os.path.join(tmp, 'root')
            n = apn.extract(p, out)
            self.assertEqual(n, 2)
            self.assertEqual(open(os.path.join(out, 'etc/a.txt'), 'rb').read(), b'hello world')
            self.assertEqual(os.readlink(os.path.join(out, 'etc/l')), 'a.txt')
            self.assertTrue(os.stat(os.path.join(out, 'etc/a.txt')).st_mode & 0o100)


if __name__ == '__main__':
    unittest.main()
