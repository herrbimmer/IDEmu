"""Entry Evo (EntryNav2): lista ou extrai o arquivo APN dentro de um swfl_*.bin. Só lê o pacote; nada do firmware é executado.

  python3 -I idemu/apn.py list <swfl.bin> [filtro]           uma linha por entrada: tipo, flags, modo, tamanho, caminho
  python3 -I idemu/apn.py extract <swfl.bin> <pasta> [prefixo]

Registro: cabeçalho de 96 bytes [u16 índice][u8 flags][u8 tipo][u16 tamanho do nome com NUL][u16 tamanho do destino de um link]
[...][u32 @12 tamanho gravado][u32 @16 tamanho original] ... modo u16 @68, depois o caminho, depois os dados.
Tipos: 0x11 gravado, 0x12 zlib, 0x21 o registro de montagem do próprio arquivo (dados = o dispositivo, tamanho em +8), 0x41 ponto de
montagem, 0x81 link físico (dados = destino). flags 0x10 primeiro pedaço, 0x40 continuação (acrescenta). Links simbólicos: modo
S_IFLNK, dados = destino + NUL. Os caminhos começam com /tmp/rootfs/ (a raiz do sistema).
Ao extrair, um ponto de montagem vira pasta, e um arquivo ou link de mesmo nome que vem depois a substitui (o ponto de montagem de um
arquivo isolado)."""
import mmap, os, stat, sys, zlib

MAGIC = b"APN#$%&@@"


def records(buf, base):
    off = base + 0x40
    n = len(buf)
    while off + 96 <= n:
        h = buf[off:off + 96]
        idx = int.from_bytes(h[0:2], "little")
        flags, typ = h[2], h[3]
        nlen = int.from_bytes(h[4:6], "little")
        stored = int.from_bytes(h[12:16], "little")
        orig = int.from_bytes(h[16:20], "little")
        mode = int.from_bytes(h[68:70], "little")
        if nlen == 0 or nlen > 4096 or (idx == 0 and typ != 0x21):
            return
        name = bytes(buf[off + 96:off + 96 + nlen]).split(b"\0")[0].decode("utf-8", "replace")
        dstart = off + 96 + nlen
        if typ == 0x21:
            stored = int.from_bytes(h[8:12], "little")
        if typ == 0x41:
            stored = 0
        if int.from_bytes(h[6:8], "little"):
            stored = int.from_bytes(h[6:8], "little")
        yield dict(idx=idx, flags=flags, typ=typ, mode=mode, stored=stored, orig=orig, name=name, data=(dstart, dstart + stored))
        off = dstart + stored


def find_base(buf):
    i = buf.find(MAGIC)
    if i < 0:
        raise ValueError("sem arquivo APN neste pacote")
    return i


def strip(name):
    for p in ("/tmp/rootfs/", "/tmp/rootfs"):
        if name.startswith(p):
            return name[len(p):]
    return name.lstrip("/")


def _safe(out, rel):
    """Destino dentro de `out` (um nome com .. ou absoluto não sai da pasta)."""
    dst = os.path.normpath(os.path.join(out, rel))
    if dst != out and not dst.startswith(out + os.sep):
        raise ValueError("caminho fora da pasta: %r" % rel)
    return dst


def extract(path, out, prefix="", log=None):
    """Extrai o APN de `path` em `out` (acrescenta a uma raiz já existente). Devolve o número de entradas gravadas."""
    out = os.path.abspath(out)
    with open(path, "rb") as f:
        buf = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        base = find_base(buf)
        links, n = [], 0
        for r in records(buf, base):
            rel = strip(r["name"])
            if r["typ"] == 0x21 or not rel:
                continue
            if prefix and not ("/" + rel).startswith(prefix):
                continue
            dst = _safe(out, rel)
            a, b = r["data"]
            mode = r["mode"]
            if r["typ"] == 0x41 or stat.S_ISDIR(mode):
                if not os.path.islink(dst):
                    os.makedirs(dst, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            data = bytes(buf[a:b])
            if r["typ"] == 0x12:
                data = zlib.decompress(data)
            if r["typ"] == 0x81:
                links.append((data.split(b"\0")[0].decode(), dst))
                continue
            if os.path.isdir(dst) and not os.path.islink(dst):
                try:
                    os.rmdir(dst)          # ponto de montagem de um arquivo isolado: vira o arquivo
                except OSError:
                    continue
            if stat.S_ISLNK(mode):
                if os.path.lexists(dst):
                    os.remove(dst)
                os.symlink(data.split(b"\0")[0].decode(), dst)
                n += 1
                continue
            if os.path.islink(dst):
                os.remove(dst)
            with open(dst, "ab" if r["flags"] & 0x40 else "wb") as o:
                o.write(data)
            os.chmod(dst, (mode & 0o7777) | 0o600 if mode & 0o777 else 0o644)
            n += 1
        for target, dst in links:
            src = os.path.join(out, strip(target))
            if os.path.exists(src) and not os.path.lexists(dst):
                os.link(src, dst)
                n += 1
        buf.close()
    if log:
        log("%s: %d entradas" % (os.path.basename(path), n))
    return n


def main(argv):
    cmd, path = argv[1], argv[2]
    if cmd == "list":
        flt = argv[3] if len(argv) > 3 else ""
        with open(path, "rb") as f:
            buf = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            for r in records(buf, find_base(buf)):
                if flt in r["name"]:
                    print("%02x %02x %06o %10d %s" % (r["typ"], r["flags"], r["mode"], r["orig"], r["name"]))
        return 0
    if cmd == "extract":
        n = extract(path, argv[3], argv[4] if len(argv) > 4 else "")
        print("%s: %d entradas" % (os.path.basename(path), n))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
