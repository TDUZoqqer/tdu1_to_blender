# Test Drive Unlimited (2006) vehicle file formats

Reverse-engineered from the ZModeler 2.2.6 TDU filter (`testdriveunlimited1.zmf`,
a DLL) and verified against game files (CLK_55, Common_car).  Everything is
little-endian.  None of these files are encrypted.

Status markers used below:

- **confirmed**: checked against game data (and usually the filter's code)
- **likely**: consistent with all data seen so far, not proven
- **unknown**: present in the file, preserved raw, meaning not decoded

---

## 1. Common structure

### 1.1 File header (16 bytes, all files except `.bnk`)

| Offset | Type | Meaning |
|---|---|---|
| 0x00 | u32 | version (2; `.3DG` has 0x00030003) |
| 0x04 | u32 | flags (0 in all samples) |
| 0x08 | u32 | file size (matches the real size; **confirmed**) |
| 0x0C | char[4] | extension tag: `.3DG`, `.3DD`, `.2DM`, `.2DB` |

### 1.2 Chunks

Everything after the header is a tree of chunks:

| Offset | Type | Meaning |
|---|---|---|
| 0x00 | char[4] | tag (`GEOA`, `GEOM`, `PRIM`, `HASH`, `MAT.` …) |
| 0x04 | u32 | 0 |
| 0x08 | u32 | total chunk size |
| 0x0C | u32 | header size: 0x10 for containers (children follow), = size for leaves |

Containers end with `cd` padding and `00 00 10 e0` filler dwords.

### 1.3 Pointers and the REAL table

Pointers inside a file are **absolute file offsets** (**confirmed**).  Each
file ends with a `REAL` chunk listing the offsets of every pointer field
(relocation table used by the game at load time).  A reader can use the
pointers as they are; a writer that moves data must rewrite the pointers
and the `REAL` table.

### 1.4 HASH chunks (name index)

`HASH` is the first child of `GEOA`, `OBJA`, `INSA`, `HIEA`, `MATA`.
After its 16-byte chunk header: entries of 16 bytes:

| Offset | Type | Meaning |
|---|---|---|
| 0x00 | char[8] | name (see 1.5) |
| 0x08 | u32 | absolute offset of the record |
| 0x0C | u32 | 0 |

### 1.5 Names (8 bytes, folded)

Names are 8 bytes, zero padded.  **Longer names are folded** by byte-wise
addition: `byte[i % 8] += char[i]` (**confirmed**, e.g. `D_TIRE_FL` →
`\x90_TIRE_F` because `'D' + 'L' = 0x90`).

Folding loses information.  The importer resolves folded names by
(1) exact match against known full names (bank file names, user strings
file, built-in vocabulary) and (2) trying likely suffixes and scoring the
result against a vocabulary.  Unresolvable bytes are shown as `#`.

Files written by ZModeler can contain a name, a zero byte and leftover
bytes after it: the name ends at the first zero byte.

---

## 2. `.bnk` (bank container)

Holds all files of one car (or of the common bank).  **confirmed**

| Offset | Type | Meaning |
|---|---|---|
| 0x00 | u32 | 0x40 |
| 0x04 | u32 | unknown (hash) |
| 0x08 | char[4] | `KNAB` |
| 0x18 | u32 | file size |
| 0x1C | u32 | data size |
| 0x28 | u32 | file count |
| 0x30 | u32[4] | section offsets: file table, type table, name tree, order table |

The string `STNICC2000 RULEZPADDING` pads between sections.

- **File table** (section +8): `count` entries of 16 bytes: offset, size,
  2 unknown dwords.
- **Name tree** (section +8): depth-first tree.  Node: `[0x100 - len][child
  count][name]`; a node whose name starts with `.` is an extension and its
  children are files: `[len][name]`.  Full path = folders + file + extension,
  e.g. `D:/Eden-Prog/Games/TestDrive/.../CLK_55/maps/body_lr.2db`.
- **Order table** (section +8): `count` bytes; tree index → file table index.

---

## 3. `.3DG` (geometry)

```
GEOA
  HASH            name -> GEOM offset
  GEOM            one per geometry
    PRIM ...      one per material (sub-mesh)
VBA.
  DXVB ...        vertex buffers
IBA.
  DXIB ...        index buffers
REAL
```

### 3.1 PRIM (**confirmed**)

| Offset | Type | Meaning |
|---|---|---|
| 0x18 | u32 | absolute offset of the `DXIB` chunk |
| 0x1C | u32 | absolute offset of the `DXVB` chunk |
| 0x2A | u16 | material index (into the instance's material bank, see 4.1) |
| 0x34 | u32 | vertex count |
| 0x3C | u32 | index count |
| 0x44 | 7 × (u8 count, u8 type, u16 0) | vertex element descriptor |

Primitive type is always a **triangle strip**: degenerate triangles separate
strips, winding alternates (even index: a,b,c; odd: a,c,b).

### 3.2 Vertex buffer (`DXVB`, data at chunk + 0x50)

Streams are stored one after another (structure of arrays), each for all
vertices: first positions (float3), then per descriptor slot `count`
streams of that slot's type.

| Slot | Type id | Size | Meaning |
|---|---|---|---|
| 0 | 9 | 4 | normal, DEC3N (10:10:10 signed, x in low bits) (**confirmed**: 0.98 mean dot with geometric normals) |
| 1 | 2 | 4 | vertex colour, D3DCOLOR (ARGB) |
| 2 | 0 | — | never used |
| 3 | 12 | 8 | UV, float2 (count 1 or 2) |
| 4 | 22 | 4 | tangent, DEC3N (**likely**) |
| 5 | 9 | 4 | binormal, DEC3N (**likely**) |
| 6 | 17 | — | never used |

Some prims have **no normal stream**: these parts (lights, exhaust, brakes,
springs …) are shaded entirely by an object-space normal map in the game.
Flare sprites store something else in slot 0 (length ≈ 1.41).

UVs are DirectX (v down); Blender needs `v' = 1 - v`.

### 3.3 Index buffer (`DXIB`, data at chunk + 0x50)

u16 indices.

### 3.4 Coordinate system

Game space: right-handed, **Y up, +Z = car front, +X = car left**.
Blender: `(x, y, z)_game → (x, -z, y)`.  This is a pure rotation (no
mirroring), winding stays the same.  Units are metres.

---

## 4. `.3DD` (scene)

```
MBNA   material banks (MBNK: list of 8-byte material names)
OBJA   HASH + OBJ.  (one per geometry: LOD count, bounding sphere)
INSA   HASH + INS.  (instances)
HIEA   HASH + HIE.  (hierarchy)
REAL
```

### 4.1 INS. (0xB0 bytes) (**confirmed**)

| Offset | Type | Meaning |
|---|---|---|
| 0x10 | float[16] | local matrix, row-major, row vectors (translation in row 4) |
| 0x54 | u32 | offset of the `MBNK` (material bank) used by this instance |
| 0x58 | u32 | -1 |
| 0x60 | u32 | offset of the object's HASH entry in `OBJA`, 0 = dummy |

The object name equals the `GEOM` name in the `.3DG`.  A `PRIM`'s material
index points into the instance's `MBNK` list.

### 4.2 HIE. (0x20 bytes) (**confirmed**)

| Offset | Type | Meaning |
|---|---|---|
| 0x14 | u32 | offset of the `INS.` |
| 0x18 | u16 | child count (**likely**) |
| 0x1C | u32 | offset of the parent `HIE.` (0 = root) |

Matrices are local to the parent.  World = local × parent world.

**The game needs every dummy**: missing or mismatching hierarchy entries
crash the game.

### 4.3 Typical hierarchy (CLK_55)

```
SCENE01
├─ D_CAR
│  ├─ BODY_HR, BODY_LR, BOTTOM, KIT_1, PLATE, WIPER_L/R, SPRG_*, FA_* …
│  ├─ DOOR_L > WND_L1, WND_L2, RV_L, INT_LR_L, D_INT_HR_L
│  ├─ COCK_LR > steering, seats, driver markers (hands, feet, seats)
│  └─ FORK_xx > STIRRUP_xx > DISC_xx > BRAKE_xx, WLR_xx, D_RIM_xx, D_TIRE_xx
├─ D_SHADOW > DS-CA_*
└─ D_SPLANE
```

`D_RIM_*` / `D_TIRE_*` are mount points: rims and tyres come from other
banks (the common bank has a tyre library `T_13P` … `T_20P`).

---

## 5. `.2DM` (materials)

```
LAYA   LAY.  texture slots
PARA   PAR.  shader + parameters
MATA   HASH + MAT.
MTPA, UVAA (empty in samples)
REAL
```

Chain: `MAT.` → `PAR.` (pointer at MAT + 0xE0) → `LAY.` (pointer at PAR + 0x54).

### 5.1 MAT. (0xF0 bytes)

| Offset | Type | Meaning |
|---|---|---|
| 0x20 | u8[16] | render states, see below |
| 0xA0 | float4 | diffuse (**confirmed**, D3DMATERIAL9 order) |
| 0xB0 | float4 | ambient |
| 0xC0 | float4 | specular |
| 0xD0 | float4 | emissive |
| 0xE0 | u32 | offset of `PAR.` |

Render state bytes (MAT + 0x20 + n):

| n | Meaning |
|---|---|
| 1 | 2 on additive flare materials (**likely**) |
| 3 | 2 / 3 (**unknown**) |
| 5 | 0 / 1 (**unknown**) |
| 7 | alpha-test reference (0, 2, 127, 204) (**confirmed**) |
| 8 | source blend, D3DBLEND (**confirmed**) |
| 9 | destination blend, D3DBLEND (**confirmed**) |
| 10 | 6 opaque / 1 blended (**unknown**) |

Blend combinations seen: `2/1` opaque, `5/6` alpha blend, `5/2` additive
(flares), `9/1` multiply (shadow).  Alpha ref ≥ 0x20 means a real cut-out;
small values (2) only mean "alpha > 0".

### 5.2 PAR. (variable size)

| Offset | Type | Meaning |
|---|---|---|
| 0x10 | u8[8] | header (2, 1) |
| 0x18 | u8[8] | shader id |
| 0x20 | u8[48] | shader feature flags |
| 0x50 | u32 | parameter count `n` |
| 0x54 | u32 | offset of `LAY.` |
| 0x60 | n × (u32 id, u32 type, u32 size, u32 0) | parameter table (type 2, size 16) |
| 0x60 + n·16 | n × float4 | parameter values |

Shader ids seen:

| Id | Shader |
|---|---|
| `57736c1cb8573118` | standard |
| `f85eae55c4df88c2` | normal mapped |
| `efbeadde6ba9dafc` | flare (unlit, additive) |
| `ee8945bc32ce78ac` | shadow (multiply) |
| `ff8945bc32df78ac` | unlit colour (LOD wheels, D_SHADOW) |
| `2a94d3318334381b` | plate (normal mapped) |
| `4e5c0da09021b1ca` | brake disc (normal mapped) |

Parameters:

| Id | Meaning |
|---|---|
| 0x1B | x = specular power (**confirmed** by value ranges 3–25) |
| 0x3E | x = reflection intensity, y = fresnel power, z = fresnel minimum (**likely**, matches game behaviour) |
| 0x7A | shader specific: paint tint on paint, flare parameters on flares; **zeroed by ZModeler exports** |
| 0x7B | colour (**unknown**) |
| 0x7C | scalar (**unknown**) |
| 0x82–0x84, 0xD5, 0x4E, 0xCA | **unknown** |

Feature flags (index into the 48 bytes):

| Index | Meaning |
|---|---|
| 0x09 | set when the material has a gloss texture (**likely**) |
| 0x17 | 0 on normal-mapped and unlit shaders, 1 on the standard shader |
| 0x28 | takes the car paint colour (ZModeler's `PNT`) (**likely**) |
| 0x2C | gloss texture used as alpha (MIRROR, TS_LOGO, PAINT1, disc) (**likely**) |

### 5.3 LAY. (0x120 bytes)

8 slots of 0x20 bytes at LAY + 0x20.  **Slot positions matter** (fixed by
the shader template); unused slots of a template keep their type name with
an empty texture.

| Offset | Type | Meaning |
|---|---|---|
| 0x00 | char[8] | slot type: `DETAIL`/`COLOR`, `DETAIL2`, `NORMAL`, `GLOSS`, `REFLECTION`, `GLOSSLIGHT`, `TEXLIGHT`, `MATERIAL`, `SHADOW` |
| 0x08 | char[8] | texture name |
| 0x18 | u8 | address mode U (D3DTADDRESS) |
| 0x19 | u8 | address mode V |
| 0x1A | u8 | 1 (**unknown**) |

Address modes: `1` repeat (**confirmed** by tyre UVs), `2` mirror, `3` clamp,
`4` border (D3D9 values, **likely**; 2 vs 3 not provable from UVs in 0…1).
Unused slots: `01 01 01`; typical car textures: `02 02 01`.

### 5.4 Slot meanings

| Slot | Meaning |
|---|---|
| DETAIL / COLOR | colour texture (× diffuse) |
| DETAIL2 | second detail texture |
| NORMAL | normal map (see 6.2) |
| GLOSS | specular / gloss mask |
| REFLECTION | cubemap selector (see 6.3) |
| GLOSSLIGHT | **glow mask**: R = brake, G = reverse, B = headlight |
| TEXLIGHT | lit-state texture of a light |

---

## 6. `.2DB` (textures)

| Offset | Type | Meaning |
|---|---|---|
| 0x20 | char[8] | name |
| 0x28 | u16, u16 | width, height |
| 0x2C | u16 | 1, or 6 for cubemaps |
| 0x2E | u8 | mip count |
| 0x30 | u8 | flags (0x84 DXT1, 0x88 DXT5, 0x90 ARGB, +0x40 cube) |
| 0x3C | u8 | format: 0x33 DXT1, 0x37 DXT5, 0x1D A8R8G8B8 |
| 0x40 | u32 | bits per pixel × 256 (0x400, 0x800, 0x2000) |
| 0x50 | … | pixel data, full mip chain |

Conversion to DDS = DDS header + the same bytes.  Cubemaps: six faces
(+X, −X, +Y, −Y, +Z, −Z), each with its full mip chain, plus 16 bytes of
padding: the same layout as a DDS cubemap.

### 6.1 Formats

- DXT1 / DXT5: most textures.
- A8R8G8B8 (B,G,R,A in memory): all normal maps.

### 6.2 Normal maps

The game's maps are **Y up**: R = X, G = up, B = depth.  For Blender:
`(R, 1 − B, G)`.

- `WS_*`: **object-space** normal maps (part shape baked in)
- `TS_*`: tangent-space normal maps

### 6.3 Cubemaps (Common_car.bnk)

| Name | Meaning |
|---|---|
| CUBEMAP | selector: replaced in-game by the captured scene reflection (sharp) |
| CUBEMAPB | selector: same, blurred |
| CUBEINT | static interior cubemap |
| CUBEINTB | static interior cubemap, blurred |

The textures in the common bank are generic fallbacks (Hawaii scene).


---

## 7. Other banks (non-car)

Same file formats; differences found in the game's `Euro/Bnk`:

- **Several models per bank**: files group by name (`MAN_BODY.3DG/.3DD/.2DM`,
  `MAN_LOD.*` ...).  `.2DM` files without geometry (`*_MAT`, `*_COLORS`,
  `MAT`) are extra material sets. (**confirmed**: bodies, clothes, pedestrians)
- **Sibling PRIMs**: avatars / clothes write an empty `GEOM` (size 0x10)
  followed by its `PRIM`s as siblings in `GEOA`. (**confirmed**)
- **Skinned vertices**: 8-entry descriptor; slot 6 (type 17) + slot 7
  (type 20) = 16 bytes per vertex together, stored after all other
  streams.  Each PRIM has a `BONE` child chunk: u32 bone palette.
  Split between weights / indices and the skeleton (`.xsb`?) **unknown**.
- **Rims**: `.3DD` without `HIEA` (single instance). (**confirmed**)
- **Terrain** (`Level/<island>/Area-a/Area-a-b/Sector-a-b-x-y.bnk`,
  `Area-a-b.bnk`): `OBJA` holds `HMAP` instead of `OBJ.`; HMAP + 0x20 /
  + 0x28 = size X / Z (384 m sector, 3072 m area = 8 x 8 sectors).  The
  `.3DG` has one PRIM without buffers and one `DXVB` whose data starts at
  chunk + 0x10: 257 x 257 float32 heights (row-major), 3 padding floats.
  -100 = sea / no data.  Sector x and x+1 share their last / first column
  exactly (**confirmed**); sectors y and y+1 match with a 128-sample shift
  (**unexplained**), so world placement is not decoded.  `*-O` files in a
  sector bank are normal object models; `.pmi`, `.shk`, `.prp`, `.rd`,
  `.pen`, `.psa` (props / instances / roads?) are **unknown**.
- Interior scenes (`Interior/*.bnk`) also hold `.anm`, `.bas`, `.cin`,
  `.sce`, `.bin` (animations, cinematics; **not read**).
