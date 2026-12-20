"""Blender tests for non-car banks (avatars, clothes, pedestrians,
interiors, rims, FX, world sectors).

    TDU_TEST_DATA=/path/to/files blender --background --factory-startup \\
        --python tests/test_models.py

Banks used (copied from the game's Euro/Bnk): COMMON_BODIES.BNK,
DEFAULT_TOPS.BNK, PEDESTRIANS.BNK, IAS_B.bnk, MercedesCLK_55_F_01.bnk,
dome.bnk, Sector-0-2-3-6.bnk.  Missing banks are skipped.
"""

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))

import bpy  # noqa: E402
import io_import_tdu as A  # noqa: E402

DATA = os.environ.get('TDU_TEST_DATA', '')
failures = []


def check(name, cond, info=''):
    print(('ok   ' if cond else 'FAIL ') + name + (('  ' + info) if info else ''))
    if not cond:
        failures.append(name)


def imp(name, **kw):
    path = os.path.join(DATA, name)
    if not os.path.isfile(path):
        print('skip %s (not in TDU_TEST_DATA)' % name)
        return None
    try:
        A.unregister()
    except Exception:
        pass
    bpy.ops.wm.read_factory_settings(use_empty=True)
    A.register()
    res = bpy.ops.import_scene.tdu_car(filepath=path, **kw)
    check('%s imports' % name, res == {'FINISHED'}, str(res))
    return path


def meshes():
    return [o for o in bpy.data.objects if o.type == 'MESH']


def polys():
    return sum(len(o.data.polygons) for o in meshes())


def run():
    if imp('COMMON_BODIES.BNK'):
        cols = {c.name for c in bpy.data.collections}
        check('bodies: one collection per model',
              {'MAN_BODY', 'MAN_LOD', 'WOMAN_BODY', 'WOMAN_LOD'} <= cols, str(sorted(cols)))
        check('bodies: kind model', all(c.get('tdu_kind') == 'model' for c in bpy.data.collections
                                        if 'tdu_model' in c))
        check('bodies: no car groups', not any('tdu_group' in o for o in bpy.data.objects))
        body = bpy.data.objects.get('MAN_BODY')
        check('MAN_BODY has faces', body is not None and len(body.data.polygons) > 1000,
              str(len(body.data.polygons)) if body else 'missing')
        if body:
            dims = body.dimensions
            check('MAN_BODY is human sized (1.5-2.1 m tall)', 1.5 < dims.z < 2.1, str(tuple(dims)))

    if imp('DEFAULT_TOPS.BNK'):
        tops = [o for o in meshes() if o.name.startswith('DEFAULT_TOPS')]
        check('clothes: 3 tops with geometry (sibling PRIM layout)',
              len(tops) == 3 and all(len(o.data.polygons) > 50 for o in tops),
              str([(o.name, len(o.data.polygons)) for o in tops]))

    if imp('PEDESTRIANS.BNK', models='P_M01'):
        models = [c.get('tdu_model') for c in bpy.data.collections if 'tdu_model' in c]
        check('model filter: only P_M01', models == ['P_M01'], str(models))

    if imp('IAS_B.bnk'):
        ms = meshes()
        check('interior: 24 geometries all present', len({o.data.name.split('.')[0] for o in ms}) >= 24,
              '%d meshes' % len(ms))
        check('interior: names unique', len({o.name for o in bpy.data.objects}) == len(bpy.data.objects))
        col = next(c for c in bpy.data.collections if 'tdu_hierarchy' in c)
        problems, warnings, _ = A.check_hierarchy(col)
        check('interior: hierarchy check clean', not problems, str(problems[:5]))

    if imp('MercedesCLK_55_F_01.bnk'):
        check('rim: one mesh', len(meshes()) == 1 and polys() > 100, str(polys()))

    if imp('dome.bnk'):
        check('dome: mesh', len(meshes()) == 1 and polys() > 10)

    if imp('Sector-0-2-3-6.bnk'):
        terr = [c for c in bpy.data.collections if c.get('tdu_kind') == 'terrain']
        check('sector: terrain collection', len(terr) == 1)
        if terr:
            ob = next(o for o in terr[0].objects if o.type == 'MESH')
            check('terrain: 257 x 257 grid', len(ob.data.vertices) == 257 * 257 and len(ob.data.polygons) == 256 * 256)
            d = ob.dimensions
            check('terrain: 384 m square', abs(d.x - 384) < 0.01 and abs(d.y - 384) < 0.01, str(tuple(d)))
            up = sum(p.normal.z > 0 for p in ob.data.polygons) / len(ob.data.polygons)
            check('terrain: faces point up', up > 0.99, '%.3f' % up)
            check('terrain: has material', len(ob.data.materials) >= 1 and ob.data.materials[0] is not None)
        objs = [c for c in bpy.data.collections if c.name.endswith('-O')]
        check('sector: object model', len(objs) == 1)


if __name__ == '__main__':
    if not DATA:
        print('TDU_TEST_DATA not set')
        os._exit(2)
    try:
        run()
    except Exception:
        traceback.print_exc()
        failures.append('exception')
    print('\n%d failure(s)' % len(failures))
    sys.stdout.flush()
    os._exit(1 if failures else 0)
