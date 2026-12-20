# Changelog

## 0.22.0
- "Fix materials" (TDU Traffic checklist panel) and "Set up like vanilla"
  (TDU Material panel, shown for any material without TDU settings):
  - sets a material up like its vanilla traffic counterpart, from its name:
    shader, flags, parameters, blend, texture slots, preview;
  - templates come from vanilla Compact1 (FRL_G, GYRO from Police1), stored
    in `traffic_templates.json`, so the game files aren't needed;
  - `P_FL` / `P_FR` / `P_RL` / `P_RR`: paint with the light layers; other
    zones: paint (bumper zones with the scratch map `TS_RAY`); `GLASS_*`,
    `FRL_*`, `PERSO`, `SHADOW`, `D_SHADOW`, `P_LR`, rims, tyres, brake disc,
    wheel LOD;
  - follows the car's `LTG_` / `LGT_` texture spelling.
- Warnings: a `P_` name that isn't a game zone (`P_RF`: "did you mean
  P_FR?"), glass names the game doesn't look up, `D_SHADOW`'s car-specific
  texture, painted meshes with fewer than 3 UV maps.
- Model scope by default only touches materials without TDU settings;
  "Also reset set-up materials" overwrites the others too.
- Fixed: a texture lookup failed after the Blender file was reloaded.

## 0.21.0
- New doc `docs/traffic-materials.md`: what every traffic material name
  does, from all 23 vanilla banks and the game executable:
  - the 29 damage zones the game hashes (`P_` + zone or the bare name);
  - `P_` prefix = traffic paint colour;
  - lights on `P_FL` / `P_FR` / `P_RL` / `P_RR`;
  - breakable glass `GLASS_F/ML/MR/R`;
  - `SP4` + `FRL_G` light bar, `GYRO`, `LOGO`, `PERSO`, flares.
- New "TDU Traffic checklist" panel: required / recommended / optional
  objects and materials for a custom traffic car. It checks the active
  model, or the whole scene for a hand-built one; click a name to select
  it (materials: selects the objects using them and their slot). All 23
  vanilla cars pass the required items.

## 0.20.0
- TDU Traffic panel: one "Physics" section replaces the Hinges and Locks
  boxes.  Every part with physics is listed with a one-line summary
  (swings 0..90 deg, latch 100, breaks off at 300, falls off at 800,
  fixed ...); click a part to edit it:
  - body: mass (inertia scaled with it), friction, bounce
  - lock: Can break on / off, strength
  - each hinge: Swings on / off, Min / Max, Open preview, and for
    breakable hinges Can break off on / off, strength
  Options the file has no constraint for (swinging without a hinge,
  breaking an unbreakable hinge) are shown as not available.
- "Can't break" is written as a threshold of 1e9; "doesn't swing" as
  hinge limits 0 / 0.
- Export now also writes the TDU header copies: the header in front of
  the Havok data holds every rigid body's mass and inertia, and every
  constraint's break threshold (-1 = unbreakable).  0.18 / 0.19 exports
  changed only the Havok copy of the thresholds.
- Header constraints are matched by the rank of the constraint id
  (hkConstraintInstance +0x20), bodies by nearest position (Police1 and
  Bus1 differ by about 3 mm).  Checked on all 23 vanilla traffic banks.
- TruckR trailer wheels have no mass (driven bodies): not editable.

## 0.19.0
- Breakable locks from the .dhk (hkBreakableConstraintData around a
  generic constraint): SP parts (mirrors, cargo boxes, light bar, plates,
  roof planks, spare wheel cover), some bumper corners, and the hood /
  boot lid latches.  When a lock breaks the part falls off (or a latched
  lid swings on its hinge).
- SP parts go to the "Breakable parts" group.
- TDU Traffic panel: "Locks" box with each locked part's break strength
  (editable); SP parts first.
- Export physics (.dhk), formerly Export hinges, also writes changed lock
  strengths.

## 0.18.0
- Hinge export (TDU Traffic panel > Export hinges): writes the hinges as
  they are in Blender (HINGE_* empty position and arrow, Min / Max limits,
  breaking strength) into the car's .dhk.  Output: a copy of the source
  bank (.bnk) or the .dhk alone.  An existing output file is backed up
  once as <name>.bak.
- The .dhk is patched in place (pivot / axle / perpendiculars in part and
  chassis space, limits, threshold): same size, every pointer unchanged;
  only hinges that changed are written.  An unchanged export is
  byte-identical except for the file-table value below.
- Bank copy: the .dhk's file-table value (offset +12 of its entry) is set
  to 0, as the community bank tools do; the header value at 0x04 is kept.
  Not yet tested in the game.
- Hinge positions are relative to the game's 3DD part positions, so moving
  the parts themselves in Blender has no effect on the export.
- Active hinge: Min / Max / Breaks at fields in the panel.

## 0.17.0
- Traffic cars are their own kind ('traffic'): banks with a .dhk, or a
  PERSO driver and no rim mounts.
- Hinges from the .dhk (Havok limited hinges): one HINGE_<part> empty per
  hinge, child of the part, arrow = axle.  The parts keep their game
  origin (3DD position, used by the hierarchy check); an "Open" angle per
  hinge swings the part around it, clamped to the game limits (hood 0-90,
  boot lid 0-45, bumpers +-45 from either end, bus doors 0-100).
  "Close all" puts them back.
- N panel split per kind: TDU Car (lights, car groups, hierarchy),
  TDU Traffic (paint colour, lights + police light bar, hinges, traffic
  groups, hierarchy), TDU Model (avatars, props, terrain).  The panel
  follows the active object; with none selected, every kind present.
- Police light bar (GYRO material) switches with its own toggle.

## 0.16.0
- Traffic cars (Vehicules/Traffic*): body paint preview.  The traffic paint
  shader (6664d631...) and the low LOD body (DETAIL = BODY_MAP + DETAIL2)
  show paint colour x BODY_MAP shading (UV 1) with the LTG_OF decals over
  it by alpha (UV 2), instead of the decal sheet as the colour.
- New "Traffic paint" colour in the TDU Lights panel: the game picks the
  colour at runtime, so it is a scene setting, applied live.
- Traffic lights: glow mask / lit texture read on UV 2; the corner panels
  switch with the headlight / brake / reverse toggles.
- TS_RAY / TS_DIRT (scratch / dirt damage maps) are left unconnected.
- Material panel names the traffic paint shader.
- docs/traffic.md: how traffic banks are built.

## 0.15.8
- Empty banks (DEFAULT_GLOVES.BNK) report "the bank is empty" instead of
  an IndexError.

## 0.15.7
- Vertex element type 6 = float3 (12 bytes; normals of some avatar meshes,
  e.g. DEF_BOT).  It was read as 4 bytes, so every stream after it (UVs)
  came from the wrong offset.

## 0.15.6
- Preview colour texture for other avatar slots (HAIR on eyebrows, hair,
  beards ...): first textured slot that is not a normal / gloss / mask map.

## 0.15.5
- Banks with more than 255 files (COMMON_CLOTHES: 266) use a u16 order
  table: file names were paired with the wrong data.
- A .3DD without instances no longer stops the import (one object per
  geometry instead).

## 0.15.4
- Missing-texture warning no longer points to the common car bank for
  non-car models (LOD body FRONT / BACK maps exist in no bank).

## 0.15.3
- Avatar skin: texture alpha (a mask) no longer cuts holes into the body.
- Solid view "Material" colour = diffuse x average texture colour (was
  white for textured parts).

## 0.15.2
- Avatar materials preview with their real colour texture: SKIN on bodies
  (was the grain map BODIES_DETAIL), TEX on eyes / teeth, the first slot on
  clothes.

## 0.15.1
- Banks in the Avatar folder automatically take textures from the shared
  avatar banks (COMMON_MAPS, COMMON_CLOTHES, COMMON_BODIES), like cars from
  Common_car.  Option "Shared avatar banks".

## 0.15.0
- Imports any TDU1 bank, not only cars: rims, avatar bodies, clothes,
  pedestrians, house / shop interiors, FX (sky dome ...), world sectors.
- Banks with several models (COMMON_BODIES, DEFAULT_TOPS, PEDESTRIANS,
  sector terrain + objects) import every model into its own collection;
  the new "Models" option picks some by name.
- Geometry with the PRIMs written after an empty GEOM (avatars, clothes)
  is read (was imported without faces).
- Unresolved folded names that look alike stay distinct (`name~2`): whole
  interior scenes were lost because 24 geometries collapsed into 6.
- Terrain heightmaps (HMAP) of world sectors / areas as grid meshes, at
  their own origin (world placement not decoded yet).
- .3DG without .3DD imports one object per geometry; unreadable models in
  a bank are skipped with a warning instead of failing the import.
- Car display groups and car panels only apply to cars.

## 0.14.1
- (installed version; changes up to here not in this changelog)

## 0.12.1
- Name resolver can no longer fail: names end at the first zero byte
  (ZModeler leftover bytes), printable names are kept as they are.

## 0.12.0
- Seven display groups with eye toggles (Exterior, Interior, Wheels, LOD
  exterior, LOD wheels, Shadow, Flares & effects).

## 0.11.x
- Texture address modes from the slot settings (U/V), editable per slot.
- Liveries: opaque `PAINT*` materials use the colour texture alpha as a
  livery mask; transparent paint parts stay transparent.

## 0.10.0
- Original game hierarchy in one collection; materials only on the mesh.
- Check hierarchy / Restore missing dummies.

## 0.9.x
- Light functions by material name (LGT_FL/FR headlights via blue channel,
  LGT_RL/RR brake/reverse only).
- Solid view "Texture" mode shows the right texture / material colour.

## 0.8.0
- Glow mask (R brake, G reverse, B headlight) with scene light switches.

## 0.7.0
- TDU Material panel (Material tab + 3D view sidebar); preview inside one
  node group.

## 0.6.x
- Shader features derived from slots (no ZModeler name tags needed); paint
  flag as a checkbox.

## 0.5.x
- Cubemap reflections driven by PAR 0x3E; gloss map as alpha.

## 0.4.0
- Cubemaps (cube DDS + equirect for Blender), game environment as World.

## 0.3.0
- Common bank preference; shared textures loaded on demand.

## 0.2.x
- Materials read 1:1 (MAT/PAR/LAY), raw records kept, byte-exact write-back.
- 32-bit ARGB normal maps, WS_ (object space) / TS_ (tangent space).
- Custom normals fixed (smooth before setting), missing normal streams.

## 0.1.0
- First import: geometry, hierarchy, materials, 2DB textures.
