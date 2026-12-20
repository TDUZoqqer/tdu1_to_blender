# Traffic car materials: what each name does

What the material names on traffic cars (`Euro/Bnk/Vehicules/Traffic1`)
are for, and which ones the game looks up by name.

Sources:
- a survey of all 23 vanilla traffic banks (83 material names);
- the game executable (`TestDriveUnlimited.exe`, 2007-07-18): which names it
  contains, and the code that reads them.

Markers: **confirmed** (seen in the data or the code), **likely**, **guess**.

## How the game finds materials

Names are matched as **64-bit hashes of the material name**, not by shader
or texture. So the *name* is what gives a material its job. Shader, textures
and UVs only decide how it looks.

### Damage zones (confirmed in code)

At startup the game hashes a fixed list of 29 zone names, both as written
and with `P_` in front (`"P_" + name`):

```
TIRES  HO  RO  CHASSIS  BODY
F  R  FL  FR  RL  RR  ML  MR
BF  BR  BFL  BFR  BRL  BRR
DF  DR  DRL  DRR  DFL  DFR
SP1  SP2  SP3  SP4
```

Two functions use this table:
- one finds, for a zone, the material in the model with that name;
- the other finds, for a material, its zone.

A material counts as a zone if its name is the zone or `P_` + the zone.
`P_BFL` and `BFL` both mean "front-left bumper corner"; vanilla uses both
spellings (`BFL`, `DFR`, `ML`, `RO`, `SP1` appear as bare names in one bank
each).

The zones match the collision boxes in the `.dhk` (`BODY_FL`, `ROOF`,
`BUMP_BFL` ...). **Likely** use: a hit on a zone's collision box damages that
zone's material. The traffic paint shader has a `TS_RAY` (*rayures*,
scratches) or `TS_DIRT` normal map in slot 2, which is what that damage
would show. A name that is **not** on the list (e.g. `P_HOOD`) still gets
the paint colour (see below) but no damage zone.

| Zone material | Area | Usually on |
|---|---|---|
| `P_F` | front panel (nose, grille area) | BODY |
| `P_R` | rear panel | BODY (or DOOR_R) |
| `P_FL` / `P_FR` | front corners / wings, **carry the headlights** | BODY |
| `P_RL` / `P_RR` | rear corners / quarters, **carry the tail lights** | BODY |
| `P_ML` / `P_MR` | left / right side (doors, sills) | BODY |
| `P_RO` | roof | BODY |
| `P_HO` | hood (*capot*) | HOOD |
| `P_BF` / `P_BR` | front / rear bumper | BUMP_F / BUMP_R |
| `P_BFL` `P_BFR` `P_BRL` `P_BRR` | bumper corners (separate pieces on some cars) | BUMP_FL ... or BODY |
| `P_DF` / `P_DR` | front door / rear door (tailgate, boot lid) | DOOR_F / DOOR_R |
| `P_DFL` `P_DFR` `P_DRL` `P_DRR` | individual doors (bus, van) | DOOR_xx or BODY |
| `P_SP1` .. `P_SP4` | the SP parts (mirrors, boxes, light bar) | SP_1 .. SP_4 |
| `TIRES`, `CHASSIS`, `BODY` | whole-car zones: no vanilla material uses them as a paint panel (`BODY` is used on 2 trailers, plain shader) | |

### Paint colour (confirmed in code)

The paint check tests the start of the material name:
- `PAINT`, `PAINT2`: regular-car paint;
- `P_`: traffic paint.

So **every** material whose name starts with `P_` gets the traffic body
colour: the zone panels above and also `P_LR`, the low-LOD body. The colour
is random per spawned car. It isn't in any texture: colour × `BODY_MAP`
shading, with the `LTG_OF` decals over it by alpha.

`P_B`, `GLASS_DR`, `R`, `RL`, `RR`, `RO`, `MR`, `ML` and `SP2`/`SP4` (bare)
also use the traffic paint shader in some banks. Only those that are zone
names (`R`, `RL`, `RR`, `RO`, `ML`, `MR`, `SP2`, `SP4`) get a zone; whether
the colour also needs the `P_` prefix is **likely** yes.

### Lights (confirmed in code)

The light code compares material names against `P_FL`, `P_FR` and `P_RR`,
alongside the regular-car light names `LGT_L` / `LGT_R`. On traffic cars,
lights are **not objects**: the corner panels carry them.
- `GLOSSLIGHT = LTG_G` is the glow mask: R = brake, G = reverse,
  B = headlight.
- `TEXLIGHT = LTG_ON` is the lit look.

So:
- `P_FL` = left headlight, `P_FR` = right headlight (**confirmed** by
  name in code);
- `P_RL` / `P_RR` = tail, brake and reverse lights. `P_RR` is checked by
  name; `P_RL` is **likely** the remaining case.
- **Likely**: damaging a corner zone turns off the light in it (the zone
  table and the light check share the same names).

Put the light textures (`LTG_G`, `LTG_ON`) only on these four materials. On
any other material the glow won't switch.

### Glass (confirmed in code)

`GLASS_F` (windscreen), `GLASS_ML` / `GLASS_MR` (side windows), `GLASS_R`
(rear window) are hashed right after the zones. Every glass material has
`DETAIL2 = GLASS_B` (broken glass, common bank). **Likely**: each window
shatters on its own. `GLASS_LR` is the low-LOD glass (not looked up).
Other names (`MAT_GLASS_F`, `######GL`) are only drawn; they don't break.

### Special parts (confirmed in code unless marked)

| Name | What it does |
|---|---|
| `PERSO` | driver silhouette; looked up next to the lighting parameters (*light specular*): **likely** drawn dark / without reflections |
| `GYRO` | police light bar: `GYRO_OF` / `GYRO_G` / `GYRO_ON` like `LTG_*`; flag 47; the game animates it |
| `SP4` + `FRL_G` | looked up together: the light bar must be part `SP4`, its flares use `FRL_G` (`FA_G_A/B/G/R` 1..4) |
| `LOGO` | taxi roof sign (`SWITCH1..3` textures on/off), looked up by name |
| `REMORK`, `BENE_LR`, `D_SPLANB` | trailer (*remorque*) body, dump bed LOD, trailer shadow plane |
| `BOTTOM` | underside (common texture), no special job |

### Flares (not looked up by material name)

| Material | Objects | Light (**likely**) |
|---|---|---|
| `FRL_L` | `FA_L_FL1/FR1` (+`FL2/FR2`), `FA_R_RL/RR` | headlights, tail lights |
| `FRL_F` | `FA_B_RL/RR` | brake (*frein*) |
| `FRL_S` | `FA_S_RL/RR` | reverse (**guess**) |
| `FRL_W` | `FA_W_FL/FR/RL/RR` | indicators / hazards |
| `FRL_G` | `FA_G_*` | light bar |

The flares are found by **object** name (`FA_%c_FL%d` in the exe). All
`FRL_*` materials are identical: white, additive, `LIGHT_FX`; the game sets
the colour.

### Wheels, shadow, LOD

| Name | Job |
|---|---|
| `TYPE1`..`TYPE4A`, `WHEEL` | rim (rim shader, `WS_*` normal map); free names |
| tyre (`##PE1_F_`, `TIRE`) | tyre, alpha ref 254 |
| `BRAKE_F_01` | brake disc |
| `WLR_FR_01` | wheel LOD (`LOD` texture) |
| `SHADOW` | `D_SPLANE` shadow plane, multiply blend |
| `D_SHADOW` | `D_SHADOW` blob shadow (`<car>_TR` texture) |
| `P_LR` | low LOD body: plain shader, `BODY_MAP` + `LTG_OF`, painted (starts with `P_`) |
| `CARTON`, `CART`, `PLANCHE`, `PLO`, `BORNE` | cargo boxes, planks, bollard: plain textured, free names |

Free names have no job: the game draws them and nothing else.

## Textures in a traffic bank

| Texture | Job |
|---|---|
| `BODY_MAP` | baked shading of the whole car (grey), UV 1 |
| `LTG_OF` | decals (lights off, grille, plates, trim), alpha = coverage, UV 2 |
| `LTG_ON` | lit lights |
| `LTG_G` | glow mask (R brake, G reverse, B headlight) |
| `GLASS` | windows |

Vanilla uses both `LTG_*` and `LGT_*` (5 banks). The spelling only has to
match the material layers.
Common bank: `TS_RAY`, `TS_DIRT`, `CUBEMAP`, `GLASS_B`, `TIRE`, `BOTTOM`,
`LIGHT_FX`, `SHADOW`, `LOD`, `BRAKE`, rim textures.

## Setting up new materials

Name the material for its job (table above), then press **Fix materials**
(TDU Traffic checklist panel) or **Set up like vanilla** (TDU Material panel
of the empty material). It copies the vanilla Compact1 setup for that name.
A `P_` name that isn't a zone still gets the paint setup, plus a warning
with the closest real zone; free names are left alone.

## Custom traffic car checklist

Also in Blender: **TDU Traffic checklist** panel (N panel, TDU tab). It
checks the active TDU model, or the whole scene for a model you built
yourself, and clicking a name selects it. "Required" = on every vanilla car
(or looked up by the game); all 23 vanilla cars pass it.

Hierarchy (object names):
- [ ] `D_CAR`: root dummy (required)
- [ ] `BODY`: the shell, one material per paint zone (required)
- [ ] `PERSO`: driver silhouette, child of `BODY` (required)
- [ ] per wheel FL / FR / RL / RR: `FORK_xx` > `STIRRUP_xx` > `DISC_xx` >
      `RIM_xx` + `WLR_xx` (required; 6-wheel trucks use
      `RIM_L1/L2/R1/R2`, see [traffic.md](traffic.md) for the offsets)
- [ ] `D_SPLANE`: shadow plane (required)
- [ ] `D_SHADOW`, `BODY_LR` (low LOD): recommended

Physics parts: each needs a body in the `.dhk` at the same position.
- [ ] `HOOD`, `BUMP_F`, `BUMP_R`: recommended
- [ ] `DOOR_R`, `SP_1`..`SP_4`: optional

Flares (object names, material in brackets):
- [ ] `FA_B_RL/RR` (`FRL_F`), `FA_S_RL/RR` (`FRL_S`), `FA_W_FL/FR/RL/RR`
      (`FRL_W`): required
- [ ] `FA_L_FL1/FR1`, `FA_R_RL/RR` (`FRL_L`): recommended

Materials:
- [ ] `P_FL`, `P_FR`: headlights and front corner zones (required, with
      `LTG_G` / `LTG_ON`)
- [ ] `P_RL`, `P_RR`: tail lights (recommended; 3 trucks have none)
- [ ] `FRL_L`, `FRL_F`, `FRL_S`, `FRL_W` (required), `PERSO` (required),
      `SHADOW` on `D_SPLANE` (required), `D_SHADOW` (recommended)
- [ ] zones `P_F`, `P_R`, `P_ML`, `P_MR`, `P_RO`, `P_HO`, `P_BF`, `P_BR`;
      `P_LR` on the low LOD; glass `GLASS_F`, `GLASS_ML`, `GLASS_MR`,
      `GLASS_R` (recommended)

Textures in the bank: `BODY_MAP`, `LTG_OF`, `LTG_ON`, `LTG_G`, `GLASS`.

What the checklist cannot check: the `.dhk` itself (bodies and hinges for
new parts need a Havok rebuild), UV sets (paint panels need 3: `BODY_MAP`,
decals, scratch tiling), and the game-side registration of a new traffic
model.
