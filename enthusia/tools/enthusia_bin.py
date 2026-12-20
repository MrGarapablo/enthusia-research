#!/usr/bin/env python3
"""Lector de los volúmenes de Enthusia Professional Racing (PS2, SLUS-20967).

El disco (ISO9660) solo trae el ejecutable, unos IRX y dos ficheros:
  /ENTHUSIA/D000.BIN  (16320 bytes) tabla de 4080 u32 = sector (2048 B) de inicio de cada entrada en D001.BIN
  /ENTHUSIA/D001.BIN  (1,9 GB) datos; la entrada i ocupa [t[i], t[i+1]) sectores; t[i]==t[i+1] = hueco

Uso:
  enthusia_bin.py ISO ls                    lista las entradas con su firma
  enthusia_bin.py ISO extract SALIDA [i..]  vuelca todas (o las indicadas) en SALIDA/NNNN_firma.bin
  enthusia_bin.py ISO map INDICE            muestra los pares de secciones
"""
import os, struct, sys

SECTOR = 2048


def iso_find(f, path):
    """Busca un fichero en el ISO9660 y devuelve (lba, tamaño)."""
    f.seek(16 * SECTOR)
    pvd = f.read(SECTOR)
    root = pvd[156:190]
    lba, ln = struct.unpack('<I', root[2:6])[0], struct.unpack('<I', root[10:14])[0]
    for part in path.strip('/').split('/'):
        f.seek(lba * SECTOR)
        data = f.read(ln)
        p, found = 0, None
        while p < len(data):
            l = data[p]
            if l == 0:
                p = (p // SECTOR + 1) * SECTOR
                continue
            rec = data[p:p + l]
            p += l
            name = rec[33:33 + rec[32]].decode('latin1').split(';')[0]
            if name.upper() == part.upper():
                found = (struct.unpack('<I', rec[2:6])[0], struct.unpack('<I', rec[10:14])[0])
                break
        if not found:
            raise SystemExit('no encuentro ' + part)
        lba, ln = found
    return lba, ln


class Enthusia:
    def __init__(self, iso):
        self.f = open(iso, 'rb')
        l0, n0 = iso_find(self.f, '/ENTHUSIA/D000.BIN')
        self.base, _ = iso_find(self.f, '/ENTHUSIA/D001.BIN')
        self.f.seek(l0 * SECTOR)
        d = self.f.read(n0)
        self.table = struct.unpack('<%dI' % (len(d) // 4), d)

    def entries(self):
        t = self.table
        return [(i, t[i], t[i + 1] - t[i]) for i in range(len(t) - 1) if t[i + 1] > t[i]]

    def read(self, i):
        t = self.table
        self.f.seek((self.base + t[i]) * SECTOR)
        return self.f.read((t[i + 1] - t[i]) * SECTOR)


def sig(b):
    s = b[:4]
    if s == b'\x87\xfc\x00\x10':
        return 'RELOC'  # contenedor 0x1000FC87 (coches, circuitos, menús)
    if all(32 <= c < 127 for c in s):
        return s.decode().strip()
    return s.hex()


def reloc_sections(b, start=0, size=None):
    """Secciones (offset absoluto en b, tamaño) según SLUS_209.67:0x27e950."""
    end = len(b) if size is None else start + size
    if start < 0 or end > len(b) or end - start < 12:
        raise ValueError("Contenedor truncado")
    magic, reserved, count = struct.unpack_from('<III', b, start)
    if magic != 0x1000fc87 or reserved != 0:
        raise ValueError("Firma de contenedor no compatible")
    if count > (end-start-12)//8:
        raise ValueError("Tabla de secciones truncada")
    sections = []
    for i in range(count):
        offset, length = struct.unpack_from('<II', b, start + 12 + i*8)
        if offset > end-start or length > end-start-offset:
            raise ValueError(f"Sección {i} fuera del contenedor")
        sections.append((start + offset, length))
    return sections


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    e = Enthusia(sys.argv[1])
    if sys.argv[2] == 'ls':
        for i, off, n in e.entries():
            print(f'{i:5d} sector={off:7d} sectores={n:6d} {sig(e.read(i)[:4])}')
    elif sys.argv[2] == 'extract':
        out = sys.argv[3]
        os.makedirs(out, exist_ok=True)
        want = {int(x) for x in sys.argv[4:]}
        for i, off, n in e.entries():
            if want and i not in want:
                continue
            b = e.read(i)
            open(os.path.join(out, f'{i:04d}_{sig(b[:4])}.bin'), 'wb').write(b)
    elif sys.argv[2] == 'map':
        index = int(sys.argv[3])
        for i, (off, size) in enumerate(reloc_sections(e.read(index))):
            print(f'{i}: offset=0x{off:x} tamaño=0x{size:x}')
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
