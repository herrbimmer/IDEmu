"""MOST High to the virtual V850 (docs/V850.md): the `most` copy with the channel-25 bridge open (idemu/builder.py
patch_most_bridge), the io-ipc configuration, and a big call crossing the bridge whole."""
import glob, os, struct, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from idemu import builder, most

SIG = builder.MOST_BRIDGE_CFG
CFG = """# io-ipc Omap 5 configuration
[default]
prio=20
max_msg_size=500
max_txq_size=256
[lchannels]
tchannel=t_index=0,filename=ioipc-spi-omap543x.so
lchannel=index=25,t_index=0
"""


class PatchTest(unittest.TestCase):
    def test_only_the_limit_changes(self):
        blob = b'\x11' * 64 + SIG + b'\x22' * 64
        out = builder.patch_most_bridge(blob)
        self.assertEqual(len(out), len(blob))
        diff = [i for i in range(len(blob)) if blob[i] != out[i]]
        self.assertEqual(diff, [64 + 8, 64 + 9])                      # fe 00 -> 01 08 (mov r0,#0xfe -> mov r0,#0x10000)
        self.assertEqual(out[64 + 8:64 + 12], bytes.fromhex('0108a0e3'))

    def test_other_binary_refused(self):
        with self.assertRaises(builder.BuildError): builder.patch_most_bridge(b'\0' * 256)
        with self.assertRaises(builder.BuildError): builder.patch_most_bridge(SIG + SIG)

    def test_swfl_binary_if_present(self):
        root = os.path.join(os.path.dirname(HERE), 'environments')
        found = glob.glob(os.path.join(root, '*', 'system_files', 'os', 'fs', 'sda0', 'repository', 'istep', 'opt', 'sys', 'bin', 'most'))
        if not found: self.skipTest('no extracted SWFL here')
        b = open(found[0], 'rb').read()
        i = b.find(SIG)
        self.assertGreater(i, 0)
        self.assertEqual(builder.patch_most_bridge(b)[i + 8:i + 12], builder.MOST_BRIDGE_MAX)

    def test_ioipc_cfg(self):
        on, off = builder.ioipc_cfg(CFG, True), builder.ioipc_cfg(CFG, False)
        self.assertIn('max_msg_size=%d\n' % builder.IOIPC_MAX_MSG, on)
        self.assertIn('max_msg_size=500\n', off)
        for t in (on, off): self.assertIn('tchannel=t_index=0,filename=ioipc-idemu.so,subopts="idemu=1"\n', t)
        with self.assertRaises(builder.BuildError): builder.ioipc_cfg(CFG.replace('tchannel', 'xchannel'), True)


def bridge_msg(m, client=1):
    """informationProcessMessage (id 0x8001) as the guest's `most` writes it on channel 25: 20-byte header, client id, MessageType."""
    p = struct.pack('<I', client) + m.pack()
    h = bytes((1, 0)) + struct.pack('<H', 0x4f1) + bytes((4, 5)) + struct.pack('<HH', 0x8001, len(p)) + b'\0' * 6 + struct.pack('<H', 0xffff) + b'\0' * 2
    return h + p


class BigCallTest(unittest.TestCase):
    def test_big_call_reaches_on_most_whole(self):
        class Link(object):
            def log(self, *a): pass
            def send(self, chan, frame): pass
        b = most.MostBridge(Link()); b.hello = {}; got = []
        b.on_most = got.append
        for n in (400, 2012, 3090):                       # a type-4 record call, a type-1 call, a whole picture in one call
            data = bytes(i & 0xff for i in range(n))
            b.on_message(bridge_msg(most.MostMessage(0x2001, 0x2003, 0x82, 0, 0xC05, 6, data)))
            self.assertEqual((got[-1].fblock, got[-1].func, bytes(got[-1].data)), (0x82, 0xC05, data))


if __name__ == '__main__':
    unittest.main()
