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

import math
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
ALCANTARA BADGE BADGES BACK CARPET RIGHT LEFT PLASTIC METAL LEATHER STITCH
STITCHED SEATMESH MESH MAT DASHBOARD GAUGE GAUGES NEEDLE NEEDLES SPEED RPM AMG
VIEW EXT EXTERIOR INTERIOR WINDOW WINDOWS SCREEN NAVI GPS SPEAKER SPEAKERS
HANDLE HANDLES BUTTON BUTTONS CONSOLE CENTER CENTRE HEADLINER PILLAR SUN VISOR
SUNVISOR BELT BELTS BUCKLE CLOTH FABRIC SUEDE CARBON ALU ALUMINIUM ALUMINUM WOOD
RUBBER GREY GRAY WHITE DARK COVER PANEL PANELS TRIM STEERING KNOB PAD PADS AIR
VENT VENTS CLIMATE CONTROL TOP FRONT REAR DETAILS DIFFUSE SPEC OPAQUE TRANSP
ALPHA NOREC CAST LIT ON OFF ND HUD GLOVE BOX ARM ARMREST REST NET CARGO CARGONET
FLOOR SILL KICK STRIP INNER OUTER UPPER LOWER MID MIDDLE SIDE SIDES DECO INSERT
INSERTS FRAME CHROMED MATT MATTE GLOSSY SHINY CLEAR TINT TINTED DIGIT DIGITAL
SATELLITE MAP SATELLITEMAP ROOFLINER LINER MIRROR_I GLASS_I ICON ICONS LABEL
LABELS TEXT CLOCK DIAL DIALS RING RINGS BEZEL VELOUR TEXTILE CHR BLK SLV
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
        self._known_plain = set()
        self._tok = None
        for w in list(_VOCAB) + list(known):
            self.add(w)

    def add(self, full):
        full = full.upper()
        self._known_plain.add(full)
        self._tok = None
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
        raw = bytes(raw)
        cache = self.__dict__.setdefault('_cache', {})
        if raw in cache:
            return cache[raw]
        try:
            name = self._resolve(raw)
        except Exception:                  # a name must never break an import
            name = self._fallback(raw)
        # unresolved names ('#' for unknown bytes) of different raw names can
        # come out identical (interiors: many '########'); they must stay
        # distinct, objects and geometries are matched by name
        if '#' in name:
            taken = self.__dict__.setdefault('_unresolved', {})
            base, n = name, 1
            while taken.get(name, raw) != raw:
                n += 1
                name = '%s~%d' % (base, n)
            taken[name] = raw
        cache[raw] = name
        return name

    def _resolve_safe(self, raw):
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
        if all(c in _VALID for c in raw):
            return raw.decode('latin1')
        hit = self.exact.get(raw.ljust(8, b'\0')[:8])
        if hit:
            return hit
        if all(32 <= c < 127 for c in raw):
            # printable but with lower case / symbols: either a ZModeler name
            # (paint_1, Wheel Fl) or a double-folded name whose sums happen to
            # be printable.  Only a full solution replaces the plain text.
            solved = self._solve(raw.ljust(8, b'\0')[:8])
            return solved or raw.decode('latin1')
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
        solved = self._solve(raw.ljust(8, b'\0')[:8])
        if solved:
            return solved
        return self._fallback(raw)

    # ---- general solver for folded names ---------------------------------
    def _tokens(self):
        if getattr(self, '_tok', None) is None:
            words = set(_VOCAB)
            for full in self.exact.values():
                words.update(t for t in full.replace('-', '_').split('_') if t)
                words.add(full)
            for w in list(self._known_plain):
                words.update(t for t in w.split('_') if t)
            words = {w for w in words if w and all(c in _VALID for c in w.encode('latin1'))}
            self._tok = sorted(words, key=len, reverse=True)
            self._tokset = set(self._tok)
        return self._tok

    def _segment(self, s):
        """Score a split of s into vocabulary words.  Words of 1-2 letters
        and digit runs must stand alone (between '_' or at the ends), so
        fragment soup like 'SPRGLRDAB...' is rejected.  None = no split."""
        if not s or s[0] in '_-' or s[-1] in '_-' or '__' in s:
            return None
        score = 0
        for part in s.split('_'):
            if not part:
                return None
            if part.isdigit() or (len(part) <= 2 and part in self._tokset):
                score += 1
                continue
            # long part: concatenation of words of >= 3 letters (+ trailing digits)
            core = part.rstrip('0123456789')
            n = len(core)
            best = [None] * (n + 1)
            best[0] = 0
            for i in range(n):
                if best[i] is None:
                    continue
                for w in self._tok:
                    if len(w) >= 3 and core.startswith(w, i):
                        sc = best[i] + len(w) * len(w)
                        if best[i + len(w)] is None or sc > best[i + len(w)]:
                            best[i + len(w)] = sc
            if not n or best[n] is None:
                return None
            score += best[n]
        return score

    def _solve(self, raw, budget=60000, time_limit=0.25):
        """Search names of 9..24 characters whose fold equals raw.
        Single fold (<= 16 chars): the tail is determined by the head.
        Double / triple fold: depth-first with column checks."""
        self._tokens()
        alpha = [c for c in _VALID]
        results = []
        # single fold: positions k..7 are visible, head (0..k-1) + tail
        for k in range(1, 9):
            fixed = raw[k:8]
            if not all(c in _VALID for c in fixed):
                continue
            heads = self._heads(k, raw)
            for head in heads:
                tail = bytes((raw[i] - head[i]) & 255 for i in range(k))
                if not all(c in _VALID for c in tail):
                    continue
                cand = (head + fixed + tail).decode('latin1')
                sc = self._segment(cand)
                if sc:
                    results.append((sc, -len(cand), cand))
        if results:
            return max(results)[2]
        # double / triple fold (bounded: give up after time_limit seconds)
        import time
        t_end = time.monotonic() + time_limit
        cnt = [0]
        best = [None]

        def dfs(sbuf, L):
            if cnt[0] > budget or time.monotonic() > t_end:
                return
            cnt[0] += 1
            p = len(sbuf)
            if p == L:
                sc = self._segment(sbuf.decode('latin1'))
                if sc and (best[0] is None or sc > best[0][0]):
                    best[0] = (sc, sbuf.decode('latin1'))
                return
            for w in self._tok:
                wb = w.encode('latin1')
                for piece in (wb, b'_' + wb) if p else (wb,):
                    if p + len(piece) > L:
                        continue
                    nb = sbuf + piece
                    if self._columns_ok(nb, L, raw):
                        dfs(nb, L)
            if p and p < L:
                j = 0
                for dch in b'0123456789':
                    nb = sbuf + bytes([dch])
                    if self._columns_ok(nb, L, raw):
                        dfs(nb, L)
        for L in range(17, 25):
            cnt[0] = 0
            dfs(b'', L)
            if best[0]:
                return best[0][1]
        return None

    @staticmethod
    def _columns_ok(sbuf, L, raw):
        """Check every byte column whose characters are all placed."""
        p = len(sbuf)
        for i in range(8):
            last = i + ((L - 1 - i) // 8) * 8
            if last < p and last >= p - 24:
                if sum(sbuf[j] for j in range(i, L, 8)) & 255 != raw[i]:
                    return False
        return True

    def _heads(self, k, raw):
        """Candidate first-k characters: prefixes of vocabulary words /
        word pairs (cached per k)."""
        cache = self.__dict__.setdefault('_head_cache', {})
        if k in cache and cache[k][0] is self._tok:
            return cache[k][1]
        heads = set()
        for w in self._tok:
            wb = w.encode('latin1')
            if len(wb) >= k:
                heads.add(wb[:k])
            else:
                for w2 in self._tok:
                    for sep in (b'', b'_'):
                        c = (wb + sep + w2.encode('latin1'))[:k]
                        if len(c) == k:
                            heads.add(c)
        cache[k] = (self._tok, heads)
        return heads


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
        self.files = {}
        if count == 0:              # empty banks exist (DEFAULT_GLOVES.BNK: header only)
            return
        sec_files, sec_types, sec_names, sec_order = struct.unpack_from('<4I', d, 0x30)
        table = [struct.unpack_from('<II', d, sec_files + 8 + i * 16) for i in range(count)]
        names = []
        self._parse_tree(d, sec_names + 8, '', names)
        # order table: 1 byte per entry, 2 bytes (u16) in banks with more
        # than 255 files (COMMON_CLOTHES: 266); the size field tells which
        width = 2 if u32(d, sec_order) >= count * 2 and count > 255 else 1
        if width == 2:
            order = list(struct.unpack_from('<%dH' % count, d, sec_order + 8))
        else:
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
# 6 = float3 (normals in some avatar meshes, e.g. DEF_BOT), 9 / 22 = DEC3N
ELEM_SIZE = {9: 4, 2: 4, 0: 4, 12: 8, 22: 4, 17: 4, 6: 12}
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
    """One sub-mesh.  None for prims without index / vertex buffer (the
    terrain PRIM of a heightmap sector, see read_heightmap).

    Skinned meshes (avatars, clothes, pedestrians) have an 8-entry
    descriptor: slots 6 (type 17) and 7 (type 20) are the skin weight /
    bone index streams, 16 bytes per vertex together, stored after all
    other streams, so they do not move positions, normals or UVs.  Their
    PRIM chunk carries a BONE child (bone palette, u32 indices)."""
    ib_off, vb_off = struct.unpack_from('<II', d, o + 0x18)
    if (not ib_off or not vb_off or d[ib_off:ib_off + 4] != b'DXIB'
            or d[vb_off:vb_off + 4] != b'DXVB'):
        return None
    p = Prim()
    p.material = u16(d, o + 0x2A)
    if p.material == 0xFFFF:          # no material (e.g. door jamb helper in interiors)
        p.material = 0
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
                if etype == 6:
                    p.normals = list(struct.iter_unpack('<3f', blob))
                else:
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
    # two layouts: car / interior banks nest the PRIMs inside their GEOM;
    # avatar, clothes and terrain files write an empty GEOM followed by its
    # PRIMs as siblings (up to the next GEOM)
    owned = {}
    cur = None
    hash_off = None
    for o, t, s, h in children(d, geoa[0]):
        if t == b'HASH':
            hash_off = o
        elif t == b'GEOM':
            cur = o
            owned[o] = [c for c, ct, cs, ch in children(d, o) if ct == b'PRIM']
        elif t == b'PRIM' and cur is not None:
            owned[cur].append(o)
    out = {}
    for _, raw, geom_off in read_hash(d, hash_off) if hash_off is not None else ():
        if d[geom_off:geom_off + 4] != b'GEOM':
            continue
        prims = [read_prim(d, o) for o in owned.get(geom_off, ())]
        out[names(raw)] = [p for p in prims if p is not None]
    return out


# ---------------------------------------------------------------------------
# terrain heightmaps (world sectors: Level/<island>/Area-*/.../Sector-*.bnk)
# ---------------------------------------------------------------------------

class Terrain:
    """Square height grid.  heights[row * side + col], metres.

    Neighbouring sectors along the 3rd name index (Sector-A-B-X-Y) share
    their last / first column exactly; the placement of sectors in the world
    is not decoded yet, so a terrain is imported at its own origin."""
    __slots__ = ('name', 'side', 'size_x', 'size_z', 'heights', 'material')


def read_heightmap(d3g, d3dd):
    """Terrain of a sector / area bank, or None.

    .3DD: OBJA holds an HMAP chunk instead of OBJ.; HMAP + 0x20 / + 0x28 =
    size along X / Z (384 m sector, 3072 m area).  .3DG: one PRIM without
    buffers, one DXVB whose data starts at chunk + 0x10: side * side float32
    heights (257 x 257, 1.5 m spacing in a sector), a few padding bytes."""
    obja = find_chunk(d3dd, b'OBJA')
    if not obja:
        return None
    hm = next((o for o, t, s, h in children(d3dd, obja[0]) if t == b'HMAP'), None)
    if hm is None:
        return None
    vba = find_chunk(d3g, b'VBA.')
    if not vba:
        return None
    vb = next((o for o, t, s, h in children(d3g, vba[0]) if t == b'DXVB'), None)
    if vb is None:
        return None
    n = (u32(d3g, vb + 8) - 0x10) // 4
    side = int(n ** 0.5)
    while (side + 1) * (side + 1) <= n:
        side += 1
    if side < 2:
        return None
    t = Terrain()
    t.side = side
    t.size_x, t.size_z = struct.unpack_from('<f', d3dd, hm + 0x20)[0], struct.unpack_from('<f', d3dd, hm + 0x28)[0]
    t.heights = struct.unpack_from('<%df' % (side * side), d3g, vb + 0x10)
    t.name = t.material = None
    return t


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
    if not insa:
        return []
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
    # the format byte decides (0x33 DXT1, 0x35 DXT3, 0x37 DXT5, 0x1D A8R8G8B8).
    # The dword at 0x40 is NOT reliable: 0x400/0x800/0x2000 in car banks,
    # always 0x200 in interior banks.
    if fmt == 0x1D:
        kind = 'ARGB8'
    elif fmt in _FOURCC:
        kind = _FOURCC[fmt].decode()
    else:
        # unknown code: guess from the payload size of one mip chain
        faces = 6 if is_cubemap(d) else 1
        per_px = (len(d) - 0x50) / float(faces * w * h * 4 / 3)
        if per_px > 3:
            kind = 'ARGB8'
        elif per_px > 0.75:
            kind = 'DXT5'
        elif per_px > 0.3:
            kind = 'DXT1'
        else:
            raise ValueError('unknown 2DB format 0x%02X in %s' % (fmt, name))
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
    """One model of a bank (a car, a rim, a body, a piece of clothing, an
    interior scene, a terrain sector ...).  The name is historical."""

    def __init__(self):
        self.name = ''
        self.geoms = {}
        self.instances = []
        self.materials = {}
        self.terrains = {}   # geom name -> Terrain (heightmap sectors)
        self.textures = {}   # upper-case name -> dds bytes
        self.shared_textures = set()   # names that came from a common bank
        self.cubemaps = {}             # upper-case name -> 6 face DDS (+X,-X,+Y,-Y,+Z,-Z)
        self.texture_errors = []       # (name, message) of textures that could not be read
        self.names = None
        self.synthetic_instances = False   # True when there was no .3DD
        self.hinges = []     # traffic cars: Hinge list from the .dhk
        self.locks = []      # traffic cars: Lock list from the .dhk
        self.bodies = []     # traffic cars: Body list from the .dhk

    @property
    def kind(self):
        """'car' for car / car interior banks (TDU car naming rules apply),
        'terrain' for heightmap sectors, 'model' for everything else."""
        if self.terrains:
            return 'terrain'
        names = {i.name for i in self.instances}
        if 'D_CAR' in names or any(n.startswith(('D_RIM_', 'D_TIRE_', 'COCK_')) for n in names):
            # traffic cars: one-piece BODY + driver silhouette, wheels
            # without rim / tyre mounts, paint colour set at runtime
            if self.hinges or self.locks or ('PERSO' in names and not any(n.startswith('D_RIM_') for n in names)):
                return 'traffic'
            return 'car'
        if self.name.upper().endswith('_I') and any(n.startswith(('D_INT', 'INT_', 'STEER')) for n in names):
            return 'car'
        return 'model'


# .dhk: traffic-car physics.  A TDU header, then a Havok binary packfile.
#
# TDU header (before the packfile magic):
#   name lists: shape names with their body index, constraint names
#     (<PART>_0, <PART>_1 ...) with their index and a lock flag
#   body block:  u32 count, pad; then 0x80 per rigid body: rotation rows
#     (+0x00), translation (+0x30), inertia tensor rows (+0x40), mass kg
#     (+0x70).  Chassis first; matched to Havok bodies by position.
#   constraint block (right after): u32 count, pad; then 0x10 per
#     constraint: break threshold (-1 = unbreakable).  Index = rank of the
#     hkConstraintInstance's id at +0x20.
# Havok (__data__ section): see read_physics.

NEVER_BREAKS = 1.0e9        # written for "can't break": never reached in a crash


class Hinge:
    """A limited hinge.  pivot / axle / perp1 / perp2 are in car (D_CAR)
    space, game axes; body = car-space position of the part's rigid body
    (= its 3DD position); min / max in radians; breaks_at = break threshold
    (None: unbreakable, no breakable wrapper in the file)."""
    def __init__(self):
        self.body = self.pivot = self.axle = self.perp1 = self.perp2 = None
        self.min = self.max = 0.0
        self.breaks_at = None
        # for writing back: byte offsets in the .dhk, body A / B matrices
        self.offset = self.breaks_offset = self.header_offset = None
        self.body_a = self.body_b = None


class Lock:
    """A breakable lock: hkBreakableConstraintData around a generic (fixed)
    constraint.  Holds an SP part (mirror, cargo box, light bar ...), a
    bumper corner, or a hood / lid latch until the force passes breaks_at;
    then the part is free (falls off, or swings on its hinge).
    body / other = car-space positions of the two rigid bodies."""
    def __init__(self):
        self.body = self.other = None
        self.breaks_at = 0.0
        self.breaks_offset = self.header_offset = None


class Body:
    """A rigid body: pos (car space), mass kg, friction, bounce
    (restitution).  Offsets for writing back."""
    def __init__(self):
        self.pos = None
        self.mass = self.friction = self.bounce = 0.0
        self.rb = self.motion = self.header = None


def _open_dhk(d):
    base = d.find(bytes.fromhex('57e0e05710c0c010'))
    if base < 0:
        raise ValueError('no Havok packfile in the .dhk')
    h = d[base:]
    secs = {}
    for i in range(u32(h, 0x14)):
        o = 0x40 + i * 0x30
        secs[h[o:o + 19].split(b'\0')[0]] = struct.unpack_from('<7I', h, o + 20)
    cn = secs[b'__classnames__'][0]
    ds, loc, glo, vir, exp, imp, end = secs[b'__data__']
    classes, ptrs = {}, {}
    for o in range(ds + vir, ds + (exp if exp != 0xffffffff else imp), 12):
        src, _, name = struct.unpack_from('<3I', h, o)
        if src == 0xffffffff:
            break
        classes[src] = h[cn + name:h.index(b'\0', cn + name)].decode('latin1')
    for o in range(ds + glo, ds + vir, 12):
        src, _, dst = struct.unpack_from('<3I', h, o)
        if src == 0xffffffff:
            break
        ptrs[src] = dst
    return base, base + ds, h[ds:], classes, ptrs


def _header_blocks(d, base, nbodies, ncons):
    """(body records offset, constraint thresholds offset) in the TDU
    header, or (None, None)."""
    pad = b'\xcd' * 4
    for o in range(0, base - 16, 16):
        if u32(d, o) != nbodies or d[o + 4:o + 8] != pad:
            continue
        c = o + 0x10 + nbodies * 0x80
        if c + 0x10 + ncons * 0x10 <= base and u32(d, c) == ncons and d[c + 4:c + 8] == pad:
            return o + 0x10, c + 0x10
    return None, None


def read_physics(d):
    """(hinges, locks, bodies) of a .dhk.
    Havok offsets used (32-bit packfile):
      hkRigidBody +0x50 -> motion; +0x5C friction, +0x60 restitution
      motion +0x10.. rotation rows, +0x40 translation, +0xC0 1/mass,
             +0xF0 inverse inertia (xyz) and 1/mass (w)
      hkConstraintInstance +0x0C data, +0x10 body A (part), +0x14 body B,
             +0x20 id (rank = header index)
      hkBreakableConstraintData +0x0C wrapped data, +0x14 threshold
      hkLimitedHingeConstraintData +0x0C min, +0x10 max, +0x20.. pivot,
             axle, perp1, perp2 (body A), +0x60.. pivot, axle, perp2 (B)"""
    base, dbase, data, classes, ptrs = _open_dhk(d)

    def vec(o):
        return struct.unpack_from('<3f', data, o)

    def body_matrix(rb):
        m = ptrs[rb + 0x50]
        return [vec(m + 0x10), vec(m + 0x20), vec(m + 0x30), vec(m + 0x40)]

    def to_car(M, v, point):
        r = [sum(v[k] * M[k][j] for k in range(3)) for j in range(3)]
        return tuple(r[j] + M[3][j] for j in range(3)) if point else tuple(r)

    rbs = sorted(o for o, c in classes.items() if c == 'hkRigidBody')
    cis = sorted(o for o, c in classes.items() if c == 'hkConstraintInstance')
    rank = {o: k for k, o in enumerate(sorted(cis, key=lambda o: (u32(data, o + 0x20), o)))}
    hb, hc = _header_blocks(d, base, len(rbs), len(cis))

    bodies = []
    for rb in rbs:
        b = Body()
        m = ptrs[rb + 0x50]
        b.pos = vec(m + 0x40)
        inv = struct.unpack_from('<f', data, m + 0xFC)[0]
        b.mass = 1.0 / inv if inv else 0.0
        b.friction, b.bounce = struct.unpack_from('<2f', data, rb + 0x5C)
        b.rb, b.motion = dbase + rb, dbase + m
        if hb is not None:
            # header positions can differ by a few mm (Police1, Bus1): nearest
            best, bd = None, 0.02
            for k in range(len(rbs)):
                r = hb + k * 0x80
                dist = max(abs(a - c) for a, c in zip(struct.unpack_from('<3f', d, r + 0x30), b.pos))
                if dist < bd:
                    best, bd = r, dist
            b.header = best
        bodies.append(b)

    hinges, locks = [], []
    for o in cis:
        cd, a, bb = ptrs.get(o + 0x0C), ptrs.get(o + 0x10), ptrs.get(o + 0x14)
        if None in (cd, a, bb):
            continue
        hdr = hc + rank[o] * 0x10 if hc is not None else None
        brk = brk_off = None
        if classes.get(cd) == 'hkBreakableConstraintData':
            brk = struct.unpack_from('<f', data, cd + 0x14)[0]
            brk_off = dbase + cd + 0x14
            cd = ptrs.get(cd + 0x0C)
        kind = classes.get(cd)
        if kind == 'hkLimitedHingeConstraintData':
            M = body_matrix(a)
            hg = Hinge()
            hg.min, hg.max = struct.unpack_from('<2f', data, cd + 0x0C)
            hg.pivot = to_car(M, vec(cd + 0x20), True)
            hg.axle = to_car(M, vec(cd + 0x30), False)
            hg.perp1 = to_car(M, vec(cd + 0x40), False)
            hg.perp2 = to_car(M, vec(cd + 0x50), False)
            hg.body = M[3]
            hg.breaks_at = brk
            hg.offset, hg.breaks_offset, hg.header_offset = dbase + cd, brk_off, hdr
            hg.body_a, hg.body_b = M, body_matrix(bb)
            hinges.append(hg)
        elif kind == 'hkGenericConstraintData' and brk is not None:
            lk = Lock()
            lk.body, lk.other = body_matrix(a)[3], body_matrix(bb)[3]
            lk.breaks_at = brk
            lk.breaks_offset, lk.header_offset = brk_off, hdr
            locks.append(lk)
    return hinges, locks, bodies


def read_dhk(d):
    return read_physics(d)[0]


def read_dhk_locks(d):
    return read_physics(d)[1]


def _to_local(M, v, point):
    """car space -> body space (M: rotation rows + translation row)."""
    if point:
        v = [v[j] - M[3][j] for j in range(3)]
    return tuple(sum(v[k] * M[j][k] for k in range(3)) for j in range(3))   # x R^T


def _norm(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return tuple(x / n for x in v)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def write_dhk(d, hinges=(), locks=(), bodies=()):
    """Patch changed hinges / locks / bodies into a .dhk (objects from
    read_physics of the same bytes).  Hinges: pivot / axle / perp1 (car
    space), limits, threshold; perp2 is rebuilt as axle x perp1.  Locks:
    threshold.  Bodies: mass (inertia scaled with it), friction, bounce.
    Thresholds and masses are written to the Havok data and to the TDU
    header copy.  The file keeps its size and every pointer."""
    out = bytearray(d)
    for h in hinges:
        axle = _norm(h.axle)
        p1 = h.perp1
        dot = sum(a * b for a, b in zip(p1, axle))
        p1 = _norm(tuple(p1[j] - dot * axle[j] for j in range(3)))
        p2 = _cross(axle, p1)
        o = h.offset
        struct.pack_into('<2f', out, o + 0x0C, h.min, h.max)
        for k, (M, vecs) in enumerate(((h.body_a, ((h.pivot, True), (axle, False), (p1, False), (p2, False))),
                                       (h.body_b, ((h.pivot, True), (axle, False), (p2, False))))):
            base = o + (0x20 if k == 0 else 0x60)
            for n, (v, point) in enumerate(vecs):
                struct.pack_into('<3f', out, base + n * 0x10, *_to_local(M, v, point))
        if h.breaks_offset is not None and h.breaks_at is not None:
            struct.pack_into('<f', out, h.breaks_offset, h.breaks_at)
            if h.header_offset is not None:
                struct.pack_into('<f', out, h.header_offset, h.breaks_at)
    for lk in locks:
        struct.pack_into('<f', out, lk.breaks_offset, lk.breaks_at)
        if lk.header_offset is not None:
            struct.pack_into('<f', out, lk.header_offset, lk.breaks_at)
    for b in bodies:
        old_inv = struct.unpack_from('<f', d, b.motion + 0xFC)[0]
        old = 1.0 / old_inv if old_inv else 0.0       # 0: driven body (TruckR trailer wheels), no mass
        if old and b.mass > 0 and abs(b.mass - old) > 1e-4:
            k = b.mass / old
            inv = struct.unpack_from('<3f', d, b.motion + 0xF0)
            struct.pack_into('<4f', out, b.motion + 0xF0, *(x / k for x in inv), 1.0 / b.mass)
            struct.pack_into('<f', out, b.motion + 0xC0, 1.0 / b.mass)
            if b.header is not None:
                for r in range(3):
                    row = struct.unpack_from('<3f', d, b.header + 0x40 + r * 0x10)
                    struct.pack_into('<3f', out, b.header + 0x40 + r * 0x10, *(x * k for x in row))
                struct.pack_into('<f', out, b.header + 0x70, b.mass)
        struct.pack_into('<2f', out, b.rb + 0x5C, b.friction, b.bounce)
    return bytes(out)


def patch_bank(d, path, data):
    """Copy of bank bytes d with the file at path replaced by data (same
    size only).  Its file-table value is set to 0, like the community bank
    tools do (installed modded banks have 0 there)."""
    b = Bank(d)
    off, size = b.files[path]
    if len(data) != size:
        raise ValueError('%s: new size %d differs from %d' % (path, len(data), size))
    out = bytearray(d)
    out[off:off + size] = data
    sec_files = u32(d, 0x30)
    for i in range(u32(d, 0x28)):
        e = sec_files + 8 + i * 16
        if struct.unpack_from('<2I', d, e) == (off, size):
            struct.pack_into('<I', out, e + 12, 0)
    return bytes(out)


def bank_file(path, ext):
    """(bank bytes, path in bank, file bytes) of the first file with ext."""
    d = open(path, 'rb').read()
    b = Bank(d)
    found = b.find(ext)
    if not found:
        raise ValueError('no %s file in %s' % (ext, os.path.basename(path)))
    return d, found[0], b.get(found[0])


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


def _group_models(files):
    """{path: bytes-getter} -> ordered {stem: {'.3DG': get, '.3DD': get, '.2DM': [get, ...]}}.

    A bank can hold several models (COMMON_BODIES: MAN_BODY, MAN_LOD ...;
    a world sector: Sector-x terrain + Sector-x-O objects).  Files belong
    together by file name (case-insensitive).  .2DM files without their own
    geometry (DEFAULT_TOPS_SHIRT_MAT, MAT, *_COLORS) are extra material
    sources: a model uses its own .2DM first, then those whose name starts
    with its own, then all others, for material names still missing."""
    by_stem = {}
    order = []
    for path, get in files:
        stem, e = os.path.splitext(os.path.basename(path))
        e = e.upper()
        if e not in ('.3DG', '.3DD', '.2DM'):
            continue
        key = stem.upper()
        if key not in by_stem:
            by_stem[key] = {'stem': stem, '.2DM': []}
            order.append(key)
        if e == '.2DM':
            by_stem[key]['.2DM'].append(get)
        else:
            by_stem[key][e] = get
    models = {}
    for key in order:
        m = by_stem[key]
        if '.3DG' not in m:
            continue
        mats = list(m['.2DM'])
        others = [k for k in order if k != key and '.3DG' not in by_stem[k]]
        others.sort(key=lambda k: (not k.startswith(key), order.index(k)))
        for k in others:
            mats += by_stem[k]['.2DM']
        models[m['stem']] = {'.3DG': m['.3DG'], '.3DD': m.get('.3DD'), '.2DM': mats}
    return models


def bank_models(path):
    """Model names in a .bnk (or the loose file's own stem)."""
    if os.path.splitext(path)[1].upper() != '.BNK':
        return [os.path.splitext(os.path.basename(path))[0]]
    with open(path, 'rb') as f:
        bank = Bank(f.read())
    return list(_group_models([(p, None) for p in bank.files]))


def load_models(path, strings_file=None, load_textures=True, extra_texture_dirs=None,
                common_banks=None, only=None, skipped=None):
    """Load every model of a .bnk (or the loose .3DG/.3DD/.2DM files).

    only: optional iterable of model names (case-insensitive) to load.
    skipped: optional list; (model name, reason) is appended for models
    that could not be read (the others are still returned).
    Textures of the bank are converted once and shared by all models."""
    ext = os.path.splitext(path)[1].upper()
    tex_blobs = []          # (full name or None, data)
    if ext == '.BNK':
        with open(path, 'rb') as f:
            bank = Bank(f.read())
        known = [os.path.splitext(os.path.basename(p))[0] for p in bank.files]
        files = [(p, (lambda p=p: bank.get(p))) for p in bank.files]
        for p in bank.files:
            if p.upper().endswith('.2DB'):
                tex_blobs.append((os.path.splitext(os.path.basename(p))[0], bank.get(p)))
    else:
        found = _loose_files(path)
        known = []
        files = []
        for e in ('.3DG', '.3DD', '.2DM'):
            if e in found:
                files.append((found[e], (lambda fp=found[e]: open(fp, 'rb').read())))
        for p in found.get('.2DB', []):
            known.append(os.path.splitext(os.path.basename(p))[0])
            with open(p, 'rb') as f:
                tex_blobs.append((os.path.splitext(os.path.basename(p))[0], f.read()))

    # shared banks (e.g. common_car.bnk): register their file names first so
    # folded texture names in the materials resolve against them
    shared = []
    for bp in common_banks or ():
        if not bp or not os.path.isfile(bp):
            continue
        with open(bp, 'rb') as f:
            sb = Bank(f.read())
        shared.append(sb)
        known += [os.path.splitext(os.path.basename(p))[0] for p in sb.find('.2db')]

    if ext == '.BNK' and not bank.files:
        raise ValueError('the bank is empty (no files inside), nothing to import')
    models = _group_models(files)
    if not models:
        raise ValueError('no .3DG geometry found')
    if only:
        want = {n.upper() for n in only}
        models = {k: v for k, v in models.items() if k.upper() in want}
        if not models:
            raise ValueError('model(s) not found in the bank: ' + ', '.join(only))

    names = NameResolver(known)
    if strings_file:
        names.add_file(strings_file)

    textures, cubemaps, errors = {}, {}, []
    if load_textures:
        for full, b in tex_blobs:
            try:
                n, dds = convert_2db(b)
            except (ValueError, struct.error, IndexError) as e:
                errors.append((full or '?', str(e)))
                continue
            textures[(full or n).upper()] = dds
            if is_cubemap(b):
                cubemaps[(full or n).upper()] = cube_faces(b)

    out = []
    for stem, m in models.items():
        car = Car()
        car.name = stem
        car.names = names
        d3g = m['.3DG']()
        try:
            car.geoms = read_3dg(d3g, names)
        except (ValueError, struct.error, IndexError, StopIteration) as e:
            if skipped is not None:
                skipped.append((stem, str(e) or type(e).__name__))
            continue
        d3d = m['.3DD']() if m['.3DD'] else None
        if d3d is not None:
            try:
                car.instances = read_3dd(d3d, names)
            except (ValueError, struct.error, IndexError, StopIteration, TypeError):
                car.instances = []
            if not car.instances:
                d3d = None
        if d3d is not None:
            terrain = read_heightmap(d3g, d3d)
            if terrain is not None:
                empty = [g for g, prims in car.geoms.items() if not prims]
                terrain.name = empty[0] if empty else stem
                inst = next((i for i in car.instances if i.object == terrain.name), None)
                terrain.material = inst.materials[0] if inst and inst.materials else None
                car.terrains[terrain.name] = terrain
        else:
            # geometry without a scene file: one instance per geometry
            car.synthetic_instances = True
            for g in car.geoms:
                inst = Instance()
                inst.name = inst.object = g
                inst.offset = len(car.instances)
                inst.matrix = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
                               0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
                inst.materials, inst.parent = [], None
                car.instances.append(inst)
        dhk = next((g for fp, g in files if os.path.splitext(os.path.basename(fp))[0].upper() == stem.upper()
                    and fp.upper().endswith('.DHK')), None)
        if dhk is not None:
            try:
                raw = dhk()
                car.hinges, car.locks, car.bodies = read_physics(raw)
            except (ValueError, struct.error, IndexError, KeyError, ZeroDivisionError):
                car.hinges, car.locks, car.bodies = [], [], []
        for get in m['.2DM']:
            for k, v in read_2dm(get(), names).items():
                car.materials.setdefault(k, v)
        if car.synthetic_instances:
            # without a material bank, prims index the .2DM's own order
            for inst in car.instances:
                inst.materials = list(car.materials)
        car.textures = dict(textures)
        car.cubemaps = dict(cubemaps)
        car.texture_errors = list(errors)
        if load_textures:
            _shared_textures(car, shared)
            for folder in extra_texture_dirs or ():
                add_texture_folder(car, folder)
        out.append(car)
    if not out:
        raise ValueError('no readable model in the bank' + (
            ': ' + '; '.join('%s: %s' % x for x in skipped) if skipped else ''))
    return out


def _shared_textures(car, shared):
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


def load_car(path, strings_file=None, load_textures=True, extra_texture_dirs=None, common_banks=None):
    """Load the main model of a .bnk or the loose .3DG/.3DD/.2DM files: the
    one named like the bank, else the first one with instances."""
    models = load_models(path, strings_file, load_textures, extra_texture_dirs, common_banks)
    stem = os.path.splitext(os.path.basename(path))[0].upper()
    for car in models:
        if car.name.upper() == stem:
            return car
    return max(models, key=lambda c: len(c.instances))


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
