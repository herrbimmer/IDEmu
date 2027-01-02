"""iDrive 8 no Linux: RAM do guest em memfd, devolução do initramfs e escolhas do port (docs/LINUX.md)."""
import os, subprocess, sys, tempfile, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu import mgu
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from isolated_run import setUpModule, tearDownModule  # noqa: E402,F401

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ChoicesTest(unittest.TestCase):
    def test_tcg_and_system_gl(self):
        with mock.patch.dict(os.environ), mock.patch.object(mgu, 'IS_LINUX', True):
            for k in ('IDEMU_MGU_CPU', 'IDEMU_ANGLE'): os.environ.pop(k, None)
            self.assertEqual(mgu.accel_args(), (['-accel', 'tcg,thread=multi', '-cpu', 'cortex-a76'], 'tcg'))
            self.assertEqual(mgu.find_angle(), 'system')
            os.environ['IDEMU_ANGLE'] = '/usr/lib/chromium'
            self.assertEqual(mgu.find_angle(), '/usr/lib/chromium')


class RetainedTest(unittest.TestCase):
    INITRD = 2522 << 20

    def line(self, kb): return ['outra linha', 'IDEMU-MEM MemTotal:       %d kB' % kb]

    def test_only_when_the_guest_kept_it_reserved(self):
        self.assertIsNone(mgu.initrd_retained(['== coding applied 3845'], self.INITRD))
        self.assertTrue(mgu.initrd_retained(self.line(9759604), self.INITRD))             # medido com retain_initrd
        self.assertFalse(mgu.initrd_retained(self.line((mgu.MB - 250) << 10), self.INITRD))   # o kernel devolveu a área: apagar corromperia o guest


@unittest.skipUnless(sys.platform.startswith('linux'), 'memfd só existe no Linux')
class LinuxRamTest(unittest.TestCase):
    def test_sparse_shared_and_initrd_is_returned(self):
        r = mgu.LinuxRam(mgu.MB << 20)
        try:
            self.assertLess(r.resident_mb(), 2)                                            # 12 GiB só no papel
            a = 1 << 30; r.m[a - 4096:a] = b'A' * 4096
            r.m[a:a + (8 << 20)] = b'B' * (8 << 20); r.m[a + (8 << 20):a + (8 << 20) + 4096] = b'C' * 4096
            with open(r.path, 'rb') as f: f.seek(a); self.assertEqual(f.read(4), b'BBBB')  # é assim que o QEMU e o mguhost a abrem
            r.initrd = (a, 8 << 20)
            self.assertEqual(r.drop_initrd(), 8)
            self.assertEqual(r.m[a:a + 4], b'\0' * 4)
            self.assertEqual((r.m[a - 1:a], r.m[a + (8 << 20):a + (8 << 20) + 1]), (b'A', b'C'))   # os vizinhos ficam intactos
            self.assertEqual(r.drop_initrd(), 0)
        finally: r.close(); r.close()

    def test_prepare_ram(self):
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(t + '/guest')
            for f in mgu.GUEST_FILES: open(t + '/guest/' + f, 'wb').write(b'x')
            open(t + '/base.cpio', 'wb').write(b'c' * 1000)
            with mock.patch.object(mgu, 'OUT', t): r = mgu._prepare_ram(t + '/boot.dtb')
            try:
                off, n = r.initrd
                self.assertEqual(off, mgu.INITRD_AT - mgu.GUEST_BASE); self.assertGreater(n, 1000)
                self.assertEqual(r.m[off:off + 4], b'cccc')
            finally: r.close()


@unittest.skipUnless(sys.platform.startswith('linux'), 'script do Linux')
class ScriptTest(unittest.TestCase):
    def test_same_guest_parts_as_macos(self):
        mac = open(HERE + '/src/mgu22/build.sh').read(); lin = open(HERE + '/src/mgu22/build-linux.sh').read()
        for f in mgu.GUEST_FILES:
            if f != 'coding.tab': self.assertIn(f, mac); self.assertIn(f, lin)
        for s in (HERE + '/src/mgu22/build-linux.sh', HERE + '/linux/build-linux.sh', HERE + '/linux/IDEmu.sh'):
            self.assertEqual(subprocess.run(['bash', '-n', s]).returncode, 0)


if __name__ == '__main__': unittest.main()
