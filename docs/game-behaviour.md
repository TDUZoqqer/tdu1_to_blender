# TDU1 game behaviour and modding rules

Rules that come from the game (or from modding experience), not visible in
the file layout alone.  Source is noted where known.

## Lights

Source: Maxim (modding experience), matched against CLK_55.

The light function is decided by the **material name**:

| Material | Glow mask channels |
|---|---|
| `LGT_FL`, `LGT_FL1`, `LGT_FR`, `LGT_FR1` | R brake, G reverse, **B headlight** |
| `LGT_RL`, `LGT_RR` (+`1`) | R brake, G reverse (B = turn signal, unused by the game) |
| anything else | no light function (does not light up, or stays on) |

- `TEXLIGHT` slot: lit-state texture (e.g. `LGT_RON`), `DETAIL`: off state
  (`LGT_ROF`).
- `GLOSSLIGHT` slot: glow mask (e.g. `LGT_R_G` red/green, `LGT_FG` blue).

## Paint and liveries

Source: Maxim.

- `PAINT*` materials take the car paint colour.
- A `PAINT*` material with a colour texture that is **opaque** (blend
  One/Zero, no alpha test) is a **livery**: the texture alpha masks the
  livery over the paint colour; nothing becomes transparent.
- Paint parts set to alpha blend / alpha test (wheel arches, fuel caps …)
  are transparent as usual.
- Other parts that take the paint colour (ZModeler `PNT`) are marked by
  shader flag 0x28.

## Gloss as alpha

Materials with an alpha test but no colour texture use the **gloss map as
alpha** (CLK_55: `MIRROR`, `TS_LOGO`; shader flag 0x2C).

## Reflections

Source: Maxim.

- The `REFLECTION` slot texture name is a selector: `CUBEMAP` / `CUBEMAPB`
  are replaced by scene reflections captured in-game (sharp / blurred);
  `CUBEINT(B)` is a static interior cubemap.
- The reflection intensity is a material value (PAR 0x3E.x), not cosmetic.
  Example values: chrome grille / paint / glass 1.0, springs 0.6, brake
  disc 0.4, plate 0.1, fork 0.05.

## Hierarchy

Source: Maxim.

- **Every dummy is required.**  Missing dummies or a mismatching hierarchy
  crash the game.
- Root: `SCENE01 > D_CAR`.  Wheel chain: `FORK > STIRRUP > DISC > parts`.

## ZModeler 2 filter conventions (legacy)

The ZModeler filter encodes shader choices as **tags in the material name**,
`NAME (TAG TAG)`.  On export it cuts the name at `(` and searches the tags:

| Tag | Meaning |
|---|---|
| `BMP` | normal map (normal-mapped shader); without it normal maps break in-game |
| `LIT` | condition-light texture (TEXLIGHT) |
| `GLT` | gloss-light texture / glow mask (GLOSSLIGHT) |
| `CLR` | unlit colour shader (flares, shadows, LOD wheels) |
| `PNT` | takes the car paint colour (set automatically for names containing PAINT) |

The game itself does not know these tags: it stores shader id, flags and
slot layout.  The Blender add-on derives the same information from the
material's slots, so **no tags are needed** in Blender.

Known ZModeler export losses (compared with the original bank):

- PAR param 0x7A zeroed
- unused template slots removed from `LAY.`

## Display groups (add-on convention)

| Group | Names |
|---|---|
| Exterior (HQ) | everything not below |
| Interior | `COCK`, `STEER`, `SEAT`, `BACK`, `HAND`, `FOOT`, `PSG`, `DVR`, `GEAR`, `RADIO`, `INT_`, `D_INT_`, `HBK` |
| Wheels | `FORK`, `STIRRUP`, `STIR`, `DISC`, `BRAKE`, `SPRG`, `D_RIM`, `D_TIRE` |
| LOD exterior | `*_LR` with a `*_HR` twin |
| LOD wheels | `WLR_*` |
| Shadow | `D_SHADOW`, `DS-CA_*`, `D_SPLANE` |
| Flares & effects | `FA_*`, `EXH_FX*` |
