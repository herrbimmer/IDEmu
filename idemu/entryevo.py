"""Entry Evo / EntryNav2 (Linux 3.12 da TI Jacinto 6, Ubuntu EGLIBC 2.15, ARMv7 hard-float) no IDEmu. Detalhes em docs/ENTRYEVO.md.

A raiz do sistema da head unit vem dos pacotes SWE 002_162_001 (sistema 3bb8, HMI 3bbf, comum 3bc0, veículos 3bc2 e a marca: 3bbd BMW,
3bbe MINI, 3bc1 BMW i) e é montada uma vez por marca em <IDEmu>/entryevo (imagem ext2). Não há máquina DRA7 no QEMU: a raiz sobe na
placa `virt` com um kernel Linux armmp do Debian (pacote .deb guardado em entryevo/kernel/, nada dele vai ao repositório) e um initramfs
montado aqui com o busybox e a libc da própria head unit. O IPU (o processador que fala MOST) é substituído pelo imcrelay (no lugar do
ipcvmost) e pelo IPU virtual do IDEmu (ipu_link abaixo, que registra os quadros IMC em logs/ipu.log). A codificação do ambiente vai a
cada partida num segundo arquivo do initramfs: o libpclhook.so (LD_PRELOAD no HmiMain3D) responde pclKeyReadData("coding/<BLOCO>") com
esses arquivos. O desenho do HMI segue pela ponte GL (glhost) numa porta virtio-serial (docs/ENTRYEVO.md, parte "Tela")."""
import glob, gzip, hashlib, io, json, lzma, os, re, shutil, socket, stat, struct, subprocess, sys, tarfile, threading, time
from . import runtime, ipc, codegen, dlt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(ROOT, 'idemu')
GUEST = os.path.join(HERE, 'guest_entryevo')           # binários do IDEmu para o guest (src/entryevo/build.sh) e o roteiro do initramfs
OUT = os.path.join(ROOT, 'entryevo')
KERNEL_DIR = os.path.join(OUT, 'kernel')
VERSION = '002_162_001'
PKGS = {'system': '00003bb8', 'hmi': '00003bbf', 'common': '00003bc0', 'vehicles': '00003bc2'}
BRAND_PKG = {'bmw': '00003bbd', 'mini': '00003bbe', 'bmwi': '00003bc1'}
# Kernel: Debian bookworm linux-image-6.1.0-50-armmp 6.1.176-1 (armhf). Outro armmp com virtio_mmio/blk/net/console como módulos também serve.
KERNEL_DEB = 'linux-image-6.1.0-50-armmp_6.1.176-1_armhf.deb'
KERNEL_SHA256 = 'ddd1d8dd0c6beabb9eb96bcfab26549eb30c63331bae31de481ffae4af0e982a'
KERNEL_URL = 'https://deb.debian.org/debian/pool/main/l/linux/' + KERNEL_DEB
MODULES = ('virtio_mmio', 'virtio_blk', 'crc32c_generic', 'jbd2', 'mbcache', 'crc16', 'ext4', 'failover', 'net_failover', 'virtio_net', 'virtio_console',
           'virtio_input', 'evdev', 'llc', 'stp', 'bridge', 'garp', 'mrp', '8021q', 'dummy', 'sch_htb')     # em ordem de dependência
IMG_MB = 2048
MEM_MB = 1024
# blocos de codificação do HMI: (bloco, chave da persistência, arquivo do conjunto padrão do firmware em /opt/hmi/data/ro/<variante>/)
BLOCKS = [(0x3000, 'HMI', 'HMI'), (0x3001, 'EXBOX', 'ExBox'), (0x3002, 'AUDIO_TUNER_TRAFFIC', 'Audio_System'),
          (0x3003, 'TELEFON_TELEMATIK_ONLINE', 'Telefon_Telematik_Online'), (0x3004, 'SYSTEM_EINSTELLUNGEN', 'System_Adjustment'),
          (0x3005, 'DISPLAY_PIP_CONFIG', 'DISPLAY_PIP_CONFIG'), (0x3006, 'NAVIGATION', 'NAVIGATION'), (0x3007, 'LANGUAGE', 'LANGUAGE'),
          (0x3008, 'FES', 'FES'), (0x3009, 'EFFICIENT_DYNAMICS', 'EFFICIENT_DYNAMICS'), (0x300a, 'SARAH', 'SARAH'),
          (0x300b, 'TOUCH_COMMAND', 'TOUCH_COMMAND'), (0x300c, 'HUD', 'HUD'), (0x300d, 'KOMBI', 'KOMBI'),
          (0x300e, 'TL_ID', None), (0x300f, 'CAF_ID', 'CAF_ID'), (0x3010, 'SIGNATURE', None)]
VARIANTS = ('Rueko', 'BIS', 'RSE_HIGH')        # conjuntos padrão do firmware (Rueko = carros com cluster por MOST, como o MINI F54)
BUILD_STEPS = [('extraindo', 5, 'Extraindo o sistema da Entry Evo'), ('ajustes', 70, 'Aplicando os ajustes do emulador'),
               ('kernel', 75, 'Preparando o kernel e o initramfs'), ('imagem', 80, 'Gravando a imagem do sistema')]
QEMU = os.environ.get('IDEMU_QEMU_ARM_VIRT') or shutil.which('qemu-system-arm') or '/opt/homebrew/bin/qemu-system-arm'
GLHOST = os.path.join(ROOT, 'bin', 'glhost')
BOOT_ESTIMATE = 90


def _py():
    return [sys.executable, '-I']


IMAGE_REV = 4          # muda quando apply_overlay ou build_kernel mudam o que vai para a imagem


def guest_stamp(brand):
    """Hash do que entra na imagem além do firmware (ajustes das unidades, roteiro do initramfs, extrator): mudou -> a imagem é refeita.
    Os arquivos do IDEmu para o guest (guest_entryevo: roteiros, unidades, bibliotecas) não entram: vão a cada partida (run_overlay)."""
    h = hashlib.sha1(); h.update(repr((IMAGE_REV, VERSION, brand, IMG_MB, MODULES, KERNEL_DEB)).encode())
    for f in [os.path.join(GUEST, 'init'), os.path.join(HERE, 'apn.py')]:
        h.update(os.path.basename(f).encode())
        try: h.update(open(f, 'rb').read())
        except OSError: h.update(b'-')
    return h.hexdigest()


def img_path(brand): return os.path.join(OUT, 'root-%s.img' % brand)


def image_ready(brand='mini'):
    if not all(os.path.isfile(os.path.join(OUT, n)) for n in ('vmlinuz', 'initrd.img')) or not os.path.isfile(img_path(brand)): return False
    try: return open(os.path.join(OUT, 'stamp-' + brand)).read().strip() == guest_stamp(brand)
    except OSError: return False


def required_packages(brand='mini'):
    lab = {'system': 'Sistema (Linux, serviços, vMOST)', 'hmi': 'HMI (HmiMain3D)', 'common': 'Dados comuns do HMI', 'vehicles': 'Modelos dos carros'}
    out = [{'id': sid, 'version': VERSION, 'label': lab[r], 'role': r, 'help': 'Pacote da Entry Evo'} for r, sid in PKGS.items()]
    out.append({'id': BRAND_PKG[brand], 'version': VERSION, 'label': 'Dados da marca %s' % {'bmw': 'BMW', 'mini': 'MINI', 'bmwi': 'BMW i'}[brand], 'role': 'brand',
                'help': 'Temas e textos da marca'})
    return out


def find_kernel_deb():
    """O .deb do kernel: IDEMU_ENTRYEVO_KERNEL ou entryevo/kernel/<KERNEL_DEB> (ou outro linux-image-*-armmp*.deb dessa pasta)."""
    p = os.environ.get('IDEMU_ENTRYEVO_KERNEL')
    if p and os.path.isfile(p): return p
    c = os.path.join(KERNEL_DIR, KERNEL_DEB)
    if os.path.isfile(c): return c
    other = sorted(glob.glob(os.path.join(KERNEL_DIR, 'linux-image-*-armmp*_armhf.deb')))
    if other: return other[-1]
    raise RuntimeError('kernel da Entry Evo não encontrado: ponha %s (Debian bookworm, sha256 %s..., %s) em %s ou aponte IDEMU_ENTRYEVO_KERNEL'
                       % (KERNEL_DEB, KERNEL_SHA256[:12], KERNEL_URL, KERNEL_DIR))


def _deb_data(deb):
    """O data.tar.* de um .deb (arquivo ar) como TarFile."""
    with open(deb, 'rb') as f: b = f.read()
    if b[:8] != b'!<arch>\n': raise RuntimeError('%s não é um .deb' % deb)
    off = 8
    while off + 60 <= len(b):
        name = b[off:off + 16].decode().strip().rstrip('/'); size = int(b[off + 48:off + 58].decode().strip())
        data = b[off + 60:off + 60 + size]
        if name.startswith('data.tar'):
            if name.endswith('.xz'): data = lzma.decompress(data)
            elif name.endswith('.gz'): data = gzip.decompress(data)
            elif name.endswith('.zst'): raise RuntimeError('data.tar.zst não suportado: use um .deb com xz')
            return tarfile.open(fileobj=io.BytesIO(data))
        off += 60 + size + (size & 1)
    raise RuntimeError('%s sem data.tar' % deb)


def cpio(items, ino0=1):
    """newc a partir de [(nome, modo, dados)] (diretórios com dados vazios)."""
    out = bytearray()
    for i, (name, mode, data) in enumerate(list(items) + [('TRAILER!!!', 0, b'')]):
        nm = name.encode() + b'\0'
        out += b'070701' + b''.join(b'%08X' % v for v in (ino0 + i, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(nm), 0)) + nm
        out += b'\0' * ((4 - (110 + len(nm)) % 4) % 4); out += data; out += b'\0' * ((4 - len(data) % 4) % 4)
    return bytes(out)


def build_kernel(root, log=print):
    """vmlinuz do .deb e o initramfs: busybox + libc da head unit (da raiz extraída), os módulos do .deb e o roteiro guest_entryevo/init."""
    deb = find_kernel_deb(); log('kernel ' + os.path.basename(deb))
    if os.path.basename(deb) == KERNEL_DEB:
        h = hashlib.sha256(open(deb, 'rb').read()).hexdigest()
        if h != KERNEL_SHA256: raise RuntimeError('sha256 do %s não confere (%s)' % (KERNEL_DEB, h))
    t = _deb_data(deb); vml = None; mods = {}
    for m in t.getmembers():
        n = m.name.lstrip('./')
        if re.match(r'boot/vmlinuz-', n): vml = t.extractfile(m).read()
        mm = re.match(r'lib/modules/[^/]+/kernel/.*/([^/]+)\.ko(\.xz)?$', n)
        if mm and mm.group(1) in MODULES:
            d = t.extractfile(m).read(); mods[mm.group(1)] = lzma.decompress(d) if mm.group(2) else d
    miss = [m for m in MODULES if m not in mods]
    if vml is None or miss: raise RuntimeError('kernel incompleto no .deb (faltam: %s)' % ', '.join(['vmlinuz'] * (vml is None) + miss))
    items = [('bin', 0o40755, b''), ('lib', 0o40755, b''), ('mod', 0o40755, b''), ('dev', 0o40755, b''), ('dev/console', 0o20600, b'')]
    def real(rel):
        p = os.path.join(root, rel)
        for _ in range(8):
            if not os.path.islink(p): break
            tg = os.readlink(p); p = os.path.join(root, tg.lstrip('/')) if tg.startswith('/') else os.path.join(os.path.dirname(p), tg)
        return open(p, 'rb').read()
    items.append(('bin/busybox', 0o100755, real('bin/busybox')))
    for lib in ('ld-linux-armhf.so.3', 'libc.so.6'): items.append(('lib/' + lib, 0o100755, real('lib/' + lib)))
    for i, m in enumerate(MODULES): items.append(('mod/%02d-%s.ko' % (10 + i, m), 0o100644, mods[m]))
    items.append(('init', 0o100755, open(os.path.join(GUEST, 'init'), 'rb').read()))
    open(os.path.join(OUT, 'vmlinuz'), 'wb').write(vml)
    open(os.path.join(OUT, 'initrd.img'), 'wb').write(gzip.compress(cpio(items), 6))
    log('kernel: %d KB, initramfs com %d módulos' % (len(vml) >> 10, len(mods)))


def _unit_edit(path, fn):
    s = open(path).read(); n = fn(s)
    if n == s: raise RuntimeError('ajuste sem efeito em ' + path)
    with open(path, 'w', newline='\n') as f: f.write(n)


GUEST_DIRS = {'bin': 'usr/local/bin', 'svc': 'etc/systemd/system', 'lib': 'opt/idemu'}


def guest_files():
    """[(caminho na raiz, modo, dados)] dos arquivos do IDEmu para o guest: idemu/guest_entryevo/* (menos o init do initramfs)."""
    out = []
    for f in sorted(os.listdir(GUEST)):
        p = os.path.join(GUEST, f)
        if f == 'init' or not os.path.isfile(p) or f.startswith('.'): continue
        if f.endswith('.service'): dst, mode = GUEST_DIRS['svc'], 0o100644
        elif f.endswith('.conf'): dst, mode = 'etc/idemu', 0o100644
        elif '.so' in f: dst, mode = GUEST_DIRS['lib'], 0o100755
        else: dst, mode = GUEST_DIRS['bin'], 0o100755
        out.append((dst + '/' + f, mode, open(p, 'rb').read()))
    for sub in ('gl',):                                    # bibliotecas GL/EGL/Wayland do IDEmu: /opt/idemu/gl
        d = os.path.join(GUEST, sub)
        if os.path.isdir(d):
            for f in sorted(os.listdir(d)): out.append(('opt/idemu/%s/%s' % (sub, f), 0o100755, open(os.path.join(d, f), 'rb').read()))
    return out


def apply_overlay(root, log=print):
    """Ajustes do emulador na raiz extraída: unidades do systemd que mudam e as ligações das unidades do IDEmu (que chegam a cada partida)."""
    sysd = os.path.join(root, 'etc/systemd/system')
    def put(rel, data, mode=0o644):
        p = os.path.join(root, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        if os.path.lexists(p): os.unlink(p)
        with open(p, 'wb') as f: f.write(data if isinstance(data, bytes) else data.encode())
        os.chmod(p, mode)
    def enable(unit, target):
        d = os.path.join(sysd, target + '.wants'); os.makedirs(d, exist_ok=True)
        l = os.path.join(d, unit)
        if os.path.lexists(l): os.unlink(l)
        os.symlink('/etc/systemd/system/' + unit, l)
    for rel, mode, data in guest_files(): put(rel, data, mode & 0o7777)       # também na imagem (a partida os renova)
    # ipcvmost (mapeia os registradores do IPU por /dev/mem) -> imcrelay: os sockets IMC do vmostd vão ao IPU virtual do IDEmu
    _unit_edit(os.path.join(sysd, 'ipcvmost.service'), lambda s: re.sub(r'(?m)^ExecStart=.*$', 'ExecStart=/usr/local/bin/imcrelay', s))
    # vmostd avisa o bootwart-daemon (que não existe aqui): o '-' deixa a falha passar
    _unit_edit(os.path.join(sysd, 'vmostd.service'), lambda s: s.replace('ExecStartPost=/usr/bin/pkill', 'ExecStartPost=-/usr/bin/pkill'))
    # rede interna do carro (ponte vbr0 + VLANs) sem o Ethernet e o ICEC de verdade: o SOME/IP-SD depende dela
    _unit_edit(os.path.join(sysd, 'net-init.service'), lambda s: re.sub(r'(?m)^ExecStart=.*$', 'ExecStart=/usr/local/bin/idemu-netinit.sh', s))
    # HMI: pelo roteiro do IDEmu (LD_PRELOAD da persistência e da tela, saída em /var/log/idemu-hmi.log)
    _unit_edit(os.path.join(sysd, 'HmiMain3D.service'), lambda s: re.sub(r'(?m)^ExecStart=/opt/hmi/bin/HmiMain3D', 'ExecStart=/usr/local/bin/idemu-hmi.sh', s))
    enable('idemu-net.service', 'platform.target'); enable('idemu-diag.service', 'multi-user.target'); enable('idemu-shell.service', 'multi-user.target')
    enable('idemu-wl.service', 'platform.target'); enable('idemu-dlt.service', 'platform.target')
    m = os.path.join(sysd, 'serial-getty@ttyAMA0.service')            # o login no console dá lugar ao shell do IDEmu
    if os.path.lexists(m): os.unlink(m)
    os.symlink('/dev/null', m)
    log('ajustes: imcrelay, rede, HMI pelo roteiro do IDEmu, shell no console, diagnóstico')


def coding_base(brand):
    return os.path.join(OUT, 'coding-' + brand)


def build(psdz, brand='mini', log=print, progress=lambda p, s: None):
    """Extrai os pacotes, aplica os ajustes e grava entryevo/root-<marca>.img, vmlinuz e initrd.img (≈ 2 GB temporários)."""
    from . import catalog
    os.makedirs(OUT, exist_ok=True); os.makedirs(KERNEL_DIR, exist_ok=True)
    find_kernel_deb()                                   # falta de kernel aparece antes de extrair 1,5 GB
    work = os.path.join(OUT, 'work'); root = os.path.join(work, 'root')
    shutil.rmtree(work, ignore_errors=True); os.makedirs(root)
    try:
        st = catalog.package_status('entryevo', psdz, brand=brand)
        if not st['ok']: raise RuntimeError('faltam pacotes da Entry Evo: ' + ', '.join(i['file'] for i in st['items'] if not i['found']))
        order = [i for r in ('system', 'hmi', 'common', 'vehicles', 'brand') for i in st['items'] if i['role'] == r]
        for n, it in enumerate(order):
            progress(5 + 60 * n // len(order), 'Extraindo %s' % it['label']); log('extraindo %s' % it['file'])
            r = subprocess.run(_py() + [os.path.join(HERE, 'apn.py'), 'extract', it['path'], root], capture_output=True, text=True)
            if r.returncode: raise RuntimeError('falha ao extrair %s: %s' % (it['file'], (r.stderr or r.stdout)[-300:]))
            log(r.stdout.strip())
        if not os.path.isfile(os.path.join(root, 'opt/hmi/bin/HmiMain3D')): raise RuntimeError('o HmiMain3D não está nos pacotes extraídos')
        progress(70, 'Aplicando os ajustes do emulador'); apply_overlay(root, log)
        cb = coding_base(brand); shutil.rmtree(cb, ignore_errors=True)        # conjuntos padrão de codificação (para a codificação de cada partida)
        for v in VARIANTS:
            src = os.path.join(root, 'opt/hmi/data/ro', v)
            if os.path.isdir(src):
                os.makedirs(os.path.join(cb, v))
                for b in BLOCKS:
                    if b[2] and os.path.isfile(os.path.join(src, b[2])): shutil.copy(os.path.join(src, b[2]), os.path.join(cb, v, b[2]))
        progress(75, 'Preparando o kernel e o initramfs'); build_kernel(root, log)
        progress(80, 'Gravando a imagem do sistema'); log('imagem')
        tmp = img_path(brand) + '.tmp'
        r = subprocess.run(_py() + [os.path.join(ROOT, 'tools', 'mgu', 'mkext2.py'), root, tmp, str(IMG_MB)], capture_output=True, text=True)
        log(r.stdout.strip()[-200:])
        if r.returncode: raise RuntimeError('mkext2: ' + (r.stderr or r.stdout)[-300:])
        os.replace(tmp, img_path(brand)); open(os.path.join(OUT, 'stamp-' + brand), 'w').write(guest_stamp(brand))
        progress(100, 'Pronto')
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- codificação de cada partida
ENTRY_TOUCH = {'CID_TOUCH': 1, 'CID_HMI_TOUCH': 1, 'CID_HMI_ACTIVATION_VIA_TOUCH': 1}


def coding_blocks(env, brand, variant='Rueko'):
    """{chave: bytes} dos 17 blocos: o conjunto padrão do firmware (variant) com o perfil do ambiente (codegen) por cima.
    O libhmicoding da Entry Evo é gerado do mesmo CAFD do HMI da NBT Evo (HU_NBT_EVO_00001ef6_006_055_001): as 3827 entradas da sua
    tabela CODING_FEATURE são as do dicionário do IDEmu (idemu/data/coding_dict.json.z), então o codegen vale sem mudança."""
    d = codegen.load_dict(); size = {}
    for rows in d.values():
        for x in rows: size[x['blk']] = max(size.get(x['blk'], 0), x['byte'] + x['e'] + 1)
    base = os.path.join(coding_base(brand), variant); blocks = {}
    for blk, key, fn in BLOCKS:
        p = os.path.join(base, fn) if fn else None
        data = bytearray(open(p, 'rb').read()) if p and os.path.isfile(p) else bytearray()
        if len(data) < size.get(blk, 1): data += bytes(size.get(blk, 1) - len(data))
        blocks[blk] = data
    prof = codegen.profile_for(env)
    # O perfil do iDrive 5/6 zera CID_TOUCH (lá o shim entrega o toque direto ao HMI). Na Entry Evo o toque chega como no carro, pelo
    # CTouchDataClient (UDP 30567), que só o aceita com a tela de toque codificada: sem isso, "enableTouchDevice(screen, false)".
    if (env.get('coding') or {}).get('touch', True):
        for k, v in ENTRY_TOUCH.items():
            if k not in ((env.get('coding') or {}).get('extra') or {}): prof[k] = v
    tab, n, warn = codegen.build_table(prof); changed = 0
    for i in range(0, len(tab), 6):
        blk, byte, mask, val = struct.unpack_from('<HHBB', tab, i)
        b = blocks.get(blk)
        if b is None or byte >= len(b): warn.append('sem espaço no bloco %x byte %d' % (blk, byte)); continue
        new = (b[byte] & ~mask & 0xff) | (val & mask); changed += new != b[byte]; b[byte] = new
    return {key: bytes(blocks[blk]) for blk, key, _ in BLOCKS}, n, changed, warn


def run_overlay(env, brand):
    """Segundo arquivo do initramfs desta partida: /idemu/... vai para a raiz antes do systemd (o roteiro init o copia)."""
    blocks, n, changed, warn = coding_blocks(env, brand, (env.get('coding') or {}).get('coding_set') or 'Rueko')
    items = [('idemu', 0o40755, b''), ('idemu/opt', 0o40755, b''), ('idemu/opt/idemu', 0o40755, b''), ('idemu/opt/idemu/pcl', 0o40755, b''),
             ('idemu/opt/idemu/pcl/0', 0o40755, b''), ('idemu/opt/idemu/pcl/0/coding', 0o40755, b''), ('idemu/opt/idemu/pcl/0/CSM4', 0o40755, b'')]
    for k, v in blocks.items(): items.append(('idemu/opt/idemu/pcl/0/coding/' + k, 0o100644, v))
    items.append(('idemu/opt/idemu/pcl/0/CSM4/OperationMode', 0o100644, bytes([int((env.get('coding') or {}).get('csm4_mode', 0))])))
    cd = env.get('coding') or {}
    envsh = ['# gerado pelo IDEmu a cada partida', 'IDEMU_ENV=%s' % env.get('id', ''), 'IDEMU_BRAND=%s' % brand, 'IDEMU_CHASSIS=%s' % env.get('chassis', ''),
             'IDEMU_DISPLAY=%s' % cd.get('display', ''), 'IDEMU_TIME=%d' % int(time.time()), 'IDEMU_HMI_ARGS="%s"' % (cd.get('hmi_args') or ''),
             'IDEMU_DLT=%s' % (os.environ.get('IDEMU_ENTRYEVO_DLT') or '4')] + (['IDEMU_DLT_GUEST=1'] if os.environ.get('IDEMU_DLT_GUEST') else [])
    items += [('idemu/etc', 0o40755, b''), ('idemu/etc/idemu', 0o40755, b''), ('idemu/etc/idemu/env', 0o100644, ('\n'.join(envsh) + '\n').encode())]
    dirs = {'idemu/etc', 'idemu/opt', 'idemu/opt/idemu'}
    for rel, mode, data in guest_files():
        parts = ('idemu/' + rel).split('/')
        for i in range(2, len(parts)):
            d = '/'.join(parts[:i])
            if d not in dirs: dirs.add(d); items.append((d, 0o40755, b''))
        items.append(('idemu/' + rel, mode, data))
    return gzip.compress(cpio(items, 90000)), (n, changed, warn)


# ---------------------------------------------------------------- IPU virtual (lado do host do imcrelay)
class IpuLink:
    """Os dois sockets IMC do vmostd (controle e MOST High) chegam por guestfwd do QEMU a dois sockets unix daqui. Por enquanto só registra
    cada quadro em logs/ipu.log (u32le 0x5D1D42B6, u32be 0x67<<24 | tamanho, u32be tipo, dados); não responde."""
    MAGIC = 0x5D1D42B6
    def __init__(self, run, logp):
        self.paths = {'ctrl': os.path.join(run, 'ipu-ctrl.sock'), 'high': os.path.join(run, 'ipu-high.sock')}
        self.log = open(logp, 'a', buffering=1); self.stop_ev = threading.Event(); self.socks = []; self.frames = 0
    def start(self):
        for name, p in self.paths.items():
            try: os.unlink(p)
            except OSError: pass
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(p); s.listen(2); self.socks.append(s)
            threading.Thread(target=self._serve, args=(s, name), daemon=True).start()
    def _w(self, s):
        try: self.log.write('%.3f %s\n' % (time.time(), s))
        except ValueError: pass
    def _serve(self, ls, name):
        while not self.stop_ev.is_set():
            try: c, _ = ls.accept()
            except OSError: return
            self._w('%s ligado' % name); buf = b''
            while not self.stop_ev.is_set():
                try: d = c.recv(65536)
                except OSError: d = b''
                if not d: self._w('%s fechado' % name); break
                buf += d
                while len(buf) >= 12:
                    mg = struct.unpack_from('<I', buf)[0]; ln, ty = struct.unpack_from('>II', buf, 4); n = ln & 0xffffff
                    if mg != self.MAGIC: self._w('%s quadro inválido %s' % (name, buf[:16].hex())); buf = b''; break
                    if len(buf) < 12 + n: break
                    self.frames += 1; self._w('%s tipo %d tam %d %s' % (name, ty, n, buf[12:12 + n][:96].hex())); buf = buf[12 + n:]
            try: c.close()
            except OSError: pass
    def close(self):
        self.stop_ev.set()
        for s in self.socks:
            try: s.close()
            except OSError: pass
        try: self.log.close()
        except OSError: pass


class EntryEvoRuntime(runtime.Runtime):
    kind = 'entryevo'
    def __init__(self, env_dir, env):
        runtime.Runtime.__init__(self, env_dir, env)
        self.brand = env.get('brand_pkg') or ('bmw' if env.get('brand') == 'bmw' else env.get('brand') or 'mini')
        if self.brand not in BRAND_PKG: self.brand = 'mini'
        res = ((env.get('coding') or {}).get('display') or '8_8_1280x480').split('_')[-1]
        self.disp = tuple(int(x) for x in res.split('x')) if re.match(r'^\d+x\d+$', res) else (1280, 480)
        self.ctl = self.run; self._con = None; self._con_lock = threading.Lock(); self.ipu = None; self.coding_info = None
    def start(self, cold=False):
        if self.state in ('booting', 'running'): return
        if not image_ready(self.brand): raise RuntimeError('imagem da Entry Evo (%s) não montada: compile o ambiente' % self.brand)
        if not os.path.isfile(QEMU): raise RuntimeError('qemu-system-arm não encontrado: instale com "brew install qemu"')
        shutil.rmtree(self.run, ignore_errors=True); os.makedirs(self.run); os.makedirs(self.logd, exist_ok=True)
        for f in ('dlt.log', 'ipu.log'):                  # um log por partida, como o console.log
            try: os.unlink(os.path.join(self.logd, f))
            except OSError: pass
        self.state = 'booting'; self.err = None; self.t0 = time.time(); self.boot_kind = 'cold'; self.stop_ev.clear(); self.marks = {}
        self._fm = None; self._lastseq = None; self.step = 'Preparando a codificação'; self.pct = 2
        threading.Thread(target=self._boot_thread, daemon=True).start()
    def _mark(self, name): self.marks[name] = round(time.time() - self.t0, 1)
    def _boot_thread(self):
        try:
            ov, info = run_overlay(self.env, self.brand); self.coding_info = info
            for w in info[2]: self.con.append('[idemu] codificação: ' + w)
            self.con.append('[idemu] codificação: %d valores do perfil, %d bytes mudados' % (info[0], info[1]))
            base = open(os.path.join(OUT, 'initrd.img'), 'rb').read(); base += b'\0' * ((4 - len(base) % 4) % 4)   # o 2º arquivo só a partir de 4 bytes
            initrd = os.path.join(self.run, 'initrd.img'); open(initrd, 'wb').write(base + ov)
            self.ipu = IpuLink(self.run, os.path.join(self.logd, 'ipu.log')); self.ipu.start()
            gsock = os.path.join(self.run, 'gl.sock'); con = os.path.join(self.run, 'con.sock'); mon = os.path.join(self.run, 'mon.sock')
            dport = ipc.free_port()                                  # log DLT do guest (dlt-daemon, porta 3490) -> logs/dlt.log
            self.dlt = dlt.DltReader(dport, os.path.join(self.logd, 'dlt.log'))
            gl_ok = os.path.isfile(GLHOST) and not os.environ.get('IDEMU_ENTRYEVO_NOGL')
            if gl_ok:
                self.step = 'Iniciando o renderizador'; self.pct = 4
                genv = dict(os.environ, GLHOST_SOCK=gsock, GLHOST_CTL=self.run, GLHOST_FRAME=self.frame_path,
                            GLHOST_SHIDX=os.path.join(ROOT, 'bin', 'shader_index.txt'), GLHOST_GLSLDIR=os.path.join(ROOT, 'bin', 'glsl'))
                hl = open(os.path.join(self.logd, 'renderer.log'), 'wb')
                self._spawn('gl', [GLHOST], stdout=hl, stderr=hl, env=genv)
                for _ in range(100):
                    if os.path.exists(gsock) or self.gl.poll() is not None: break
                    time.sleep(0.05)
            args = 'console=ttyAMA0 rw loglevel=4 idemu.date=%s' % time.strftime('%Y.%m.%d-%H:%M:%S', time.gmtime())
            cmd = [QEMU, '-M', 'virt', '-cpu', 'cortex-a15', '-smp', os.environ.get('IDEMU_ENTRYEVO_SMP', '2'), '-m', str(MEM_MB),
                   '-kernel', os.path.join(OUT, 'vmlinuz'), '-initrd', initrd, '-append', args,
                   '-drive', 'if=none,id=d,file=%s,format=raw,snapshot=on' % img_path(self.brand), '-device', 'virtio-blk-device,drive=d',
                   '-chardev', 'socket,id=ipuc,path=%s' % self.ipu.paths['ctrl'], '-chardev', 'socket,id=ipuh,path=%s' % self.ipu.paths['high'],
                   '-netdev', 'user,id=n,net=10.0.2.0/24,guestfwd=tcp:10.0.2.100:5701-chardev:ipuc,guestfwd=tcp:10.0.2.100:5702-chardev:ipuh,'
                              'hostfwd=tcp:127.0.0.1:%d-:3490' % dport,
                   '-device', 'virtio-net-device,netdev=n', '-display', 'none',
                   '-chardev', 'socket,id=con,path=%s,server=on,wait=on' % con, '-serial', 'chardev:con',
                   '-monitor', 'unix:%s,server,nowait' % mon]
            isock = os.path.join(self.run, 'inp.sock')
            cmd += ['-device', 'virtio-serial-device', '-chardev', 'socket,id=inp,path=%s,server=on,wait=off' % isock,
                    '-device', 'virtserialport,chardev=inp,name=idemu.input']
            if gl_ok and self.gl.poll() is None:
                cmd += ['-chardev', 'socket,id=gl,path=%s,reconnect-ms=500' % gsock, '-device', 'virtserialport,chardev=gl,name=idemu.gl']
            ql = open(os.path.join(self.logd, 'qemu.log'), 'wb')
            self.step = 'Iniciando o sistema da Entry Evo'; self.pct = 6
            self._spawn('q', cmd, stdin=subprocess.DEVNULL, stdout=ql, stderr=subprocess.STDOUT)
            threading.Thread(target=self._console_thread, args=(con,), daemon=True).start()
            self.dlt.start()
            end = time.time() + 600
            while not self.stop_ev.is_set():
                if self.q.poll() is not None: raise RuntimeError('o QEMU terminou (%s); veja logs/qemu.log e logs/console.log' % self.q.returncode)
                if self.state == 'booting':
                    self.pct = min(95, max(self.pct, 6 + int((time.time() - self.t0) * 88 / BOOT_ESTIMATE)))
                    if self.frame_seq() >= 1:
                        self._mark('running'); self.state = 'running'; self.pct = 100; self.step = ''
                    elif self.marks.get('hmi') and time.time() - self.t0 > 30 + self.marks['hmi'] and not gl_ok:
                        self.state = 'running'; self.pct = 100; self.step = 'HMI sem tela (sem glhost)'
                    elif time.time() > end: raise RuntimeError('o HMI não desenhou em 10 minutos; veja logs/console.log')
                else: self.frame_seq()
                time.sleep(0.25)
        except runtime.BootStopped: pass
        except Exception as e:
            if self.stop_ev.is_set(): return
            self.err = str(e); self.state = 'error'; self._kill_children()
    STEPS = [(b'Starting IDEmu network', 'Iniciando a rede do IDEmu'), (b'vMOST', 'Iniciando o vMOST'), (b'IDEMU-HMI start', 'Iniciando o HMI da Entry Evo'),
             (b'login:', 'Sistema no ar')]
    def _console_thread(self, path):
        s = None
        for _ in range(600):
            if self.stop_ev.is_set(): return
            try: s = ipc.connect_once(path); break
            except OSError: time.sleep(0.05)
        if s is None: return
        with self._con_lock: self._con = s
        log = open(os.path.join(self.logd, 'console.log'), 'wb'); tail = b''
        if self.mux is None:
            self.mux = runtime.ConsoleMux(os.path.join(self.run, 'shell.sock'), self._con_write); self.mux.start(); self._start_ssh(); self._start_sim()
        try:
            while not self.stop_ev.is_set():
                d = s.recv(4096)
                if not d: break
                log.write(d); log.flush(); tail = (tail + d)[-600:]
                if self.mux: self.mux.feed(d)
                if self.state == 'booting':
                    for k, txt in self.STEPS:
                        if k in tail: self.step = txt
                    if b'IDEMU-HMI start' in tail and 'hmi' not in self.marks: self._mark('hmi')
        except OSError: pass
        finally: log.close()
    def _con_write(self, d):
        with self._con_lock:
            if self._con:
                try: self._con.sendall(d)
                except OSError: pass
    def guest(self, cmd): self._con_write((cmd + '\n').encode())
    def run_guest(self, cmd, timeout=20.0):
        """Roda `cmd` no shell do guest (console serial, root já logado pelo idemu-diag) e devolve a saída."""
        import random
        mark = 'IDEMU_END_%d' % random.randint(0, 10 ** 9); path = os.path.join(self.logd, 'console.log')
        try: start = os.path.getsize(path)
        except OSError: start = 0
        self.guest('(%s) 2>&1; echo %s' % (cmd, mark)); t_end = time.time() + timeout; d = ''
        while time.time() < t_end:
            time.sleep(0.3)
            try:
                with open(path, 'rb') as f: f.seek(start); d = f.read().decode('latin1')
            except OSError: continue
            if d.count(mark) >= 2 or '\n' + mark in d:
                j = d.rfind(mark); d = d[:j]; k = d.find('echo ' + mark)
                return (d[d.find('\n', k) + 1:] if k >= 0 else d).replace('\r', '').strip('\n')
        return d.replace('\r', '')
    def _kill_children(self):
        with self._con_lock: s, self._con = self._con, None
        i, self._inp = getattr(self, '_inp', None), None
        if i is not None:
            try: i.close()
            except OSError: pass
        if s is not None:
            try: s.close()
            except OSError: pass
        if self.ipu: self.ipu.close(); self.ipu = None
        d, self.dlt = getattr(self, 'dlt', None), None
        if d: d.close()
        runtime.Runtime._kill_children(self)
    def status(self):
        s = runtime.Runtime.status(self); s['kind'] = self.kind; s['disp'] = list(self.disp); s['hmi_exits'] = 0
        s['ipu_frames'] = self.ipu.frames if self.ipu else 0; s['dlt_messages'] = self.dlt.count if getattr(self, 'dlt', None) else 0
        return s
    def snapshot_info(self): return {'valid': False, 'size': 0, 'enabled': False}
    def drop_snapshot(self): pass
    # ---------- entrada: linhas para o compositor do guest (idemu-wl) pela porta virtio-serial idemu.input ----------
    #   "d X Y" / "m X Y" / "u" viram wl_pointer, "k CÓDIGO 0|1" wl_keyboard. O controlador de verdade da Entry Evo chega pelo vMOST (IPU) e
    #   ainda não é emulado; as teclas usam o mapa do HMI do iDrive 7 (mgu7.KEYS), que é da mesma família.
    def send_cmd(self, line):
        with self._cmd_lock:
            s = getattr(self, '_inp', None)
            if s is None:
                try: s = self._inp = ipc.connect_once(os.path.join(self.run, 'inp.sock'))
                except OSError: return
            try: s.sendall((line + '\n').encode())
            except OSError: self._inp = None
    def touch(self, x, y, down, move=False):
        w, h = self.disp; x = max(0, min(w - 1, int(x))); y = max(0, min(h - 1, int(y)))
        if move: self.send_cmd('m %d %d' % (x, y)); return
        if down: self._t_down = time.time(); self.send_cmd('d %d %d' % (x, y)); return
        wait = getattr(self, '_t_down', 0) + 0.09 - time.time()
        if wait > 0: time.sleep(wait)
        self.send_cmd('u')
    def key(self, code, val):
        from . import mgu7
        lk = code - 1000 if code >= 1000 else mgu7.KEYS.get(code)
        if lk: self.send_cmd('k %d %d' % (lk, 1 if val else 0))
    def rotor(self, delta):
        from . import mgu7
        for _ in range(min(abs(int(delta)), 20)):
            k = mgu7.KEY_ROTOR_RIGHT if delta > 0 else mgu7.KEY_ROTOR_LEFT; self.key(k, 1); self.key(k, 0)
