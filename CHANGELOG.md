# Changelog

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
