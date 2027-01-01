"""Build a local E60 CCC environment from the owner's extracted TAR files."""
import argparse
import datetime
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from idemu import ccc

EXPORT = '--add-exports=java.base/jdk.internal.org.objectweb.asm=ALL-UNNAMED'


def prepare(source, envs, language, gcc):
    target = envs / 'e60-ccc'
    if target.exists():
        raise FileExistsError(f'Environment already exists: {target}')
    jdk = ccc.JAVA_HOME
    envs.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=envs) as tmp:
        stage = Path(tmp) / 'env'
        assets = stage / 'ccc'
        classes = assets / 'compat-classes'
        native = assets / 'nativelibs'
        classes.mkdir(parents=True)
        native.mkdir()
        for name in ('PRG_IMGR.TAR', ccc.language_archive(language)):
            shutil.copyfile(source / name, assets / name)
        shutil.copyfile(HERE / 'CccDesktopBridge.java', assets / 'CccDesktopBridge.java')
        bundle = Path(tmp) / 'bundle.jar'
        with tarfile.open(assets / 'PRG_IMGR.TAR') as tar:
            bundle.write_bytes(tar.extractfile(ccc.JAR_PATH.as_posix()).read())
            with ZipFile(assets / 'personality-compat.jar', 'w') as out:
                for jar, prefix, suffix in [('core', 'com/sun/util/', '.class'),
                                            ('awt', 'com/sun/awt/', 'InputPreferred.class')]:
                    data = tar.extractfile(f'lib/vm/lib/{jar}.jar').read()
                    with ZipFile(io.BytesIO(data)) as z:
                        for name in z.namelist():
                            if name.startswith(prefix) and name.endswith(suffix):
                                out.writestr(name, z.read(name))
        subprocess.run([jdk / 'bin/javac.exe', EXPORT, '-d', classes, HERE / 'AnimatedPopupInterface.java',
                        HERE / 'CccImageDimensions.java', HERE / 'PatchCccImageConsumer.java'], check=True)
        for extra in ([], ['splash']):
            subprocess.run([jdk / 'bin/java.exe', EXPORT, '-cp', classes,
                            'PatchCccImageConsumer', bundle, classes, *extra], check=True)
        compiler_env = os.environ.copy()
        if Path(gcc).is_absolute():
            compiler_env['PATH'] = str(Path(gcc).parent) + os.pathsep + compiler_env.get('PATH', '')
        subprocess.run([gcc, '-shared', '-O2', '-I', jdk / 'include', '-I', jdk / 'include/win32',
                        HERE / 'most_disconnected.c', '-o', native / 'NetWrapperSink.dll'], check=True, env=compiler_env)
        env = dict(id=target.name, name='BMW E60 CCC', kind='ccc', brand='bmw', chassis='E60',
                   series='E60', vin='', fast_boot=False, created=datetime.datetime.now().isoformat(timespec='seconds'),
                   swfl={}, net={}, display=dict(w=640, h=240), screen=dict(width=640, height=240),
                   coding=dict(language=language, units='metric', country='DE', vin='', display='640x240',
                               hmi_version='ccc', navi=''))
        (stage / 'env.json').write_text(json.dumps(env, indent=2), encoding='utf8')
        if not ccc.image_ready(stage):
            raise RuntimeError('Incomplete CCC environment')
        stage.rename(target)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--language', choices=['en_GB', 'zh_CN'], default='en_GB')
    parser.add_argument('--gcc', default='gcc')
    args = parser.parse_args()
    print(prepare(args.source, ROOT / 'environments', args.language, args.gcc))
