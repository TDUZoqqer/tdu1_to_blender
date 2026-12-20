# Traffic cars (Vehicules/Traffic1)

Findings from the vanilla banks in `Euro/Bnk/Vehicules/Traffic1` (Nov 2006:
Compact1-3, Fullsize1, Limousine1, Minivan1, Pick_Up1, Police1, Pompier1,
SUV1-6, Taxi1, Bus1, Truck1-3, TruckR1-3).  Checked in detail on Compact1
and Police1, compared with the regular car 300_C.

Markers as in formats.md: **confirmed** (seen in the data), **likely**,
**guess**.

## 1. Bank contents

One bank per car, one model:

```
Compact1.3DG / .3DD / .2DM   geometry, scene, materials
Compact1.dhk                 Havok physics (breakable parts), see 4
body_map.2db                 baked body shading, 512 x 256, DXT1, grey
ltg_of.2db                   decal sheet: lights off, grille, plate, trim (alpha = coverage)
ltg_on.2db                   lit state of the lights
ltg_g.2db                    glow mask (R brake, G reverse, B headlight)
glass.2db                    windows
gyro_of / gyro_on / gyro_g   light bar (Police1 only), same scheme as ltg_*
```

Everything else comes from **Common_car.bnk**: `TS_RAY`, `TS_DIRT`
(tangent normal maps: scratches / dirt), `LIGHT_FX`, `SHADOW`, `TIRE`,
`BOTTOM`, `GLASS_B`, `LOD`, `BRAKE` / `WS_BRAKE`, and the rim textures
`COMPACT1`, `COMPACT3`, `TYPE4`, `WS_COMPACT1`, `WS_SUV1` ... (**confirmed**).
No interior bank (`_I`), no rim bank.

## 2. Hierarchy

```
SCENE01
├─ D_CAR
│  ├─ BODY                       whole shell, one prim per paint panel (see 3)
│  │  ├─ HOOD, BUMP_F, BUMP_R, DOOR_R (= tailgate / boot lid)   separate, physics parts
│  │  ├─ PERSO                   driver silhouette (black, 176 tris)
│  │  └─ SP4                     light bar (Police1) > FA_G_A/B/G/R > FA_G_x1..4 flares
│  ├─ BODY_LR                    low LOD, whole car in one mesh
│  ├─ FORK_xx > STIRRUP_xx > DISC_xx (mesh: brake disc, 2 tris)
│  │                              ├─ RIM_xx   rim + tyre in one mesh (TIRE + TYPEn)
│  │                              └─ WLR_xx   wheel LOD
│  └─ FA_*                       flares, same names as regular cars
├─ D_SHADOW, D_SPLANE            as regular cars
└─ CLIPS                         empty dummy (purpose unknown)
```

Differences from a regular car (300_C), all **confirmed**:

| | Regular car | Traffic car |
|---|---|---|
| Body | `BODY_HR` + separate `BOTTOM`, `KIT`, `PLATE`, `WIPER_*`, `SPRG_*`, doors L/R | one `BODY` with children `HOOD`, `BUMP_F`, `BUMP_R`, `DOOR_R`, `PERSO` |
| Interior | `COCK_LR` + `_I` bank | none, `PERSO` silhouette only |
| Wheels | `DISC_xx` dummy with `BRAKE_xx`, `WLR_xx`, mounts `D_RIM_xx` / `D_TIRE_xx` (rims and tyres from other banks) | `DISC_xx` is a mesh; `RIM_xx` holds rim **and** tyre; no mounts |
| Wheel chain offsets | `FORK` at the wheel, `STIRRUP` / `DISC` at 0 | offsets that cancel: `FORK` near the wheel, `STIRRUP` moves back to the car origin, `DISC` moves to the wheel again; the world position of `DISC` is the wheel centre |
| Extra | | `CLIPS` dummy at the root |

The four wheels share one `RIM`, one `DISC` and one `WLR` geometry
(instances), like the flares.

## 3. Materials

### Paint panels: shader `6664d63183343866` (traffic paint)

`BODY` has one prim per area, each with its own material:
`P_F` front, `P_R` rear, `P_FL` / `P_FR` / `P_RL` / `P_RR` corners,
`P_ML` / `P_MR` sides, `P_RO` roof, `P_BF` / `P_BFL` / `P_BFR` / `P_BR`
bumpers, `P_HO` hood, `P_B` / `P_R` tailgate.

The areas match the Havok collision boxes in the `.dhk` (`BODY_FL`,
`BODY_MR`, `ROOF`, `BUMP_F` ...).  **Likely** the split lets the game damage
or dirty one area at a time (`TS_RAY` = *rayures*, scratches; `TS_DIRT`).

Slots (fixed order):

| Slot | Texture | UV set (**likely**, from the UV ranges) |
|---|---|---|
| 0 `SHADOW` | `BODY_MAP`: baked shading of the whole car, grey | UV 1 (whole car unwrapped in 0..1) |
| 1 `DETAIL` | `LTG_OF`: decal sheet, alpha = where it covers the paint | UV 2 (panels without decals have all UV 2 on one point with alpha 0, e.g. the roof) |
| 2 `NORMAL` | `TS_RAY` or `TS_DIRT` (common bank) | UV 3, tiling (-0.5 .. 1.6) |
| 3 `REFLECTION` | `CUBEMAP` | |
| 4 `GLOSSLIGHT` | `LTG_G` on `P_FL` / `P_FR` / `P_RL` / `P_RR` only | |
| 5 `TEXLIGHT` | `LTG_ON` on the same four | |

So the paint colour is not in a texture: colour (set by the game, traffic
colours are random) x `BODY_MAP` shading, then `LTG_OF` decals over it
by alpha.  Lights are **not separate objects**: the corner panels carry the
light textures, the glow mask switches them like on regular cars.

Values (Compact1): diffuse 1, specular 0.12-0.21, PAR 0x1B = 7,
0x3E = (0.2, 3.0, 0, 0), 0x7A = grey 0.78-0.85, 0x7B = grey 0.45-0.50,
0x7C = 1, 0x4E = 1.  0x7A / 0x7B differ slightly per panel: **guess**,
two paint tones (base / shade) replaced by the traffic colour at runtime.
Shader flags 24, 25, 42 are set only on this shader; 43 on the panels with
lights.

### Other materials

| Material | Shader | Notes |
|---|---|---|
| `P_LR` (BODY_LR) | standard `57736c1cb8573118` | `DETAIL` = `BODY_MAP`, `DETAIL2` = `LTG_OF`, `GLOSS` = `BODY_MAP`; 2 UV sets |
| `GLASS_*` | standard, blend 5/6 | `GLASS` + `GLASS_B` (common) |
| `BOTTOM`, `PERSO` | standard | `BOTTOM` texture; `PERSO` diffuse black |
| `TYPE1` / `TYPE2` (rim) | brake-disc shader `4e5c0da09021b1ca` | `MATERIAL` empty, `DETAIL` / `GLOSS` / `SHADOW` = rim texture (`COMPACT1` ...), `NORMAL` = `WS_<rim>` |
| tyre (`TYPE1_F_...`, name folded) | standard, alpha ref 254 | `TIRE` |
| `BRAKE_F_01` | brake-disc shader | `BRAKE` / `WS_BRAKE` |
| `WLR_FR_01` | standard, alpha ref 204 | `LOD` |
| `FRL_F/L/S/W`, `FRL_G` | flare `efbeadde6ba9dafc`, additive | `LIGHT_FX` |
| `GYRO` (Police1) | standard | `GYRO_OF` / `GYRO_G` / `GYRO_ON`, flag 47 |
| `D_SHADOW`, `SHADOW` | as regular cars | |

## 4. `.dhk`: Havok physics (**confirmed**)

A serialized Havok 3 physics system (`hkPhysicsSystem`, `hkRigidBody`,
`hkBoxShape`, `hkListShape`, `hkLimitedHingeConstraintData`,
`hkBreakableConstraintData`).  Bodies: `CHASSIS`, `HOOD`, `BUMP_F`,
`BUMP_R`, `DOOR_R`, each part with `_0` / `_1` (constraint pivots,
**likely**).  Collision boxes named after the panels (`BODY`, `BODY2`,
`BODY_FL` ... `ROOF`, `BUMP_BFL`, `MP_BFL`).

The detachable parts hang on **limited hinges** that are **breakable**
(`isBroken`, `removeWhenBroken`): hood and boot lid swing open in a crash
and can come off, bumpers too.  This is why those parts are separate
objects under `BODY`.  A traffic mod has to keep these names, or the
physics file no longer matches.

### Hinge data (decoded)

Havok packfile at the magic `57 E0 E0 57 10 C0 C0 10` inside the .dhk
(the TDU header before it lists the shape and constraint names).  In the
`__data__` section (offsets from its start, pointers via global fixups,
classes via virtual fixups):

- `hkRigidBody` +0x50 -> motion: rotation rows at +0x10/+0x20/+0x30,
  translation at +0x40 (car space; equals the part's 3DD position).
- `hkConstraintInstance` +0x0C constraint data, +0x10 body A (the part),
  +0x14 body B (the chassis).
- `hkBreakableConstraintData` +0x0C wrapped data, +0x14 float threshold
  (300, 1000 on one Police1 bumper hinge).
- `hkLimitedHingeConstraintData` (144 bytes): +0x0C min angle, +0x10 max
  angle (radians), +0x20 pivot, +0x30 axle, +0x40 / +0x50 perpendiculars
  (body A space); +0x60 / +0x70 / +0x80 the same in body B space.
- `hkGenericConstraintData`: the latches holding hood / lid shut, and the
  mesh-less corner bodies (BUMP_BFL / BFR); not used.

| Part | Hinges | Limits |
|---|---|---|
| HOOD | 1, rear edge, axle X | 0 .. 90 |
| DOOR_R (boot lid) | 1, front edge, axle X | 0 .. 45 |
| BUMP_F / BUMP_R | 2, one at each end, axle ~ front-back, breakable | -45 .. 45 |
| Bus DOOR_RL / RR | 1 each, vertical | 0 .. 100 |

### TDU header (decoded)

In front of the Havok packfile:

- name lists: shape names with their body index (BODY, ROOF, BODY_FL ...
  share the chassis, index 0), constraint names `<PART>_0`, `<PART>_1`
  with their index and a flag (1 = lock, 0 = hinge).
- body block: u32 count, pad `CD CD CD CD`, then 0x80 per rigid body:
  rotation rows +0x00, translation +0x30, inertia tensor rows +0x40, mass
  in kg +0x70.  Chassis first (1209 kg compact .. 4106 kg Truck2).
  Matches the Havok bodies by position (within a few mm).
- constraint block right after: u32 count, pad, then 0x10 per constraint:
  break threshold, -1 for unbreakable.  Header index = rank of the
  hkConstraintInstance id at +0x20.

Havok copies: hkRigidBody +0x5C friction (0.7, chassis 0.5), +0x60
restitution (0.4); motion +0xC0 and +0xFC = 1 / mass, +0xF0 inverse inertia
diagonal.  TruckR trailer wheels: 1 / mass = 0 (driven bodies).

### SP parts and locks

`SP1`..`SP4` / `SP_1`.. are detachable extras, children of BODY or of the
tailgate `DOOR_R`: side mirrors, cargo boxes (`CART`, `CARTON`, `PLO`),
the police light bar (with its `FA_G_*` flares), plates, roof planks
(`PLANCHE`), a spare wheel cover.  Each has its own rigid body in the .dhk
and one constraint `<name>_0`: a breakable generic (fixed) constraint.
Thresholds: Truck1 cargo 2 (falls off at once), SUV4 plates 150, mirrors
300-500, Police1 light bar 800.  The bodies match the meshes by position,
not by name (Minivan1: meshes SP2 / SP3, bodies named SP3 / SP4).  The same
lock type holds hood / boot lid shut (latch, 100-200) and some bumper
corners (Pick_Up1 rear, 500).

### Bank file table

Entries are 16 bytes: offset, size, type id (0x02D47B74 for models and
textures, 0x02D47B75 for .dhk), and a 32-bit value per file.  Vanilla
banks have a non-zero value (not a CRC32 of the file); the installed
modded banks (Traffic/Minivan1, Fullsize1) have 0 for every file and a
different header value at 0x04 (not a CRC32 of any obvious range), so the
game most likely checks neither.

## 5. Importer status

Since 0.18.0 the hinges can be written back (Export hinges): see the
CHANGELOG.

Since 0.17.0 traffic banks import as their own kind with hinge empties and
an "Open" angle per hinge (TDU Traffic panel); the parts keep the game
origin, which the 3DD needs.

Since 0.16.0 the preview builds traffic paint as paint colour x `BODY_MAP`
(UV 1) with `LTG_OF` over it by alpha (UV 2); the light textures use UV 2.
The colour is the scene setting "Traffic paint" (TDU Lights panel).
`TS_RAY` / `TS_DIRT` are added but not connected: at full strength they
streak the body, so the game most likely fades them in with damage / dirt.
