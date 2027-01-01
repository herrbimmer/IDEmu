"""The HUD terminal 0x82/0 (idemu/most.py MostHudTerminal, docs/HUD_TERMINAL.md): opt-in registration, the answers to the head unit's
calls, the drawing model the Cluster tab paints, and GET /api/most/tap's ring."""
import base64
import os
import struct
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from idemu import most, runtime  # noqa: E402

M = most.MostMessage
T = most.MostHudTerminal


class Link(object):
    bridge_auto = False

    def log(self, *a):
        pass

    def send(self, chan, frame):
        pass


def bridge():
    """A bridge whose MOST output is kept in a list; the terminal answers at once (no answer thread)."""
    b = most.MostBridge(Link())
    b.sent = []
    b.send_most = b.sent.append
    b.hud.CALL_DELAY_S = 0
    return b


def call(b, fkt, data, op=T.OP_STARTRESULTACK, src=0x2000):
    b.on_most(M(0x2001, src, 0x82, 0, fkt, op, bytes(data)))
    return b.sent[-1] if b.sent else None


def h16(*v):
    return b''.join(struct.pack('>h', x) for x in v)


class RegistrationTest(unittest.TestCase):
    def registered(self, **env):
        b = most.MostBridge(Link())
        sent = []
        b.send = lambda msgid, payload=b'', **kw: sent.append((msgid, payload))
        with mock.patch.dict(os.environ, env):
            b.on_client_registered(7, 0x2001)
        return b, sent

    def test_off_by_default(self):
        b, _ = self.registered()
        self.assertNotIn(T.TARGET, b.registered)
        self.assertFalse(b.hud.enabled())

    def test_flag_adds_only_the_terminal(self):
        off, sent_off = self.registered()
        on, sent_on = self.registered(IDEMU_HUD_DEVICES='1')
        self.assertEqual(on.registered - off.registered, {T.TARGET})
        self.assertTrue(on.hud.enabled())
        keys = lambda sent: [k for msgid, p in sent if msgid == 2 for k in struct.unpack_from('<%dH' % struct.unpack_from('<I', p, 6)[0], p, 10)]
        self.assertEqual(keys(sent_on), keys(sent_off) + [0x8200])

    def test_registration_survives_a_snapshot(self):
        on, _ = self.registered(IDEMU_HUD_DEVICES='1')
        b = most.MostBridge(Link())
        b.import_state(on.export_state())
        self.assertTrue(b.hud.enabled())

    def test_snapshot_key_follows_the_flag(self):
        rt = runtime.Runtime('/nonexistent', {'id': 't'}, run_root='/nonexistent')
        with mock.patch('os.stat', return_value=os.stat_result((0,) * 10)):
            off = rt.snapshot_key()
            with mock.patch.dict(os.environ, {'IDEMU_HUD_DEVICES': '1'}):
                on = rt.snapshot_key()
        self.assertNotEqual(off, on)


class AnswersTest(unittest.TestCase):
    def test_call_is_echoed_with_resultack(self):
        b = bridge()
        a = call(b, 0x227, b'\x00\x35\x00\x00\x00\x11\x02')
        self.assertEqual((a.dst, a.src, a.fblock, a.inst, a.func, a.op, a.data), (0x2000, 0x2001, 0x82, 0, 0x227, T.OP_RESULTACK, b'\x00\x35\x00\x00\x00\x11\x02'))

    def test_image_get_size(self):
        b = bridge()
        self.assertEqual((call(b, 0xC04, b'\x00\x05').op, call(b, 0xC04, b'\x00\x05').data), (T.OP_RESULTACK, b'\x00\x05\x00\x78\x00\x48'))   # 120 x 72
        a = call(b, 0xC04, b'\x00\x63')                                                                     # unknown handle
        self.assertEqual((a.op, a.data), (T.OP_ERRORACK, b'\x00\x63\x06\x01'))
        a = call(b, 0xC04, b'\x00\x05\x01')                                                                 # the 3-byte form
        self.assertEqual((a.op, a.data), (T.OP_ERROR, b'\x05'))

    def test_add_bitmap_answers_handle_id(self):
        b = bridge()
        a = call(b, 0xC05, b'\x00\x05' + bytes(7) + b'\x2a' + b'\x00')
        self.assertEqual((a.op, a.data), (T.OP_RESULTACK, b'\x00\x05\x2a\x01'))

    def test_answers_keep_the_calls_order_after_the_delay(self):
        b = most.MostBridge(Link())
        out = []
        b.send_most = out.append
        b.hud.CALL_DELAY_S = 0.05
        for f in (0x204, 0x210, 0x204):
            b.on_most(M(0x2001, 0x2000, 0x82, 0, f, T.OP_STARTRESULTACK, b'\x00\x01\x01'))
        import time
        deadline = time.time() + 2
        while len(out) < 3 and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual([m.func for m in out], [0x204, 0x210, 0x204])

    def test_properties(self):
        b = bridge()
        a = call(b, 0xC01, b'', op=T.OP_GET)
        self.assertEqual((a.op, a.data), (T.OP_STATUS, b'\x5c\x78'))
        a = call(b, 0xC01, b'\x74\x78', op=T.OP_SETGET)
        self.assertEqual((a.op, a.data), (T.OP_STATUS, b'\x74\x78'))
        self.assertEqual(b.hud.scene()['c01'], '7478')
        n = len(b.sent)
        call(b, 0xC02, b'', op=T.OP_GET)                                                                  # a property never set: no answer
        self.assertEqual(len(b.sent), n)

    def test_subscription_gets_the_property(self):
        b = bridge()
        b.on_most(M(0x2001, 0x2000, 0x82, 0, 1, M.OP_SET, bytes((1, 0x20, 0x00, 0x0C, 0x01))))           # Notification of C01 for device 0x2000
        st = [m for m in b.sent if m.op == M.OP_STATUS and m.func == 0xC01]
        self.assertEqual([(m.dst, m.data) for m in st], [(0x2000, b'\x5c\x78')])


class SceneTest(unittest.TestCase):
    def test_elements_texts_and_visibility(self):
        b = bridge()
        call(b, 0x200, b'\x00\x02\x00\x00\x00' + b'Street\x00')
        call(b, 0x210, b'\x00\x02\x00' + 'Main St'.encode('utf-16-be') + b'\x00\x00')
        call(b, 0x210, b'\x00\x03\x01' + 'Km 2,5'.encode('iso-8859-15') + b'\x00')
        call(b, 0x204, b'\x00\x01\x01')
        call(b, 0x20E, b'\x00\x05\x00\x06')                       # swap: hide 5, show 6
        hs = b.hud.scene()['handles']
        self.assertEqual((hs['2']['text'], hs['3']['text'], hs['1']['visible'], hs['5']['visible'], hs['6']['visible']), ('Main St', 'Km 2,5', 1, 0, 1))
        self.assertEqual(hs['2']['size'], [250, 27])
        self.assertEqual(b.hud.state()['created'], ['Street'])

    def test_polygons_circles_and_styles(self):
        b = bridge()
        call(b, 0x21B, b'\x00\x05\x02')                           # fill colour 2
        call(b, 0x219, b'\x00\x05\x03')                           # line width 3
        call(b, 0x21D, b'\x00\x05\x00\x01\x03\x03' + h16(0, 0, 10, 0, 5, 8))
        call(b, 0x21E, b'\x00\x05\x00\x02\x02' + h16(60, 36, 20) + struct.pack('>ii', 0, 3600))
        call(b, 0xC09, b'\x00\x05\x00\x03\x03' + h16(30, 30, 10) + struct.pack('>ii', 900, 1800))
        items = b.hud.scene()['handles']['5']['items']
        self.assertEqual(items[0], {'kind': 'poly', 'filled': True, 'pts': [[0, 0], [10, 0], [5, 8]], 'fill': 2, 'line': None, 'width': 3})
        self.assertEqual((items[1]['kind'], items[1]['r'], items[1]['a1'], items[1]['filled']), ('circle', 20, 360.0, False))
        self.assertEqual((items[2]['r'], items[2]['a0'], items[2]['a1']), (5.0, 90.0, 180.0))       # C09 takes a diameter
        call(b, 0x21D, b'\x00\x05\x00\x01\x02\x01' + h16(4, 4))   # same item id: replaced
        self.assertEqual(len(b.hud.scene()['handles']['5']['items']), 3)
        call(b, 0x220, b'\x00\x05')
        self.assertEqual(b.hud.scene()['handles']['5']['items'], [])
        call(b, 0x203, b'\x00\x00')
        self.assertEqual(b.hud.scene()['handles'], {})

    def test_short_or_bad_calls_are_left_out_but_answered(self):
        b = bridge()
        for f, d in ((0x21D, b'\x00\x05\x00\x01\x03\x05' + h16(1, 1)), (0x21D, b'\x00\x05\x00\x01\x07\x01' + h16(1, 1)), (0xC09, b'\x00\x05\x00'), (0x21D, b'\x00')):
            self.assertEqual(call(b, f, d).op, T.OP_RESULTACK)
        self.assertEqual(b.hud.scene()['handles'].get('5', {'items': []})['items'], [])

    def test_rle32_bitmap(self):
        # 120 px rows: a run of 118 red pixels and 2 literal pixels (blue, white), then a run of 120 green; A B G R per pixel
        red, blue, white, green = b'\xff\x00\x00\xff', b'\xff\xff\x00\x00', b'\xff\xff\xff\xff', b'\xff\x00\xff\x00'
        rle = bytes((0x80 | 118,)) + red + bytes((2,)) + blue + white + bytes((0x80 | 120,)) + green + b'\x00\x00'
        b = bridge()
        call(b, 0xC05, b'\x00\x05' + h16(3, 4) + bytes(3) + b'\x07' + rle)
        bm = b.hud.scene()['handles']['5']['bitmaps'][0]
        self.assertEqual((bm['x'], bm['y'], bm['w'], bm['h'], bm['id']), (3, 4, 120, 2, 7))
        px = base64.b64decode(bm['rgba'])
        self.assertEqual((px[0:4], px[118 * 4:119 * 4], px[119 * 4:120 * 4], px[120 * 4:121 * 4]),
                         (b'\xff\x00\x00\xff', b'\x00\x00\xff\xff', b'\xff\xff\xff\xff', b'\x00\xff\x00\xff'))      # RGBA
        self.assertEqual(T._rle32(bytes((0x85,)) + b'\xff\x00', 120, 72), (b'', 0))                       # short data: nothing

    def test_bitmaps_keep_the_newest(self):
        b = bridge()
        for i in range(4):
            call(b, 0xC05, b'\x00\x05' + bytes(7) + bytes((i,)) + bytes((0x80 | 120,)) + b'\xff\x00\x00\x00')
        self.assertEqual([x['id'] for x in b.hud.scene()['handles']['5']['bitmaps']], [2, 3])


class TapTest(unittest.TestCase):
    def test_keeps_what_goes_to_the_cluster_in_order(self):
        b = bridge()
        b.on_most(M(0x2001, 0x2000, 0xE0, 0, 0x200, M.OP_SET, b'\x01'))
        b.on_most(M(0x2001, 0x2000, 0x05, 0, 0x200, M.OP_SET, b'\x01'))          # not the cluster's: not kept
        call(b, 0x210, b'\x00\x02\x01A\x00')
        b.on_most(M(0x2001, 0x2000, 0xE1, 0, 1, M.OP_SET, bytes((1, 0x20, 0, 0x0A, 0x01))))
        seq, msgs = b.tap_since(0)
        self.assertEqual((seq, [(m['seq'], m['fblock'], m['func']) for m in msgs]), (3, [(1, 0xE0, 0x200), (2, 0x82, 0x210), (3, 0xE1, 1)]))
        self.assertEqual(msgs[1]['data'], '0002014100')
        self.assertEqual(b.tap_since(3), (3, []))                                  # nothing newer: the latest number
        self.assertEqual(b.tap_since(1, limit=1)[0], 2)                            # paged: ask again with since=seq

    def test_ring_drops_the_oldest(self):
        b = bridge()
        for i in range(b.TAP_MAX + 5):
            b.tap_add(M(0x2001, 0x2000, 0xE0, 0, 0x200, M.OP_SET, bytes((i & 0xFF,))))
        seq, msgs = b.tap_since(0, limit=1)
        self.assertEqual((seq, msgs[0]['seq']), (6, 6))


if __name__ == '__main__':
    unittest.main()
