"""Desktop runtime for the original E60 CCC HMI bundle."""
import os
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tarfile
import threading
import time
from zipfile import ZipFile

from . import runtime

JAVA_HOME = Path(os.environ.get('IDEMU_CCC_JAVA_HOME') or os.environ.get('JAVA_HOME') or r'C:\Program Files\Java\jdk-17')
JAR_PATH = Path('data/fwdir/bundles/3/jars/0/bundle.jar')
COMPAT = (
    'vdo/mex/out/gfx/AnimatedPopupInterface.class',
    'vdo/mex/out/pri/ImageCacheImpl$Consumer.class',
    'vdo/mex/out/pri/CccImageDimensions.class',
    'vdo/e60/app/login/std/SplashScreen.class',
)


def language_archive(locale):
    return 'DATA_CK.TAR' if locale in {'zh_CN', 'zh_TW', 'ko_KR'} else 'DATA_GB.TAR'


def image_ready(env_dir):
    try:
        env = json.loads((Path(env_dir) / 'env.json').read_bytes())
    except (OSError, ValueError):
        return False
    language = env.get('coding', {}).get('language', 'en_GB')
    assets = Path(env_dir) / 'ccc'
    return all((assets / name).is_file() for name in (
        'PRG_IMGR.TAR', language_archive(language), 'CccDesktopBridge.java',
        'personality-compat.jar', 'nativelibs/NetWrapperSink.dll',
    )) and all((assets / 'compat-classes' / name).is_file() for name in COMPAT)


class CccRuntime(runtime.Runtime):
    kind = 'ccc'
    disp = (640, 240)

    def __init__(self, env_dir, env):
        super().__init__(env_dir, env, run_root=str(Path(env_dir) / 'local-runtime'))
        self._input_port = None
        self._worker = None

    def status(self):
        return dict(super().status(), kind=self.kind, disp=list(self.disp))

    def snapshot_info(self):
        return {'valid': False, 'size': 0, 'enabled': False}

    def _prepare(self):
        assets = Path(self.env_dir) / 'ccc'
        work = Path(self.run)
        oem = work / 'tffs0'
        work.mkdir(exist_ok=True, parents=True)
        for name in ('frame.rgb', 'ccc-input.port'):
            (work / name).unlink(missing_ok=True)
        native = work / 'nativelibs'
        native.mkdir(exist_ok=True)
        shutil.copy2(assets / 'nativelibs/NetWrapperSink.dll', native)
        locale = self.env.get('coding', {}).get('language', 'en_GB')
        language_data = language_archive(locale)
        for name in ('PRG_IMGR.TAR', language_data):
            with tarfile.open(assets / name) as archive:
                archive.extractall(oem, filter='data')

        jar = oem / JAR_PATH
        replacement = jar.with_suffix('.part')
        with ZipFile(jar) as source, ZipFile(replacement, 'w') as patched:
            for member in source.infolist():
                if member.filename not in COMPAT:
                    patched.writestr(member, source.read(member))
            for member in COMPAT:
                patched.write(assets / 'compat-classes' / member, member)
        for attempt in range(12):
            try:
                replacement.replace(jar)
                break
            except PermissionError:
                if attempt == 11: raise
                time.sleep(.25)

        properties = (oem / 'data/system.properties').read_text(encoding='latin1')
        properties = properties.replace('/tffs0/lib/vm/bin', native.as_posix())
        properties = properties.replace('/tffs0', oem.as_posix())
        properties = properties.replace('vdo.rio.fwk.system.packages = javax.comm',
                                        'vdo.rio.fwk.system.packages = javax.comm, com.sun.awt, com.sun.util')
        properties = properties.replace('org.osgi.service.http.port = 8080',
                                        'org.osgi.service.http.port = 0')
        config = work / 'system.properties'
        config.write_text(properties, encoding='latin1')

        framework = oem / 'lib/RIO/vdo.rio.impl.fwk.jar'
        launcher_classes = work / 'classes'
        launcher_classes.mkdir(exist_ok=True)
        subprocess.run([
            str(JAVA_HOME / 'bin/javac.exe'), '-cp', str(framework), '-d', str(launcher_classes),
            str(assets / 'CccDesktopBridge.java'),
        ], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        classpath = os.pathsep.join(str(path) for path in (
            framework, oem / 'lib/TPP/pjaddon.jar', oem / 'lib/TEQUILA/vdo.test.framework.testserver.jar',
            oem / 'lib/vm/lib/wrscomm.jar', assets / 'personality-compat.jar', launcher_classes,
        ))
        args = [
            str(JAVA_HOME / 'bin/java.exe'), '-Dos.arch=sh4', '-Dos.name=VxWorks', '-Dos.version=5.5.1',
            '-Dsun.font.fontmanager=sun.awt.Win32FontManager', f'-Djava.library.path={native}', '-cp',
            classpath, f'-Dvdo.rio.fwk.system.properties.file.path={config}',
            'CccDesktopBridge', str(work), locale,
        ]
        return args, oem / 'data'

    def start(self, cold=False):
        if self.state in ('booting', 'running'):
            return
        if os.name != 'nt':
            raise RuntimeError('E60 CCC currently requires Windows')
        if not (JAVA_HOME / 'bin/javac.exe').is_file():
            raise RuntimeError('Set IDEMU_CCC_JAVA_HOME to a JDK 17 directory')
        self.stop_ev.clear()
        self.state, self.err, self.t0 = 'booting', None, time.time()
        self.step, self.pct, self.boot_kind = 'E60 CCC OEM HMI', 5, 'cold'
        self._worker = threading.Thread(target=self._boot, daemon=True)
        self._worker.start()

    def _boot(self):
        try:
            args, cwd = self._prepare()
            if self.stop_ev.is_set():
                return
            Path(self.logd).mkdir(parents=True, exist_ok=True)
            with (Path(self.logd) / 'console.log').open('wb') as log:
                self.q = subprocess.Popen(args, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                                          creationflags=subprocess.CREATE_NO_WINDOW)
            self.step, self.pct = 'E60 CCC HMI startup', 45
            end = time.monotonic() + 50
            while not self.stop_ev.wait(0.1):
                if self.q.poll() is not None:
                    raise RuntimeError(f'CCC HMI exited with code {self.q.returncode}')
                port = Path(self.run) / 'ccc-input.port'
                if port.is_file() and self.frame_seq():
                    self._input_port = int(port.read_text(encoding='ascii'))
                    self.state, self.step, self.pct = 'running', 'E60 CCC', 100
                    break
                if time.monotonic() > end:
                    raise RuntimeError('CCC display startup timed out')
            while not self.stop_ev.wait(0.3):
                if self.q.poll() is not None:
                    raise RuntimeError(f'CCC HMI exited with code {self.q.returncode}')
        except Exception as failure:
            if not self.stop_ev.is_set():
                self.err, self.state = str(failure), 'error'
        finally:
            if self.q and self.q.poll() is None:
                self.q.terminate()
                self.q.wait(timeout=5)
            self.q, self._input_port = None, None

    def _input(self, command):
        if not self._input_port:
            return
        with self._cmd_lock, socket.create_connection(('127.0.0.1', self._input_port), timeout=1) as source:
            source.sendall(command.encode('ascii') + b'\n')
            with source.makefile('rb') as reply:
                if reply.readline().strip() != b'ok':
                    raise RuntimeError('CCC input command was not accepted')

    def key(self, code, val):
        self._input(f'key {int(code)} {int(bool(val))}')

    def rotor(self, delta):
        if delta:
            self._input(f'rotor {int(delta)}')

    def stop(self):
        if self._input_port:
            try:
                self._input('stop')
            except (OSError, RuntimeError):
                pass
        self.stop_ev.set()
        if self._worker:
            self._worker.join(timeout=7)
        if self._fm:
            self._fm.close()
            self._fm = None
        self.state, self.step, self.pct = 'stopped', '', 0
