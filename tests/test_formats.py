"""Format tests without Blender.

    TDU_TEST_DATA=/path/to/files python tests/test_formats.py

TDU_TEST_DATA must contain CLK_55.bnk and Common_car.bnk (game files are
not part of this repository).  Other .bnk files in that folder are loaded
too, as a smoke test.
"""

import glob
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'io_import_tdu'))
import tdu_formats as T  # noqa: E402

DATA = os.environ.get('TDU_TEST_DATA', '')
failures = []


def check(name, cond, info=''):
    print(('ok   ' if cond else 'FAIL ') + name + (('  ' + info) if info else ''))
    if not cond:
        failures.append(name)


def bank(name):
    return os.path.join(DATA, name)


def test_names():
    N = T.NameResolver()
    check('fold D_TIRE_FL', T.fold_name('D_TIRE_FL') == b'\x90_TIRE_F')
    check('unfold D_TIRE_FL', N(b'\x90_TIRE_F') == 'D_TIRE_FL')
    check('unfold D_INT_HR_L', N(b'\xa3\xabINT_HR') == 'D_INT_HR_L')
    check('ZModeler leftover bytes', N(b'A\x00\x01\x02\x03\x04\x05\x06') == 'A')
    check('lower case kept', N(b'paint_1\x00') == 'paint_1')
    random.seed(1)
    errors = 0
    for _ in range(50000):
        raw = bytes(random.randint(0, 255) for _ in range(8))
        try:
            N(raw)
        except Exception:
            errors += 1
    check('name fuzz (50k)', errors == 0, '%d exceptions' % errors)


def test_clk():
    path = bank('CLK_55.bnk')
    if not os.path.isfile(path):
        print('skip CLK_55 (not in TDU_TEST_DATA)')
        return
    car = T.load_car(path, common_banks=[bank('Common_car.bnk')])
    check('CLK geometries', len(car.geoms) == 36, str(len(car.geoms)))
    check('CLK instances', len(car.instances) == 101, str(len(car.instances)))
    check('CLK materials', len(car.materials) == 37, str(len(car.materials)))
    check('every instance has its geometry',
          all(i.object in car.geoms for i in car.instances if i.object))
    missing = sorted({t for m in car.materials.values() for k, t in m.layers_compat
                      if t and t.upper() not in car.textures})
    check('all textures resolve with the common bank', not missing, ', '.join(missing))
    b = T.Bank(open(path, 'rb').read())
    orig = b.get(b.find('.2DM')[0])
    mats = T.read_2dm(orig, T.NameResolver())
    check('2DM round-trip byte identical', T.patch_2dm(orig, mats) == orig)
    mats['PAINT'].diffuse = (1.0, 0.0, 0.0, 1.0)
    out = T.patch_2dm(orig, mats)
    check('2DM edit changes only its bytes', sum(a != c for a, c in zip(out, orig)) <= 16)


def test_all_banks():
    for path in sorted(glob.glob(os.path.join(DATA, '*.bnk'))):
        try:
            b = T.Bank(open(path, 'rb').read())
            if not b.find('.3dg'):
                print('skip %s (no geometry)' % os.path.basename(path))
                continue
            car = T.load_car(path)
            check('load %s' % os.path.basename(path), len(car.instances) > 0,
                  '%d instances, %d materials' % (len(car.instances), len(car.materials)))
        except Exception as e:  # report and continue
            check('load %s' % os.path.basename(path), False, repr(e))


if __name__ == '__main__':
    test_names()
    if DATA:
        test_clk()
        test_all_banks()
    else:
        print('TDU_TEST_DATA not set: only name tests ran')
    print('\n%d failure(s)' % len(failures))
    sys.exit(1 if failures else 0)
