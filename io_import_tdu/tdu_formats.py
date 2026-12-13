"""Readers for Test Drive Unlimited (2006) vehicle files.

Pure Python (struct only), no Blender dependency, so it can be tested
outside Blender.  Formats covered:

  .bnk   bank container (holds all of the files below)
  .3DG   geometry      (GEOA / GEOM / PRIM, VBA / DXVB, IBA / DXIB)
  .3DD   scene         (MBNA material banks, OBJA objects, INSA instances, HIEA hierarchy)
  .2DM   materials     (LAYA layers, PARA shader params, MATA materials)
  .2DB   textures      (BMAP header + raw DXT data -> converted to DDS)

All pointers inside the files are absolute file offsets (patched through
the REAL relocation table by the game; we can use them as they are).
"""

import struct
import os

# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------

_u32 = struct.Struct('<I')
_u16 = struct.Struct('<H')


def u32(d, o):
    return _u32.unpack_from(d, o)[0]


def u16(d, o):
    return _u16.unpack_from(d, o)[0]


def walk_chunks(d, start, end):
    """Yield (offset, tag, size, header_size) for sibling chunks.

    Chunk header: tag[4], 0, total size, header size.  Containers use a
    header size of 0x10 and have their children right after it.
    """
    o = start
    while o + 16 <= end:
        tag = d[o:o + 4]
        size = u32(d, o + 8)
        hs = u32(d, o + 12)
        if size == 0 or tag == b'\0\0\0\0':
            break
        yield o, tag, size, hs
        o += size


def find_chunk(d, tag, start=0x10, end=None):
    for o, t, size, hs in walk_chunks(d, start, len(d) if end is None else end):
        if t == tag:
            return o, size, hs
    return None


def children(d, chunk_off):
    size = u32(d, chunk_off + 8)
    hs = u32(d, chunk_off + 12)
    return walk_chunks(d, chunk_off + hs, chunk_off + size)


def read_hash(d, hash_off):
    """HASH chunk: 16-byte entries name[8], offset, 0.

    Returns list of (entry_offset, raw_name, target_offset).
    """
    size = u32(d, hash_off + 8)
    out = []
    for p in range(hash_off + 0x10, hash_off + size, 16):
        out.append((p, d[p:p + 8], u32(d, p + 8)))
    return out


def file_info(d):
    """Common 16-byte file header: version, flags, size, extension."""
    ver, flags, size = struct.unpack_from('<III', d, 0)
    return ver, flags, size, d[12:16]


# ---------------------------------------------------------------------------
# names: 8 bytes, longer names folded by byte-wise addition (byte[i%8] += c)
# ---------------------------------------------------------------------------

_VALID = set(b'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.')

_VOCAB = set('''
D L R F B FL FR RL RR LR HR MR KIT PLATE RV WND DOOR BOTTOM BODY COCK GEAR
STEER RADIO SEAT DVRSEAT PSGSEAT FOOT PSGFOOT DVRFOOT HAND BACK EXHAUST EXH
FX SCENE01 CAR SHADOW SPLANE INT LGT FLIGHT WIPER WLR DISC SPRG FORK STIR
STIRRUP BRAKE RIM TIRE WHEEL DS CA FA HBK REFLECTION GLOSSLIGHT TEXLIGHT
DETAIL DETAIL2 NORMAL COLOR GLOSS SHADOW PAINT MATERIAL NOISE CUBEMAP LIGHT
GLASS BLACK SILVER CHROME LOGO MIRROR HOOD TRUNK SPOILER BUMPER GRILL
ENGINE DASH PEDAL SHIFT MIRR ANTENNA ROOF CAGE
'''.split())


def fold_name(name):
    b = bytearray(8)
    for i, c in enumerate(name.encode('latin1')):
        b[i % 8] = (b[i % 8] + c) & 255
    return bytes(b)


def _suffixes():
    sides = ['L', 'R', 'F', 'B', 'FL', 'FR', 'RL', 'RR', 'LR', 'HR']
    s = set()
    for a in sides:
        s |= {a, '_' + a}
    for a in ('LR', 'HR'):
        for b in ('L', 'R', 'FL', 'FR', 'RL', 'RR'):
            s |= {a + '_' + b, '_' + a + '_' + b, b + '_' + a, '_' + b + '_' + a}
    for i in range(10):
        s |= {str(i), '_' + str(i)}
    for w in ('ION', 'ON', 'HT', 'GHT', 'IGHT'):  # REFLECTION, GLOSSLIGHT, TEXLIGHT
        s.add(w)
    return sorted(s, key=len)


_SUFFIXES = _suffixes()


class NameResolver:
    """Turns raw 8-byte names into readable strings.

    Exact matches come from a dictionary of known full names (file names
    from the bank, an optional user strings file, built-in words).  Other
    folded names are guessed by trying likely overflow suffixes and scoring
    the result against a vocabulary.
    """

    def __init__(self, known=()):
        self.exact = {}
        for w in list(_VOCAB) + list(known):
            self.add(w)

    def add(self, full):
        full = full.upper()
        if len(full) > 8:
            self.exact.setdefault(fold_name(full), full)

    def add_file(self, path):
        with open(path, 'r', encoding='latin1') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith(('#', ';')):
                    self.add(line)

    @staticmethod
    def _score(cand):
        """Number of vocabulary tokens; None if any token is unknown."""
        parts = [p for p in cand.replace('-', '_').split('_') if p]
        for p in parts:
            if p not in _VOCAB and not p.isdigit():
                return None
        return sum(len(p) for p in parts if p in _VOCAB)

    def __call__(self, raw):
        try:
            return self._resolve(bytes(raw))
        except Exception:                  # a name must never break an import
            return self._fallback(bytes(raw))

    @staticmethod
    def _fallback(raw):
        raw = raw.rstrip(b'\0')
        return ''.join(chr(c) if 32 <= c < 127 else '#' for c in raw) or '#'

    def _resolve(self, raw):
        raw = raw.split(b'\0', 1)[0] if b'\0' in raw.rstrip(b'\0') else raw.rstrip(b'\0')
        # plain readable names (any printable ASCII, also lower case / spaces
        # as written by ZModeler) are used as they are; folded names have
        # bytes >= 0x80 where characters were added together
        if all(32 <= c < 127 for c in raw):
            return raw.decode('latin1')
        hit = self.exact.get(raw.ljust(8, b'\0')[:8])
        if hit:
            return hit
        best, best_sc = None, None
        for s in _SUFFIXES:
            k = len(s)
            if k > len(raw):
                continue
            sb = s.encode()
            pre = bytes((raw[i] - sb[i]) & 255 for i in range(k))
            if all(c in _VALID for c in pre) and all(c in _VALID for c in raw[k:]):
                cand = (pre + raw[k:] + sb).decode('latin1')
                sc = self._score(cand)
                if sc is not None and (best_sc is None or sc > best_sc):
                    best, best_sc = cand, sc
        if best is not None:
            return best
        return self._fallback(raw)


# ---------------------------------------------------------------------------
# .bnk container
# ---------------------------------------------------------------------------

class Bank:
    """TDU1 bank: header, file table, name tree, order table, data."""

    def __init__(self, data):
        d = self.data = data
        if d[8:12] != b'KNAB':
            raise ValueError('not a TDU .bnk file (KNAB magic missing)')
        count = u32(d, 0x28)
        sec_files, sec_types, sec_names, sec_order = struct.unpack_from('<4I', d, 0x30)
        table = [struct.unpack_from('<II', d, sec_files + 8 + i * 16) for i in range(count)]
        names = []
        self._parse_tree(d, sec_names + 8, '', names)
        order = list(d[sec_order + 8:sec_order + 8 + count])
        self.files = {}
        for i, path in enumerate(names):
            idx = order[i] if i < len(order) else i
            off, size = table[idx]
            self.files[path] = (off, size)

    def _parse_tree(self, d, o, prefix, out):
        """Node: [0x100-len][child count][name]; file leaf: [len][name]."""
        b = d[o]
        if b >= 0x80:
            n = 0x100 - b
            cnt = d[o + 1]
            name = d[o + 2:o + 2 + n].decode('latin1')
            o += 2 + n
            if name.startswith('.'):          # extension node: children are files
                for _ in range(cnt):
                    ln = d[o]
                    out.append(prefix + d[o + 1:o + 1 + ln].decode('latin1') + name)
                    o += 1 + ln
                return o
            sub = prefix + name + '/'
            for _ in range(cnt):
                o = self._parse_tree(d, o, sub, out)
            return o
        ln = b
        out.append(prefix + d[o + 1:o + 1 + ln].decode('latin1'))
        return o + 1 + ln

    def get(self, path):
        off, size = self.files[path]
        return self.data[off:off + size]

    def find(self, ext):
        ext = ext.lower()
        return [p for p in self.files if p.lower().endswith(ext)]


# ---------------------------------------------------------------------------
# .3DG geometry
# ---------------------------------------------------------------------------

# vertex element type -> byte size (positions are always first, float3)
ELEM_SIZE = {9: 4, 2: 4, 0: 4, 12: 8, 22: 4, 17: 4}
# slot order in the 7-entry descriptor
SLOT_NAMES = ('normal', 'color', 'unknown2', 'uv', 'tangent', 'binormal', 'unknown6')


def dec3n(v):
    def s10(x):
        x &= 0x3FF
        return (x - 0x400 if x & 0x200 else x) / 511.0
    return (s10(v), s10(v >> 10), s10(v >> 20))


class Prim:
    __slots__ = ('material', 'positions', 'normals', 'colors', 'uvs', 'triangles')

    def has_valid_normals(self):
        """Stored normals exist and are unit length (flare sprites store
        something else in that stream)."""
        if not self.normals:
            return False
        for x, y, z in self.normals[:16]:
            if abs(x * x + y * y + z * z - 1.0) > 0.1:
                return False
        return True


def strip_to_triangles(idx):
    tris = []
    for i in range(len(idx) - 2):
        a, b, c = idx[i], idx[i + 1], idx[i + 2]
        if a == b or b == c or a == c:
            continue
        tris.append((a, b, c) if (i & 1) == 0 else (a, c, b))
    return tris


def read_prim(d, o):
    ib_off, vb_off = struct.unpack_from('<II', d, o + 0x18)
    p = Prim()
    p.material = u16(d, o + 0x2A)
    nv = u32(d, o + 0x34)
    ni = u32(d, o + 0x3C)
    desc = [(d[o + 0x44 + i * 4], d[o + 0x45 + i * 4]) for i in range(7)]

    base = vb_off + 0x50
    pos = list(struct.iter_unpack('<3f', d[base:base + nv * 12]))
    cur = base + nv * 12
    p.positions = pos
    p.normals = None
    p.colors = None
    p.uvs = []
    for slot, (count, etype) in enumerate(desc):
        size = ELEM_SIZE.get(etype, 4)
        for _ in range(count):
            blob = d[cur:cur + nv * size]
            if slot == 0:
                p.normals = [dec3n(v) for (v,) in struct.iter_unpack('<I', blob)]
            elif slot == 1:
                p.colors = [((v >> 16) & 255, (v >> 8) & 255, v & 255, (v >> 24) & 255)
                            for (v,) in struct.iter_unpack('<I', blob)]
            elif slot == 3:
                p.uvs.append(list(struct.iter_unpack('<2f', blob)))
            cur += nv * size

    ib = ib_off + 0x50
    idx = struct.unpack_from('<%dH' % ni, d, ib)
    p.triangles = strip_to_triangles(idx)
    return p


def read_3dg(d, names):
    """Returns {geom_name: [Prim, ...]}."""
    geoa = find_chunk(d, b'GEOA')
    if not geoa:
        raise ValueError('GEOA chunk not found in .3DG')
    hash_off = next(o for o, t, s, h in children(d, geoa[0]) if t == b'HASH')
    out = {}
    for _, raw, geom_off in read_hash(d, hash_off):
        if d[geom_off:geom_off + 4] != b'GEOM':
            continue
        prims = [read_prim(d, o) for o, t, s, h in children(d, geom_off) if t == b'PRIM']
        out[names(raw)] = prims
    return out


# ---------------------------------------------------------------------------
# .3DD scene
# ---------------------------------------------------------------------------

class Instance:
    __slots__ = ('name', 'matrix', 'object', 'materials', 'parent', 'offset')


def read_3dd(d, names):
    """Returns list of Instance in file order (parents before children)."""
    # material banks: offset -> [names]
    banks = {}
    mbna = find_chunk(d, b'MBNA')
    if mbna:
        for o, t, size, hs in children(d, mbna[0]):
            if t == b'MBNK':
                banks[o] = [names(d[p:p + 8]) for p in range(o + 0x10, o + size, 8)
                            if d[p:p + 8].strip(b'\0')]

    # objects: hash-entry offset -> object name
    objref = {}
    obja = find_chunk(d, b'OBJA')
    if obja:
        h = next(o for o, t, s, hs in children(d, obja[0]) if t == b'HASH')
        for ent, raw, _ in read_hash(d, h):
            objref[ent] = names(raw)

    insts = {}
    insa = find_chunk(d, b'INSA')
    h = next(o for o, t, s, hs in children(d, insa[0]) if t == b'HASH')
    for ent, raw, ins_off in read_hash(d, h):
        inst = Instance()
        inst.offset = ins_off
        inst.name = names(raw)
        inst.matrix = struct.unpack_from('<16f', d, ins_off + 0x10)
        inst.materials = banks.get(u32(d, ins_off + 0x54), [])
        inst.object = objref.get(u32(d, ins_off + 0x60))
        inst.parent = None
        insts[ins_off] = inst

    hiea = find_chunk(d, b'HIEA')
    if hiea:
        hie_to_ins = {}
        recs = [(o, u32(d, o + 0x14), u32(d, o + 0x1C))
                for o, t, s, hs in children(d, hiea[0]) if t == b'HIE.']
        for o, ins, parent in recs:
            hie_to_ins[o] = ins
        for o, ins, parent in recs:
            if ins in insts and parent in hie_to_ins:
                insts[ins].parent = insts.get(hie_to_ins[parent])
        order = [insts[ins] for o, ins, parent in recs if ins in insts]
        rest = [i for i in insts.values() if i not in order]
        return order + rest
    return list(insts.values())


# ---------------------------------------------------------------------------
# .2DM materials
# ---------------------------------------------------------------------------

class Layer:
    """One texture slot of a LAY. record (0x20 bytes)."""
    __slots__ = ('index', 'kind', 'kind_raw', 'texture', 'texture_raw', 'settings')


class Param:
    """One PAR. shader parameter: id, type, float4 value."""
    __slots__ = ('pid', 'ptype', 'size', 'value')


class Material:
    """Everything from MAT. / PAR. / LAY., decoded and raw.

    MAT. colour block follows D3DMATERIAL9: Diffuse, Ambient, Specular,
    Emissive (float4 each).  Specular power lives in PAR param 0x1B.
    Render states at MAT+0x20: byte 7 = alpha-test reference,
    byte 8 = source blend, byte 9 = destination blend (D3DBLEND values).
    """
    __slots__ = ('name', 'name_raw', 'diffuse', 'ambient', 'specular', 'emissive',
                 'states', 'shader_id', 'par_header', 'par_flags', 'params',
                 'lay_header', 'layers', 'raw_mat', 'raw_par', 'raw_lay', 'layers_compat')

    @property
    def src_blend(self):
        return self.states[8]

    @property
    def dst_blend(self):
        return self.states[9]

    @property
    def alpha_ref(self):
        return self.states[7]

    def param(self, pid, default=None):
        for p in self.params:
            if p.pid == pid:
                return p.value
        return default

    def zmodeler_tags(self):
        """ZModeler 2 filter option tags, derived from the data.

        The filter reads these from the material name ("NAME (BMP LIT)") on
        export to pick the shader template; the game only stores shader id,
        flags and slot layout.  Mapping (from the filter's code and error
        messages, checked against the CLK_55 data):
          BMP  normal map in slot 1 (normal-mapped shader)
          LIT  condition-light texture (TEXLIGHT: lights on / off)
          GLT  gloss-light texture (GLOSSLIGHT)
          CLR  colour-layer shader (flares, shadows, LOD wheels)
          PNT  takes the car paint colour (PAR flag byte 0x28; name PAINT* implies it)
        """
        kinds = {L.kind.upper(): L.texture for L in self.layers}
        tags = []
        if kinds.get('NORMAL'):
            tags.append('BMP')
        if kinds.get('TEXLIGHT'):
            tags.append('LIT')
        if kinds.get('GLOSSLIGHT'):
            tags.append('GLT')
        if 'COLOR' in kinds:
            tags.append('CLR')
        if len(self.par_flags) > 0x28 and self.par_flags[0x28] and 'PAINT' not in self.name.upper():
            tags.append('PNT')
        return tags

    @property
    def power(self):
        v = self.param(PARAM_POWER)
        return v[0] if v else None


D3DBLEND = {1: 'ZERO', 2: 'ONE', 3: 'SRCCOLOR', 4: 'INVSRCCOLOR', 5: 'SRCALPHA',
            6: 'INVSRCALPHA', 7: 'DESTALPHA', 8: 'INVDESTALPHA', 9: 'DESTCOLOR',
            10: 'INVDESTCOLOR', 11: 'SRCALPHASAT'}
PARAM_POWER = 0x1B
PARAM_REFLECTION = 0x3E
# best guesses only; ids are what the file stores
PARAM_NAMES = {0x1B: 'specular power', 0x3E: 'reflection: intensity, fresnel power, fresnel min, ?', 0x7A: 'shader-specific (paint: tint colour; flares: params)',
               0x7B: 'reflection colour (?)', 0x7C: 'reflection strength (?)',
               0x82: 'unknown 0x82', 0x83: 'unknown 0x83', 0x84: 'unknown 0x84',
               0xD5: 'multiplier (?)', 0x4E: 'multiplier (?)', 0xCA: 'colour (?)'}


def read_2dm(d, names):
    """Returns {material_name: Material}."""
    out = {}
    mata = find_chunk(d, b'MATA')
    if not mata:
        return out
    h = next(o for o, t, s, hs in children(d, mata[0]) if t == b'HASH')
    for _, raw, m in read_hash(d, h):
        mat = Material()
        mat.name = names(raw)
        mat.name_raw = bytes(raw)
        msize = u32(d, m + 8)
        mat.raw_mat = bytes(d[m:m + msize])
        mat.states = bytes(d[m + 0x20:m + 0x30])
        mat.diffuse = struct.unpack_from('<4f', d, m + 0xA0)
        mat.ambient = struct.unpack_from('<4f', d, m + 0xB0)
        mat.specular = struct.unpack_from('<4f', d, m + 0xC0)
        mat.emissive = struct.unpack_from('<4f', d, m + 0xD0)
        mat.params, mat.layers = [], []
        mat.shader_id = mat.par_header = mat.par_flags = mat.lay_header = b''
        mat.raw_par = mat.raw_lay = b''
        par = u32(d, m + 0xE0)
        if par and d[par:par + 4] == b'PAR.':
            psize = u32(d, par + 8)
            mat.raw_par = bytes(d[par:par + psize])
            mat.par_header = bytes(d[par + 0x10:par + 0x18])
            mat.shader_id = bytes(d[par + 0x18:par + 0x20])
            mat.par_flags = bytes(d[par + 0x20:par + 0x50])
            cnt = u32(d, par + 0x50)
            for i in range(cnt):
                e = par + 0x60 + i * 16
                prm = Param()
                prm.pid, prm.ptype, prm.size = struct.unpack_from('<3I', d, e)
                prm.value = struct.unpack_from('<4f', d, par + 0x60 + cnt * 16 + i * 16)
                mat.params.append(prm)
            lay = u32(d, par + 0x54)
            if lay and d[lay:lay + 4] == b'LAY.':
                mat.raw_lay = bytes(d[lay:lay + u32(d, lay + 8)])
                mat.lay_header = bytes(d[lay + 0x10:lay + 0x20])
                for sl in range(8):
                    so = lay + 0x20 + sl * 0x20
                    kind = d[so:so + 8]
                    if not d[so:so + 32].strip(b'\0'):
                        continue                      # completely empty slot
                    L = Layer()
                    L.index = sl
                    L.kind_raw = bytes(kind)
                    L.kind = names(kind) if kind.strip(b'\0') else ''
                    L.texture_raw = bytes(d[so + 8:so + 16])
                    L.texture = names(L.texture_raw) if L.texture_raw.strip(b'\0') else ''
                    L.settings = bytes(d[so + 16:so + 32])
                    mat.layers.append(L)
        mat.layers_compat = [(L.kind, L.texture) for L in mat.layers if L.kind]
        out[mat.name] = mat
    return out


# ---------------------------------------------------------------------------
# .2DB textures -> DDS
# ---------------------------------------------------------------------------

_FOURCC = {0x33: b'DXT1', 0x35: b'DXT3', 0x37: b'DXT5'}


def _mip_bytes(w, h, block):
    return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * block


def is_cubemap(d):
    """Cube textures: face count 6 at 0x2C, flag 0x40 in the byte at 0x30."""
    return u16(d, 0x2C) == 6 or bool(d[0x30] & 0x40)


def texture_info(d):
    """(name, width, height, mips, kind) of a .2DB.

    kind is 'DXT1' / 'DXT3' / 'DXT5' or 'ARGB8' (uncompressed 32 bit,
    B,G,R,A in memory; used for normal maps).  The dword at 0x40 is the
    bit depth x 256 (0x400 = 4 bpp, 0x800 = 8 bpp, 0x2000 = 32 bpp).
    """
    if d[12:16].upper() != b'.2DB' or d[16:20] != b'BMAP':
        raise ValueError('not a .2DB texture')
    name = d[0x20:0x28].rstrip(b'\0').decode('latin1')
    w, h = struct.unpack_from('<HH', d, 0x28)
    mips = max(1, d[0x2E])
    fmt = d[0x3C]
    bpp = u32(d, 0x40) >> 8
    if bpp == 32:
        kind = 'ARGB8'
    elif bpp == 4:
        kind = 'DXT1'
    elif bpp == 8:
        kind = _FOURCC.get(fmt, b'DXT5').decode()
    elif fmt in _FOURCC:
        kind = _FOURCC[fmt].decode()
    else:
        raise ValueError('unknown 2DB format 0x%02X (%d bpp) in %s' % (fmt, bpp, name))
    return name, w, h, mips, kind


def _chain(w, h, mips, kind, limit):
    total, n, mw, mh = 0, 0, w, h
    for _ in range(mips):
        sz = mw * mh * 4 if kind == 'ARGB8' else _mip_bytes(mw, mh, 8 if kind == 'DXT1' else 16)
        if total + sz > limit:
            break
        total += sz
        n += 1
        mw, mh = max(1, mw // 2), max(1, mh // 2)
    return total, n


def _dds(w, h, kind, n, data, cube=False):
    if kind == 'ARGB8':
        flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x8 | (0x20000 if n > 1 else 0)
        hdr = struct.pack('<4s7I44x', b'DDS ', 124, flags, h, w, w * 4, 0, n)
        pf = struct.pack('<2I4s5I', 32, 0x41, b'\0\0\0\0', 32,
                         0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    else:
        block = 8 if kind == 'DXT1' else 16
        flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000 | (0x20000 if n > 1 else 0)
        hdr = struct.pack('<4s7I44x', b'DDS ', 124, flags, h, w, _mip_bytes(w, h, block), 0, n)
        pf = struct.pack('<2I4s5I', 32, 0x4, kind.encode(), 0, 0, 0, 0, 0)
    caps1 = 0x1000 | (0x400008 if n > 1 else 0) | (0x8 if cube else 0)
    caps2 = 0xFE00 if cube else 0          # CUBEMAP + all six faces
    return hdr + pf + struct.pack('<5I', caps1, caps2, 0, 0, 0) + data


def cube_faces(d):
    """Six single-level 2D DDS images (+X,-X,+Y,-Y,+Z,-Z; D3D order) of a
    cube 2DB.  Faces are stored one after another, each with its mip chain."""
    name, w, h, mips, kind = texture_info(d)
    payload = d[0x50:]
    chain, _ = _chain(w, h, mips, kind, len(payload) // 6)
    top, _ = _chain(w, h, 1, kind, chain)
    return [_dds(w, h, kind, 1, payload[f * chain:f * chain + top]) for f in range(6)]


def convert_2db(d):
    """Returns (texture_name, dds_bytes).  Pixel data is copied unchanged;
    cube textures become cube DDS files."""
    name, w, h, mips, kind = texture_info(d)
    payload = d[0x50:]
    if is_cubemap(d):
        chain, n = _chain(w, h, mips, kind, len(payload) // 6)
        return name, _dds(w, h, kind, n, payload[:chain * 6], cube=True)
    total, n, mw, mh = 0, 0, w, h
    for _ in range(mips):
        if kind == 'ARGB8':
            sz = mw * mh * 4
        else:
            sz = _mip_bytes(mw, mh, 8 if kind == 'DXT1' else 16)
        if total + sz > len(payload):
            break
        total += sz
        n += 1
        mw, mh = max(1, mw // 2), max(1, mh // 2)
    if kind == 'ARGB8':
        flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x8 | (0x20000 if n > 1 else 0)
        hdr = struct.pack('<4s7I44x', b'DDS ', 124, flags, h, w, w * 4, 0, n)
        pf = struct.pack('<2I4s5I', 32, 0x41, b'\0\0\0\0', 32,
                         0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    else:
        block = 8 if kind == 'DXT1' else 16
        flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000 | (0x20000 if n > 1 else 0)
        hdr = struct.pack('<4s7I44x', b'DDS ', 124, flags, h, w, _mip_bytes(w, h, block), 0, n)
        pf = struct.pack('<2I4s5I', 32, 0x4, kind.encode(), 0, 0, 0, 0, 0)
    caps = struct.pack('<5I', 0x1000 | (0x400008 if n > 1 else 0), 0, 0, 0, 0)
    return name, hdr + pf + caps + payload[:total]


# ---------------------------------------------------------------------------
# loading a whole car (bank or loose files)
# ---------------------------------------------------------------------------

class Car:
    def __init__(self):
        self.geoms = {}
        self.instances = []
        self.materials = {}
        self.textures = {}   # upper-case name -> dds bytes
        self.shared_textures = set()   # names that came from a common bank
        self.cubemaps = {}             # upper-case name -> 6 face DDS (+X,-X,+Y,-Y,+Z,-Z)
        self.names = None


def _loose_files(path):
    folder = os.path.dirname(path)
    stem = os.path.splitext(os.path.basename(path))[0]
    found = {}
    for root, dirs, files in os.walk(folder):
        for f in files:
            s, e = os.path.splitext(f)
            e = e.upper()
            if e in ('.3DG', '.3DD', '.2DM') and s.upper() == stem.upper():
                found[e] = os.path.join(root, f)
            elif e == '.2DB':
                found.setdefault('.2DB', []).append(os.path.join(root, f))
        if root != folder:
            continue
    return found


def load_car(path, strings_file=None, load_textures=True, extra_texture_dirs=None, common_banks=None):
    """Load from a .bnk or from any of the loose .3DG/.3DD/.2DM files."""
    car = Car()
    ext = os.path.splitext(path)[1].upper()
    blobs = {}
    tex_blobs = []          # (full name or None, data)
    if ext == '.BNK':
        with open(path, 'rb') as f:
            bank = Bank(f.read())
        known = [os.path.splitext(os.path.basename(p))[0] for p in bank.files]
        for p in bank.files:
            e = os.path.splitext(p)[1].upper()
            if e in ('.3DG', '.3DD', '.2DM'):
                blobs[e] = bank.get(p)
            elif e == '.2DB':
                tex_blobs.append((os.path.splitext(os.path.basename(p))[0], bank.get(p)))
    else:
        found = _loose_files(path)
        known = []
        for e in ('.3DG', '.3DD', '.2DM'):
            if e in found:
                with open(found[e], 'rb') as f:
                    blobs[e] = f.read()
        for p in found.get('.2DB', []):
            known.append(os.path.splitext(os.path.basename(p))[0])
            with open(p, 'rb') as f:
                tex_blobs.append((os.path.splitext(os.path.basename(p))[0], f.read()))

    # shared banks (e.g. common_car.bnk): register their file names first so
    # folded texture names in the car's materials resolve against them
    shared = []
    for bp in common_banks or ():
        if not bp or not os.path.isfile(bp):
            continue
        with open(bp, 'rb') as f:
            sb = Bank(f.read())
        shared.append(sb)
        known += [os.path.splitext(os.path.basename(p))[0] for p in sb.find('.2db')]

    names = NameResolver(known)
    if strings_file:
        names.add_file(strings_file)
    car.names = names
    if '.3DG' not in blobs:
        raise ValueError('no .3DG geometry found')
    car.geoms = read_3dg(blobs['.3DG'], names)
    if '.3DD' in blobs:
        car.instances = read_3dd(blobs['.3DD'], names)
    if '.2DM' in blobs:
        car.materials = read_2dm(blobs['.2DM'], names)
    if load_textures:
        for full, b in tex_blobs:
            try:
                n, dds = convert_2db(b)
            except ValueError:
                continue
            car.textures[(full or n).upper()] = dds
            if is_cubemap(b):
                car.cubemaps[(full or n).upper()] = cube_faces(b)
        needed = {t.upper() for m in car.materials.values()
                  for k, t in m.layers_compat if t} - set(car.textures)
        for sb in shared:
            for p in sb.find('.2db'):
                stem = os.path.splitext(os.path.basename(p))[0].upper()
                if stem in ('CUBEMAP', 'CUBEMAPB', 'CUBEINT', 'CUBEINTB') and stem not in car.cubemaps:
                    try:                       # environments for the World option
                        raw = sb.get(p)
                        car.cubemaps[stem] = cube_faces(raw)
                        car.textures.setdefault(stem, convert_2db(raw)[1])
                    except ValueError:
                        pass
                if stem in needed:
                    try:
                        raw = sb.get(p)
                        car.textures[stem] = convert_2db(raw)[1]
                        car.shared_textures.add(stem)
                        if is_cubemap(raw):
                            car.cubemaps[stem] = cube_faces(raw)
                        needed.discard(stem)
                    except ValueError:
                        pass
        for folder in extra_texture_dirs or ():
            add_texture_folder(car, folder)
    return car


def add_texture_folder(car, folder):
    """Add .2db/.dds textures from another folder (shared game textures),
    without overriding the car's own ones.  Also opens any .bnk inside."""
    for root, dirs, files in os.walk(folder):
        for f in files:
            stem, e = os.path.splitext(f)
            e = e.lower()
            path = os.path.join(root, f)
            try:
                if e == '.2db' and stem.upper() not in car.textures:
                    with open(path, 'rb') as fh:
                        car.textures[stem.upper()] = convert_2db(fh.read())[1]
                    car.names.add(stem)
                elif e == '.dds' and stem.upper() not in car.textures:
                    with open(path, 'rb') as fh:
                        car.textures[stem.upper()] = fh.read()
                    car.names.add(stem)
                elif e == '.bnk':
                    with open(path, 'rb') as fh:
                        bank = Bank(fh.read())
                    for p in bank.find('.2db'):
                        s = os.path.splitext(os.path.basename(p))[0]
                        if s.upper() not in car.textures:
                            car.textures[s.upper()] = convert_2db(bank.get(p))[1]
                            car.names.add(s)
            except (ValueError, struct.error, IndexError, KeyError):
                continue


# ---------------------------------------------------------------------------
# .2DM writing (patch decoded values back into the original records)
# ---------------------------------------------------------------------------

def name_bytes(name, raw=None):
    """8-byte name field.  Keeps the original raw bytes when the readable
    name is unchanged; otherwise folds the new name like the game does."""
    if raw is not None:
        return bytes(raw)
    return fold_name(name.upper()) if len(name) > 8 else name.upper().encode('latin1').ljust(8, b'\0')


def patch_2dm(d, materials):
    """Return a copy of 2DM bytes `d` with values from `materials`
    ({name: Material-like}) written into their MAT./PAR./LAY. records.

    Only fields that are decoded are written; everything else stays as in
    the source file.  Unchanged values reproduce the file bit for bit.
    """
    out = bytearray(d)
    mata = find_chunk(d, b'MATA')
    h = next(o for o, t, s, hs in children(d, mata[0]) if t == b'HASH')
    by_raw = {bytes(m.name_raw): m for m in materials.values()}
    for _, raw, m in read_hash(d, h):
        mat = by_raw.get(bytes(raw))
        if mat is None:
            continue
        out[m + 0x20:m + 0x30] = bytes(mat.states)
        for off, col in ((0xA0, mat.diffuse), (0xB0, mat.ambient), (0xC0, mat.specular), (0xD0, mat.emissive)):
            struct.pack_into('<4f', out, m + off, *col)
        par = u32(d, m + 0xE0)
        if not (par and d[par:par + 4] == b'PAR.'):
            continue
        out[par + 0x10:par + 0x18] = bytes(mat.par_header)
        out[par + 0x18:par + 0x20] = bytes(mat.shader_id)
        out[par + 0x20:par + 0x50] = bytes(mat.par_flags)
        cnt = u32(d, par + 0x50)
        if len(mat.params) != cnt:
            raise ValueError('%s: parameter count changed (%d -> %d); not supported yet'
                             % (mat.name, cnt, len(mat.params)))
        for i, p in enumerate(mat.params):
            struct.pack_into('<3I', out, par + 0x60 + i * 16, p.pid, p.ptype, p.size)
            struct.pack_into('<4f', out, par + 0x60 + cnt * 16 + i * 16, *p.value)
        lay = u32(d, par + 0x54)
        if not (lay and d[lay:lay + 4] == b'LAY.'):
            continue
        out[lay + 0x10:lay + 0x20] = bytes(mat.lay_header)
        for L in mat.layers:
            so = lay + 0x20 + L.index * 0x20
            out[so:so + 8] = bytes(L.kind_raw)
            out[so + 8:so + 16] = bytes(L.texture_raw)
            out[so + 16:so + 32] = bytes(L.settings)
    return bytes(out)
