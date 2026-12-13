"""Blender tests (import, normals, hierarchy, materials, round-trip).

    TDU_TEST_DATA=/path/to/files blender --background --factory-startup \\
        --python tests/test_blender.py

or with the bpy module from PyPI:

    TDU_TEST_DATA=... python tests/test_blender.py

Needs CLK_55.bnk and Common_car.bnk in TDU_TEST_DATA.
"""

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))

import bpy  # noqa: E402
import io_import_tdu as A  # noqa: E402
from io_import_tdu import tdu_formats as T, materials as M  # noqa: E402

DATA = os.environ.get('TDU_TEST_DATA', '')
failures = []


def check(name, cond, info=''):
    print(('ok   ' if cond else 'FAIL ') + name + (('  ' + info) if info else ''))
    if not cond:
        failures.append(name)


def run():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    A.register()
    clk = os.path.join(DATA, 'CLK_55.bnk')
    common = os.path.join(DATA, 'Common_car.bnk')
    bpy.ops.import_scene.tdu_car(filepath=clk, common_bank=common)

    check('101 objects', len(bpy.data.objects) == 101, str(len(bpy.data.objects)))
    check('one collection', [c.name for c in bpy.data.collections] == ['CLK_55'])
    check('root SCENE01 > D_CAR', bpy.data.objects['D_CAR'].parent.name == 'SCENE01')
    check('door children', {c.name for c in bpy.data.objects['DOOR_L'].children}
          == {'WND_L1', 'WND_L2', 'RV_L', 'INT_LR_L', 'D_INT_HR_L'})
    check('wheel chain', bpy.data.objects['DISC_FL'].parent.name == 'STIRRUP_FL'
          and bpy.data.objects['STIRRUP_FL'].parent.name == 'FORK_FL')
    body = bpy.data.objects['BODY_HR']
    check('materials on the mesh', {s.link for s in body.material_slots} == {'DATA'})

    # custom normals must match the file exactly
    car = T.load_car(clk)
    worst = 1.0
    for g in ('BODY_HR', 'KIT_1', 'LGT_RL'):
        me = bpy.data.meshes[g]
        want = []
        for p in car.geoms[g]:
            src = p.normals if p.has_valid_normals() else A.smooth_normals(p.positions, p.triangles)
            want += [(x, -z, y) for x, y, z in src]
        lv = [0] * len(me.loops)
        me.loops.foreach_get('vertex_index', lv)
        cn = [0.0] * (len(me.loops) * 3)
        me.corner_normals.foreach_get('vector', cn)
        for i, v in enumerate(lv):
            worst = min(worst, sum(a * b for a, b in zip(want[v], cn[i * 3:i * 3 + 3])))
    check('custom normals match the file', worst > 0.99, 'worst dot %.4f' % worst)

    col = A.car_collections()[0]
    problems, warnings, _ = A.check_hierarchy(col)
    check('hierarchy check clean', not problems and not warnings, str(problems + warnings))
    before = bpy.data.objects['BRAKE_RR'].matrix_world.copy()
    bpy.data.objects.remove(bpy.data.objects['DISC_RR'])
    bpy.ops.tdu.restore_missing()
    problems, _, _ = A.check_hierarchy(col)
    moved = max(abs(a - b) for ra, rb in zip(before, bpy.data.objects['BRAKE_RR'].matrix_world)
                for a, b in zip(ra, rb))
    check('restore missing dummy', not problems and moved < 1e-5)

    groups = {}
    for o in bpy.data.objects:
        groups[o['tdu_group']] = groups.get(o['tdu_group'], 0) + 1
    check('display groups', groups == {'exterior': 23, 'interior': 21, 'wheels': 32, 'lod_ext': 1,
                                       'lod_wheels': 4, 'shadow': 6, 'flares': 14}, str(groups))

    b = T.Bank(open(clk, 'rb').read())
    orig = b.get(b.find('.2DM')[0])
    fmt = {x.name: M.to_format(x) for x in bpy.data.materials if x.tdu.is_tdu}
    check('Blender -> 2DM byte identical', T.patch_2dm(orig, fmt) == orig)

    roles = {n: M.light_role(n) for n in ('LGT_FL', 'LGT_FR1', 'LGT_RL', 'LGT_F1')}
    check('light roles', roles == {'LGT_FL': 'FRONT', 'LGT_FR1': 'FRONT', 'LGT_RL': 'REAR', 'LGT_F1': None})
    modes = {n: bpy.data.materials[n].tdu.blend_mode for n in ('PAINT', 'MIRROR', 'GLASS', 'FRL_F', 'SHADOW')}
    check('transparency modes', modes == {'PAINT': 'OPAQUE', 'MIRROR': 'CUTOUT', 'GLASS': 'BLEND',
                                          'FRL_F': 'ADD', 'SHADOW': 'MULTIPLY'}, str(modes))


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
    os._exit(1 if failures else 0)   # bpy module can hang on normal exit
