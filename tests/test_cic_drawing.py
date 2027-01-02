"""CIC: switching the images between hardware (emulated Carmine) and software drawing, without BMW firmware."""
import importlib.util, os, struct, sys, tempfile, unittest
from unittest import mock
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'cic'))
import hmiinput as h


def cicrun():
    spec = importlib.util.spec_from_file_location('cicrun_test', os.path.join(ROOT, 'tools', 'cic', 'run.py'))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def ifs(body):
    """header with start and end of the imagefs, the imagefs and its checksum"""
    body += bytes(-len(body) % 4); acc = sum(struct.unpack('<%dI' % (len(body) // 4), body))
    return struct.pack('<9I', 0, 0, 0, 0, 0, 0, 0, 64 + len(body) + 4, 64).ljust(64, b'\0') + body + struct.pack('<I', -acc & 0xffffffff) + b'padding'


class IfsModeTest(unittest.TestCase):
    def test_switch_both_ways(self):
        run = cicrun(); orig, soft = (ifs(b'head' + run.DRAW_CTX[i] + b'mid' + run.DRAW_CORE[i] + b'tail') for i in (0, 1))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'ifs.bin')
            with open(p, 'wb') as f: f.write(orig)
            with mock.patch.dict(os.environ, {'CIC_SWDRAW': '1'}):
                self.assertTrue(run.patch_ifs_file(p)); self.assertFalse(run.patch_ifs_file(p))
                with open(p, 'rb') as f: self.assertEqual(f.read(), soft)
            with mock.patch.dict(os.environ, {'CIC_SWDRAW': '0'}):
                self.assertTrue(run.patch_ifs_file(p))
            with open(p, 'rb') as f: self.assertEqual(f.read(), orig)

    def test_unknown_driver_is_an_error(self):
        run = cicrun()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'ifs.bin')
            with open(p, 'wb') as f: f.write(b'nothing here')
            self.assertRaises(AssertionError, run.patch_ifs_file, p)


class HmiDrawingTest(unittest.TestCase):
    BASE = 0x08ac0000

    def image(self):
        b = bytearray(h.ANCHOR_VA - self.BASE + len(h.ANCHOR))
        b[h.ANCHOR_VA - self.BASE:] = h.ANCHOR
        a = h.ANIM_VA - self.BASE; b[a:a + 6] = bytes.fromhex('1ee1122f111f')
        for va, pat in h.ALPHA_PASS.items(): b[va - self.BASE:va - self.BASE + 4] = bytes.fromhex(pat % 6)
        return bytes(b)

    def test_hardware_keeps_the_original_blending(self):
        with mock.patch.dict(os.environ, {'CIC_FPS': '30'}):
            self.assertEqual(h.patch_drawing(self.image(), False), self.image())

    def test_software_and_back(self):
        o = self.image()
        with mock.patch.dict(os.environ, {'CIC_FPS': '60'}):
            sw = h.patch_drawing(o, True)
        self.assertEqual(sw[h.ANIM_VA - self.BASE], 15)
        for va, pat in h.ALPHA_PASS.items(): self.assertEqual(sw[va - self.BASE:va - self.BASE + 4].hex(), pat % 1)
        with mock.patch.dict(os.environ, {'CIC_FPS': '30'}):
            self.assertEqual(h.patch_drawing(sw, False), o)

    def test_default_is_the_pace_of_the_car(self):
        with mock.patch.dict(os.environ):
            os.environ.pop('CIC_FPS', None); self.assertEqual(h.patch_drawing(self.image(), False), self.image())

    def test_only_30_and_60(self):
        for v, want in (('', 30), ('30', 30), ('60', 15), (' 60 ', 15), ('0', 30), ('1000', 30), ('x', 30)):
            with mock.patch.dict(os.environ, {'CIC_FPS': v}): self.assertEqual(h.anim_ms(), want)

    def test_other_code_is_left_alone(self):
        self.assertEqual(h.patch_drawing(b'abc' * 100, True), b'abc' * 100)


if __name__ == '__main__':
    unittest.main()
