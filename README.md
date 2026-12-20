# TDU1 to Blender

![Screenshot of a vanilla TDU1 car inside blender.](https://media.discordapp.net/attachments/563037697095237662/1581728899463643268/preview.png?ex=6b202b54&is=6b1ed9d4&hm=934d3a8dc3249d8ce666a77e583dc315ef5e78639d14db1ac581822aed1d26e9&format=webp&quality=lossless)

Blender add-on that imports **Test Drive Unlimited (2006)** banks directly:
cars, traffic cars, rims, avatar bodies, clothes, pedestrians, interiors, FX and world
terrain sectors, from the game's `.bnk` banks: geometry, the full game hierarchy, materials
with their real game values, and textures.  The material values can be
edited in a simple panel and written back to the game format byte for byte;
a full exporter is the next step.

Works with **Blender 4.0+** (tested with 4.5 LTS and 5.3).

## Install

1. Download `io_import_tdu` as a zip (or zip the `io_import_tdu` folder).
2. Blender › Edit › Preferences › Add-ons › Install from Disk › select the zip.
3. Enable "Test Drive Unlimited vehicle importer".
4. In the add-on preferences set **Common bank** to your `Common_car.bnk`
   (shared textures: cubemaps, lights, plates, LOD, brake discs …).

## Import

File › Import › **Test Drive Unlimited (.bnk, .3dg)**

- Opens a `.bnk` directly, or the loose `.3DG` / `.3DD` / `.2DM` files with
  `.2db` textures in a `maps` subfolder.
- Options: materials, textures (2DB → DDS), pack textures, stored normals,
  extra texture folder, strings file (full names for folded long names),
  scale, common bank override, world environment (game cubemap).

## What you get

- **Game hierarchy** exactly as in the file (`SCENE01 > D_CAR > BODY_HR …`),
  all dummies included (the game needs every one of them).
- **A sidebar panel per kind of file** (N › TDU): *TDU Car*, *TDU Traffic*
  or *TDU Model*, depending on the active object, each with its own display
  groups (Exterior (HQ), Interior, Wheels, LOD, Shadow, Flares & effects …).
- **Check hierarchy / Restore missing**: finds missing dummies or broken
  parents before they crash the game, and restores dummies from the stored
  game data.
- **Game normals** applied as custom normals (exact), smooth normals for
  parts the game shades with object-space normal maps.
- **TDU Material panel** (Material tab and N › TDU): shader type, colours,
  specular power, textures per slot with wrap modes, reflection source and
  intensity, transparency mode, paint flag; raw values under Advanced.
  The node tree is a generated preview inside one group node.
- **Lights** (in the TDU Car / TDU Traffic panel): headlights, brake and
  reverse switches driven by the glow mask, with TDU's name rules
  (LGT_FL/FR vs LGT_RL/RR).
- **Cubemap reflections** from the common bank, and the game environment as
  World on request.

## Traffic cars

Banks from `Vehicules/Traffic1` get their own **TDU Traffic** panel:

- **Paint preview**: the traffic paint shader (body shading, decals, light
  textures), with a colour picker, because the game picks a random colour.
  Headlight / brake / reverse switches and the police light bar.
- **Physics** (from the car's `.dhk`, Havok): every part with physics is
  listed with what it does in a crash (*swings 0..90°*, *latch 100*,
  *breaks off at 300*, *falls off* …). Select a part to edit:
  - body: mass, friction, bounce
  - lock / latch: can break on/off, strength
  - each hinge: swings on/off, min/max angle, open preview, and for
    breakable hinges can break off on/off, strength. Move or rotate the
    hinge empty to move the hinge.

  **Export physics (.dhk)** writes the changes into a copy of the bank
  (or the `.dhk` alone), same size, in both the Havok data and the TDU
  header copies. New hinges or new physics parts are not possible yet
  (they need a Havok rebuild).
- **TDU Traffic checklist**: the objects and materials a traffic car needs
  (required / recommended / optional, from the 23 vanilla cars). It checks
  the active model or a hand-built one in the scene, and clicking a name
  selects it.
- **Fix materials** / **Set up like vanilla**: name a material for its job
  (`P_FR`, `GLASS_F`, `FRL_W` …) and it gets the vanilla setup (shader,
  flags, parameters, texture slots). Templates ship with the add-on
  (`traffic_templates.json`). Names the game won't recognise get a warning
  (`P_RF`: *did you mean P_FR?*).

Exported banks are **not tested in-game yet**.

## Documentation

- [docs/formats.md](docs/formats.md): all file formats, byte by byte
  (`.bnk`, `.3DG`, `.3DD`, `.2DM`, `.2DB`), with what is confirmed and what
  is still a guess.
- [docs/game-behaviour.md](docs/game-behaviour.md): game rules (lights,
  paint/liveries, reflections, required dummies) and the legacy ZModeler
  filter conventions.
- [docs/traffic.md](docs/traffic.md): traffic cars: bank contents,
  hierarchy, materials, and the `.dhk` physics (hinges, locks, bodies, TDU
  header) decoded.
- [docs/traffic-materials.md](docs/traffic-materials.md): what every
  traffic material name does (the 29 damage zones the game looks up,
  paint, lights, breakable glass, light bar, flares), plus a checklist for
  a custom traffic car.

## Tests

Game files are not part of this repository.  Put `CLK_55.bnk` and
`Common_car.bnk` (and any other banks to smoke-test) in a folder, then:

```
TDU_TEST_DATA=/path/to/folder python tests/test_formats.py
TDU_TEST_DATA=/path/to/folder blender --background --factory-startup --python tests/test_blender.py
```

`tests/test_models.py` imports non-car banks (avatars, clothes, world …)
the same way.

## Roadmap

- Exporter: write `.3DG` / `.3DD` / `.2DM` / `.2DB` and rebuild the `.bnk`
  (material write-back already round-trips byte for byte).
- Shader type switching (needs record rebuilding, part of the exporter).
- Rims and tyres from rim banks / the common tyre library on the
  `D_RIM_*` / `D_TIRE_*` mounts.
- Traffic cars: test exported physics in-game; rebuild the Havok data to
  add new hinges / physics parts; find how the game registers a new traffic
  model.
- Decode the remaining unknown fields (some render-state bytes, shader
  flags, parameters 0x7B / 0x7C / 0x82–0x84).

## Credits

Formats reverse-engineered from the ZModeler 2.2.6 TDU filter and game
files by Maxim (TDUZoqqer) with Claude.  Game rules from years of TDU
modding experience.  Test Drive Unlimited is © Atari / Eden Games; no game
files are included.

## License

GPL-3.0-or-later (see [LICENSE](LICENSE)), as usual for Blender add-ons.
