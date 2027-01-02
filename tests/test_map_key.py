"""Web controller: the MAP button sends 17 on iDrive 6 and 8 and stays on 5 for every other head unit."""
import json, os, re, shutil, subprocess, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class MapKeyTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'node is not installed')
    def test_map_key_per_head_unit(self):
        with open(os.path.join(ROOT, 'idemu', 'web', 'run.js'), encoding='utf-8') as f:
            fn = re.search(r'^    function keyCode\(code\) \{.*?^    \}$', f.read(), re.S | re.M)
        self.assertIsNotNone(fn)
        # kind (None = iDrive 5/6), hmi_version, key sent for MAP
        cases = [(None, 'id6_light', 17), (None, 'id6', 17), (None, 'id5', 5), ('cic', 'id4', 5), ('mgu7', 'id7', 5), ('mgu22', 'id8', 17)]
        js = ('let R, E; const IDE = { envById: () => E };\n' + fn.group(0) + '\nconsole.log(JSON.stringify(' + json.dumps(cases) +
              '.map(([kind, v]) => { R = { status: { env: "e", kind } }; E = { coding: { hmi_version: v } }; return [1, 2, 3, 4, 5, 6, 7, 8].map(keyCode); })))')
        out = json.loads(subprocess.run(['node', '-e', js], capture_output=True, text=True, check=True, timeout=30).stdout)
        for (kind, version, want), got in zip(cases, out):
            with self.subTest(kind=kind, version=version):
                self.assertEqual(got, [1, 2, 3, 4, want, 6, 7, 8])


if __name__ == '__main__':
    unittest.main()
