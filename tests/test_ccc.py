"""E60 CCC runtime checks without firmware or a JDK."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from idemu import ccc, server


class CccTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = self.root / 'e60-ccc'
        self.assets = self.env / 'ccc'
        self.assets.mkdir(parents=True)
        self.data = dict(id='e60-ccc', kind='ccc', fast_boot=False, coding=dict(language='zh_CN'))
        (self.env / 'env.json').write_text(json.dumps(self.data))
        for name in ['PRG_IMGR.TAR', 'DATA_CK.TAR', 'CccDesktopBridge.java', 'personality-compat.jar',
                     'nativelibs/NetWrapperSink.dll'] + ['compat-classes/' + f for f in ccc.COMPAT]:
            f = self.assets / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.touch()

    def test_language_and_missing_assets(self):
        self.assertTrue(ccc.image_ready(self.env))
        (self.assets / 'DATA_CK.TAR').rename(self.assets / 'DATA_GB.TAR')
        self.assertFalse(ccc.image_ready(self.env))
        self.data['coding']['language'] = 'en_GB'
        (self.env / 'env.json').write_text(json.dumps(self.data))
        self.assertTrue(ccc.image_ready(self.env))
        (self.assets / 'nativelibs/NetWrapperSink.dll').unlink()
        self.assertFalse(ccc.image_ready(self.env))

    def test_runtime_dispatch(self):
        with patch.object(server, 'ENVS', str(self.root)), patch.object(ccc.CccRuntime, 'start'):
            app = server.App()
            self.assertFalse(app.load_env('e60-ccc')['snapshot']['enabled'])
            app.start('e60-ccc')
            self.assertIsInstance(app.rt, ccc.CccRuntime)
            self.assertEqual(app.rt.status()['disp'], [640, 240])
            with self.assertRaises(server.ApiError):
                app.start_build('e60-ccc')

    def test_controller(self):
        rt = ccc.CccRuntime(str(self.env), self.data)
        commands = []
        rt._input = commands.append
        rt.key(8, 1)
        rt.key(8, 0)
        rt.rotor(-1)
        rt.rotor(0)
        self.assertEqual(commands, ['key 8 1', 'key 8 0', 'rotor -1'])
