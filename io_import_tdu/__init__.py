bl_info = {
    "name": "Test Drive Unlimited importer (.bnk / .3DG)",
    "author": "Maxim (TDUZoqqer) + Claude",
    "version": (0, 22, 0),
    "blender": (4, 0, 0),
    "location": "File > Import > Test Drive Unlimited (.bnk, .3dg)",
    "description": "Imports TDU1 banks (cars, rims, avatars, clothes, pedestrians, interiors, world): geometry, hierarchy, materials and 2DB textures",
    "category": "Import-Export",
    "doc_url": "https://github.com/TDUZoqqer/tdu1_to_blender",
    "tracker_url": "https://github.com/TDUZoqqer/tdu1_to_blender/issues",
}

import json
import math
import os
import re
import tempfile

import bpy
from bpy.props import StringProperty, BoolProperty, FloatProperty
from bpy_extras.io_utils import ImportHelper, ExportHelper
from mathutils import Matrix

if "tdu_formats" in locals():
    import importlib
    importlib.reload(tdu_formats)  # noqa: F821
    importlib.reload(materials)  # noqa: F821
else:
    from . import tdu_formats, materials
_matmod = materials


# game space: right-handed, Y up, +Z = car front, +X = car left
# blender:    Z up, -Y = car front, +X = car left
CONV = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))
CONV_INV = CONV.transposed()


def game_matrix(m16):
    """Row-major, row-vector game matrix -> Blender matrix (Z up)."""
    m = Matrix((m16[0:4], m16[4:8], m16[8:12], m16[12:16])).transposed()
    return CONV @ m @ CONV_INV


# ---------------------------------------------------------------------------
# materials
# ---------------------------------------------------------------------------

class TextureCache:
    def __init__(self, car, folder, pack):
        self.car, self.folder, self.pack = car, folder, pack
        self.images = {}

    def get(self, name):
        if not name:
            return None
        key = name.upper()
        if key in self.images:
            return self.images[key]
        dds = self.car.textures.get(key)
        img = None
        if dds:
            os.makedirs(self.folder, exist_ok=True)
            path = os.path.join(self.folder, name.lower() + '.dds')
            with open(path, 'wb') as f:
                f.write(dds)
            if key in self.car.cubemaps:      # cube DDS kept on disk; Blender gets an equirect
                img = cubemap_image(name, self.car.cubemaps[key], self.folder)
                self.images[key] = img
                return img
            img = bpy.data.images.load(path, check_existing=True)
            img.name = name.lower()
            if self.pack:
                img.pack()
        self.images[key] = img
        return img


def cubemap_image(name, faces, folder, width=None):
    """Convert six D3D cube faces into an equirectangular image for
    Blender's Environment Texture.  Faces are decoded by Blender's own DDS
    loader; the result is saved as PNG next to the other textures."""
    import numpy as np
    pix = []
    for i, dds in enumerate(faces):
        fp = os.path.join(folder, '%s_face%d.dds' % (name.lower(), i))
        with open(fp, 'wb') as f:
            f.write(dds)
        im = bpy.data.images.load(fp)
        w, h = im.size
        a = np.empty(w * h * 4, np.float32)
        im.pixels.foreach_get(a)
        pix.append(a.reshape(h, w, 4)[::-1])      # row 0 = top, like D3D
        bpy.data.images.remove(im)
        os.remove(fp)
    fw = pix[0].shape[1]
    W = width or fw * 4
    H = W // 2
    u = (np.arange(W) + 0.5) / W
    v = (np.arange(H) + 0.5) / H
    uu, vv = np.meshgrid(u, v)
    lon = (0.5 - uu) * 2 * np.pi                # Blender equirect convention
    lat = (vv - 0.5) * np.pi                    # v = 0 at the bottom row
    bx, by, bz = np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)
    x, y, z = bx, bz, -by                       # Blender (Z up) -> game (Y up)
    ax, ay, az = np.abs(x), np.abs(y), np.abs(z)
    face = np.where((ax >= ay) & (ax >= az), np.where(x > 0, 0, 1),
                    np.where(ay >= az, np.where(y > 0, 2, 3), np.where(z > 0, 4, 5)))
    ma = np.maximum(np.maximum(ax, ay), az)
    # D3D cube face addressing (sc, tc) per major axis
    sc = np.select([face == 0, face == 1, face == 2, face == 3, face == 4], [-z, z, x, x, x], -x)
    tc = np.select([face == 2, face == 3], [z, -z], -y)
    s = (sc / ma + 1) * 0.5
    t = (tc / ma + 1) * 0.5
    fh = pix[0].shape[0]
    px = np.clip((s * fw).astype(int), 0, fw - 1)
    py = np.clip((t * fh).astype(int), 0, fh - 1)
    out = np.zeros((H, W, 4), np.float32)
    for f in range(6):
        m = face == f
        out[m] = pix[f][py[m], px[m]]
    out[..., 3] = 1.0
    img = bpy.data.images.new(name.lower() + '_equirect', W, H, alpha=False)
    img.pixels.foreach_set(out.ravel())
    img.filepath_raw = os.path.join(folder, name.lower() + '_equirect.png')
    img.file_format = 'PNG'
    try:
        img.save()
    except RuntimeError:
        img.pack()
    img['tdu_texture'] = name
    img['tdu_cubemap'] = True
    return img


def set_world(context, img, name):
    w = bpy.data.worlds.new('TDU ' + name)
    w.use_nodes = True
    nt = w.node_tree
    bg = nt.nodes.get('Background')
    env = nt.nodes.new('ShaderNodeTexEnvironment')
    env.image = img
    env.location = (-300, 300)
    nt.links.new(env.outputs['Color'], bg.inputs['Color'])
    context.scene.world = w


def build_material(name, tmat, textures):
    mat = bpy.data.materials.new(name)
    if tmat is None:
        return mat
    for L in tmat.layers:                 # load every referenced texture first
        img = textures.get(L.texture)
        if img is not None:
            img['tdu_texture'] = L.texture
    materials.fill(mat, tmat, None)
    materials.build_preview(mat)
    return mat


# ---------------------------------------------------------------------------
# meshes
# ---------------------------------------------------------------------------

def smooth_normals(positions, triangles):
    """Area-weighted vertex normals, for prims that store none (parts
    shaded by an object-space normal map in the game).  Vertices at the
    same position are averaged together so seams stay smooth."""
    acc = {}
    for a, b, c in triangles:
        ax, ay, az = positions[a]
        ux, uy, uz = (positions[b][0] - ax, positions[b][1] - ay, positions[b][2] - az)
        vx, vy, vz = (positions[c][0] - ax, positions[c][1] - ay, positions[c][2] - az)
        n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
        for i in (a, b, c):
            key = tuple(round(v, 5) for v in positions[i])
            s = acc.setdefault(key, [0.0, 0.0, 0.0])
            s[0] += n[0]; s[1] += n[1]; s[2] += n[2]
    out = []
    for p in positions:
        x, y, z = acc.get(tuple(round(v, 5) for v in p), (0.0, 0.0, 1.0))
        ln = (x * x + y * y + z * z) ** 0.5 or 1.0
        out.append((x / ln, y / ln, z / ln))
    return out


def build_mesh(name, prims, use_normals):
    verts, faces, mat_idx, normals, colors = [], [], [], [], []
    # always two UV layers: TDU shaders read the tiling material texture from
    # UV 1 and atlas maps (shadow/AO, normal, gloss, detail2) from UV 2; a
    # part with a single UV set uses it for both, so it is copied
    nuv = max(2, max((len(p.uvs) for p in prims), default=0))
    uvs = [[] for _ in range(nuv)]
    has_col = any(p.colors for p in prims)
    for p in prims:
        base = len(verts)
        verts.extend((x, -z, y) for x, y, z in p.positions)
        n = len(p.positions)
        src = p.normals if p.has_valid_normals() else smooth_normals(p.positions, p.triangles)
        normals.extend((x, -z, y) for x, y, z in src)
        colors.extend(p.colors or [(255, 255, 255, 255)] * n)
        for k in range(nuv):
            if k < len(p.uvs):
                uvs[k].extend(p.uvs[k])
            elif p.uvs:
                uvs[k].extend(p.uvs[-1])
            else:
                uvs[k].extend([(0.0, 0.0)] * n)
        for a, b, c in p.triangles:
            faces.append((base + a, base + b, base + c))
            mat_idx.append(p.material)

    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.polygons.foreach_set('material_index', mat_idx)

    loop_v = [0] * len(me.loops)
    me.loops.foreach_get('vertex_index', loop_v)
    for k in range(nuv):
        layer = me.uv_layers.new(name='UVMap' if k == 0 else 'UVMap.%03d' % k)
        flat = []
        for vi in loop_v:
            u, v = uvs[k][vi]
            flat.extend((u, 1.0 - v))      # DirectX v-down -> Blender v-up
        layer.data.foreach_set('uv', flat)
    if has_col:
        attr = me.color_attributes.new('Col', 'BYTE_COLOR', 'CORNER')
        flat = []
        for vi in loop_v:
            r, g, b, a = colors[vi]
            flat.extend((r / 255.0, g / 255.0, b / 255.0, a / 255.0))
        attr.data.foreach_set('color', flat)

    me.validate(clean_customdata=False)
    # faces must be smooth BEFORE custom normals are set: custom normals are
    # stored relative to each corner's smoothing space, so changing smooth /
    # flat afterwards reinterprets them (lumpy, blotchy shading)
    me.polygons.foreach_set('use_smooth', [True] * len(me.polygons))
    if hasattr(me, 'use_auto_smooth'):          # Blender < 4.1
        me.use_auto_smooth = True
    me.update()
    if use_normals and normals:
        try:
            me.normals_split_custom_set_from_vertices(normals)
        except (RuntimeError, ValueError):
            pass
    me.update()
    return me


# ---------------------------------------------------------------------------
# operator
# ---------------------------------------------------------------------------

def is_helper(name):
    # shadow planes, flare sprites (FA_), exhaust-effect dummies
    return name.startswith(('D_SHADOW', 'DS-CA', 'D_SPLANE', 'EXH_FX', 'FA_'))


# ---------------------------------------------------------------------------
# hierarchy check / restore (the game crashes on missing or mismatched dummies)
# ---------------------------------------------------------------------------

def car_collections():
    return [c for c in bpy.data.collections if 'tdu_hierarchy' in c]


def _inst_name(o):
    return o.get('tdu_instance', o.name.split('.')[0] if o.name[-4:-3] == '.' else o.name)


def check_hierarchy(col):
    """Returns (problems, warnings, by_name).  problems block an export.
    The game parent of every object is its Blender parent."""
    entries = json.loads(col['tdu_hierarchy'])
    by_name = {}
    for o in list(col.all_objects):
        by_name.setdefault(_inst_name(o), o)
    stored = {e['name']: e for e in entries}
    problems, warnings = [], []
    for e in entries:
        o = by_name.get(e['name'])
        if o is None:
            problems.append('missing: %s%s' % (e['name'], ' (dummy)' if not e['geometry'] else ''))
            continue
        if e['geometry'] and o.type != 'MESH':
            problems.append('%s should be a mesh object' % e['name'])
        if not e['geometry'] and o.type != 'EMPTY':
            warnings.append('%s was a dummy in the game file, now has geometry' % e['name'])
    roots = [n for n, e in stored.items() if not e['parent']]
    for name, o in by_name.items():
        if o.parent is None:
            if name not in roots:
                problems.append('%s has no parent (game root is %s)' % (name, ', '.join(roots)))
        elif _inst_name(o.parent) not in by_name:
            problems.append('%s: parent %s is not part of the car' % (name, o.parent.name))
        elif name in stored and stored[name]['parent'] and _inst_name(o.parent) != stored[name]['parent']:
            warnings.append('%s moved from %s to %s' % (name, stored[name]['parent'], _inst_name(o.parent)))
    return problems, warnings, by_name


def restore_missing(col):
    """Recreate missing instances as dummies at their game position and
    re-attach orphans whose game parent they are."""
    entries = json.loads(col['tdu_hierarchy'])
    stored = {e['name']: e for e in entries}
    _, _, by_name = check_hierarchy(col)
    made = []
    for e in entries:                       # parents come before children
        if e['name'] in by_name:
            continue
        ob = bpy.data.objects.new(e['name'], None)
        ob['tdu_instance'] = e['name']
        g = group_for(col.get('tdu_kind', 'car'), e['name'], set(stored), bool(col.get('tdu_interior')))
        if g:
            ob['tdu_group'] = g
        ob.empty_display_type = 'SPHERE' if is_mount(e['name']) else 'PLAIN_AXES'
        ob.empty_display_size = 0.12
        col.objects.link(ob)
        par = by_name.get(e['parent'])
        if par is not None:
            ob.parent = par
            ob.matrix_parent_inverse = Matrix.Identity(4)
        ob.matrix_basis = game_matrix(e['matrix'])
        by_name[e['name']] = ob
        made.append(e['name'])
    # orphans (Blender unparents children when their parent is deleted)
    for name, o in by_name.items():
        e = stored.get(name)
        if o.parent is None and e and e['parent'] and e['parent'] in by_name:
            mw = o.matrix_world.copy()
            o.parent = by_name[e['parent']]
            o.matrix_parent_inverse = Matrix.Identity(4)
            o.matrix_world = mw
    return made


class TDU_OT_check_hierarchy(bpy.types.Operator):
    """Check that every object and dummy the game needs is present and parented"""
    bl_idname = 'tdu.check_hierarchy'
    bl_label = 'Check hierarchy'

    def execute(self, context):
        cols = car_collections()
        if not cols:
            self.report({'WARNING'}, 'No imported TDU model in this file')
            return {'CANCELLED'}
        total = 0
        for col in cols:
            problems, warnings, _ = check_hierarchy(col)
            total += len(problems)
            col['tdu_check'] = json.dumps({'problems': problems, 'warnings': warnings})
            for w in warnings:
                self.report({'WARNING'}, '%s: %s' % (col.name, w))
            for p in problems:
                self.report({'ERROR'}, '%s: %s' % (col.name, p))
        if not total:
            self.report({'INFO'}, 'Hierarchy complete')
        return {'FINISHED'}


class TDU_OT_restore_missing(bpy.types.Operator):
    """Recreate missing dummies from the stored game hierarchy and re-attach their children"""
    bl_idname = 'tdu.restore_missing'
    bl_label = 'Restore missing'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        made = []
        for col in car_collections():
            made += restore_missing(col)
            problems, warnings, _ = check_hierarchy(col)
            col['tdu_check'] = json.dumps({'problems': problems, 'warnings': warnings})
        self.report({'INFO'}, 'Restored %d: %s' % (len(made), ', '.join(made)) if made else 'Nothing missing')
        return {'FINISHED'}


def tdu_root(ob):
    """The TDU model collection an object belongs to."""
    if ob is None:
        return None
    for col in bpy.data.collections:
        if 'tdu_kind' in col and ob.name in col.all_objects:
            return col
    return None


def active_kind(context):
    """Kind of the active object's model; without one, the kinds present."""
    col = tdu_root(context.object)
    if col is not None:
        return {col['tdu_kind']}
    return {c['tdu_kind'] for c in bpy.data.collections if 'tdu_kind' in c}


def draw_groups(lay, context, groups, title):
    counts = {}
    for col in car_collections():
        for o in col.all_objects:
            g = o.get('tdu_group')
            if g:
                counts[g] = counts.get(g, 0) + 1
    ids = {g for g, _, _ in groups}
    if not any(g in ids for g in counts):
        return
    box = lay.box()
    box.label(text=title, icon='OUTLINER_OB_GROUP_INSTANCE')
    c = box.column(align=True)
    sc = context.scene
    for gid, label, _ in groups:
        if gid not in counts:
            continue
        show = getattr(sc, 'tdu_show_' + gid)
        r = c.row(align=True)
        r.prop(sc, 'tdu_show_' + gid, text='', icon='HIDE_OFF' if show else 'HIDE_ON', emboss=False)
        r.label(text=label)
        r.label(text=str(counts.get(gid, 0)))


def draw_check(lay, kinds):
    r = lay.row(align=True)
    r.operator(TDU_OT_check_hierarchy.bl_idname, icon='CHECKMARK')
    r.operator(TDU_OT_restore_missing.bl_idname, icon='EMPTY_AXIS')
    for col in car_collections():
        if col.get('tdu_kind') not in kinds:
            continue
        info = json.loads(col.get('tdu_check', 'null') or 'null')
        if info is None:
            continue
        box = lay.box()
        box.label(text=col.name, icon='OUTLINER_COLLECTION')
        if not info['problems'] and not info['warnings']:
            box.label(text='complete, ready for export', icon='CHECKMARK')
        for p in info['problems'][:12]:
            box.label(text=p, icon='ERROR')
        if len(info['problems']) > 12:
            box.label(text='... %d more' % (len(info['problems']) - 12))
        for w in info['warnings'][:6]:
            box.label(text=w, icon='INFO')


class _TDUPanel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'TDU'


class VIEW3D_PT_tdu_car(_TDUPanel, bpy.types.Panel):
    bl_label = 'TDU Car'

    @classmethod
    def poll(cls, context):
        return 'car' in active_kind(context)

    def draw(self, context):
        lay = self.layout
        _matmod.draw_lights(lay, context.scene)
        draw_groups(lay, context, GROUPS, 'Car groups')
        draw_check(lay, {'car'})


def physics_parts(context):
    """Objects with physics from the .dhk: hinged parts first, then SP
    parts, other locked parts, the chassis (whole car) last."""
    parts = [o for o in context.scene.objects
             if o.get('tdu_body_index') is not None or o.get('tdu_lock_indices') or part_hinges(o)]

    def key(o):
        if o.get('tdu_chassis'):
            return (3, o.name)
        if part_hinges(o):
            return (0, o.name)
        return (1 if re.match(r'SP_?\d', o.name) else 2, o.name)
    return sorted(parts, key=key)


def part_hinges(o):
    return [c for c in o.children if c.get('tdu_hinge')]


def physics_summary(o):
    """One line: what the part does in a crash."""
    if o.get('tdu_chassis'):
        return 'whole car'
    hs = part_hinges(o)
    lock = o.get('tdu_lock_indices')
    swings = [h for h in hs if h.tdu_hinge_swings]
    parts = []
    if lock:
        if not o.tdu_lock_can_break:
            return 'fixed (lock never breaks)'
        if swings:
            parts.append('latch %g' % o.tdu_lock_breaks)
        elif not hs:
            return 'falls off at %g' % o.tdu_lock_breaks
    if swings:
        lo = min(math.degrees(h.tdu_hinge_min) for h in swings)
        hi = max(math.degrees(h.tdu_hinge_max) for h in swings)
        parts.append('swings %d..%d deg' % (round(lo), round(hi)))
    brk = [h for h in hs if h.get('tdu_breakable') and h.tdu_hinge_can_break]
    if brk:
        parts.append('breaks off at %g' % min(h.tdu_breaks_at for h in brk))
    elif hs and not swings:
        parts.append('hinge locked')
    return ', '.join(parts) or 'fixed'


def draw_physics(lay, context):
    parts = physics_parts(context)
    if not parts:
        return
    box = lay.box()
    r = box.row()
    r.label(text='Physics (from the .dhk)', icon='PHYSICS')
    r.operator(TDU_OT_close_hinges.bl_idname, text='', icon='LOOP_BACK')
    act = context.object
    if act is not None and act.get('tdu_hinge'):
        act = act.parent
    c = box.column(align=True)
    for o in parts:
        r = c.row(align=True)
        op = r.operator(TDU_OT_select_part.bl_idname, text=o.name, depress=o == act,
                        icon='RADIOBUT_ON' if o == act else 'RADIOBUT_OFF')
        op.name = o.name
        r.label(text=physics_summary(o))
    if act in parts:
        draw_part_physics(box.box(), act)
    else:
        box.label(text='Select a part above to edit it', icon='INFO')
    box.operator(TDU_OT_export_hinges.bl_idname, icon='EXPORT')


def draw_part_physics(b, o):
    b.label(text=o.name, icon='OBJECT_DATA')
    if o.get('tdu_body_index') is not None:
        if o.get('tdu_driven'):
            b.label(text='Driven body (no mass): not editable', icon='INFO')
        else:
            r = b.row(align=True)
            r.prop(o, 'tdu_mass')
            r = b.row(align=True)
            r.prop(o, 'tdu_friction')
            r.prop(o, 'tdu_bounce')
    hs = part_hinges(o)
    if o.get('tdu_lock_indices'):
        sub = b.box()
        sub.label(text='Lock (latch: holds it shut)' if hs else 'Lock (holds the part on)', icon='LOCKED')
        r = sub.row(align=True)
        r.prop(o, 'tdu_lock_can_break', text='Can break', toggle=True)
        rr = r.row(align=True)
        rr.enabled = o.tdu_lock_can_break
        rr.prop(o, 'tdu_lock_breaks', text='Strength')
    for h in hs:
        sub = b.box()
        sub.label(text=h.name + '  (move / rotate the empty to move the hinge)', icon='EMPTY_SINGLE_ARROW')
        r = sub.row(align=True)
        r.prop(h, 'tdu_hinge_swings', text='Swings', toggle=True)
        rr = r.row(align=True)
        rr.enabled = h.tdu_hinge_swings
        rr.prop(h, 'tdu_hinge_min', text='Min')
        rr.prop(h, 'tdu_hinge_max', text='Max')
        r = sub.row(align=True)
        r.enabled = h.tdu_hinge_swings
        r.prop(h, 'tdu_hinge_angle', text='Open (preview)', slider=True)
        if h.get('tdu_breakable'):
            r = sub.row(align=True)
            r.prop(h, 'tdu_hinge_can_break', text='Can break off', toggle=True)
            rr = r.row(align=True)
            rr.enabled = h.tdu_hinge_can_break
            rr.prop(h, 'tdu_breaks_at', text='Strength')
        else:
            sub.label(text="Hinge can't break: the file has no breakable link for it", icon='INFO')
    if not hs and not o.get('tdu_chassis'):
        b.label(text="Can't swing: the file has no hinge for this part", icon='INFO')


class TDU_OT_select_part(bpy.types.Operator):
    """Select this part to edit its physics"""
    bl_idname = 'tdu.select_part'
    bl_label = 'Select part'
    bl_options = {'INTERNAL'}
    name: StringProperty()

    def execute(self, context):
        o = bpy.data.objects.get(self.name)
        if o is None:
            return {'CANCELLED'}
        for x in context.selected_objects:
            x.select_set(False)
        if o.visible_get():
            o.select_set(True)
        context.view_layer.objects.active = o
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# traffic checklist: what a custom traffic car needs (docs/traffic-materials.md)
# ---------------------------------------------------------------------------
# (kind, names, level, note).  kind 'obj' = object names, 'mat' = material
# names; every name of an item must exist (a tuple inside = alternatives).
# level: 'req' on every vanilla car / looked up by the game, 'rec' on most,
# 'opt' only some cars.
SIX_WHEEL = {'FL': 'RIM_L1', 'FR': 'RIM_R1', 'RL': 'RIM_L2', 'RR': 'RIM_R2'}


def _wheel(c):
    return ('obj', ('FORK_' + c, 'STIRRUP_' + c, ('RIM_' + c, SIX_WHEEL[c])), 'req',
            'FORK > STIRRUP > DISC > RIM (TruckR: RIM_L1/L2/R1/R2)')


TRAFFIC_CHECKLIST = (
    ('Hierarchy', (
        ('obj', ('D_CAR',), 'req', 'root dummy of the car'),
        ('obj', ('BODY',), 'req', 'whole shell, one material per paint zone'),
        ('obj', ('BODY_LR',), 'rec', 'low LOD (21 of 23 cars)'),
        ('obj', ('PERSO',), 'req', 'driver silhouette, child of BODY'),
        _wheel('FL'), _wheel('FR'), _wheel('RL'), _wheel('RR'),
        ('obj', ('DISC_FL', 'DISC_FR', 'DISC_RL', 'DISC_RR'), 'rec', 'brake disc meshes (wheel centre)'),
        ('obj', ('WLR_FL', 'WLR_FR', 'WLR_RL', 'WLR_RR'), 'rec', 'wheel LODs'),
        ('obj', ('D_SHADOW',), 'rec', 'blob shadow (Taxi1 has none)'),
        ('obj', ('D_SPLANE',), 'req', 'shadow plane'),
    )),
    ('Physics parts (need matching .dhk bodies)', (
        ('obj', ('HOOD',), 'rec', 'hinged, latch'),
        ('obj', ('BUMP_F',), 'rec', 'two breakable hinges'),
        ('obj', ('BUMP_R',), 'rec', 'two breakable hinges'),
        ('obj', ('DOOR_R',), 'opt', 'tailgate / boot lid'),
    )),
    ('Flares (objects)', (
        ('obj', ('FA_L_FL1', 'FA_L_FR1'), 'rec', 'headlight flares'),
        ('obj', ('FA_R_RL', 'FA_R_RR'), 'rec', 'tail light flares'),
        ('obj', ('FA_B_RL', 'FA_B_RR'), 'req', 'brake flares'),
        ('obj', ('FA_S_RL', 'FA_S_RR'), 'req', 'reverse flares (likely)'),
        ('obj', ('FA_W_FL', 'FA_W_FR', 'FA_W_RL', 'FA_W_RR'), 'req', 'indicator flares'),
    )),
    ('Lights (materials)', (
        ('mat', (('P_FL', 'FL'),), 'req', 'left headlight + front-left zone'),
        ('mat', (('P_FR', 'FR'),), 'req', 'right headlight + front-right zone'),
        ('mat', (('P_RL', 'RL'),), 'rec', 'tail lights left + zone (missing on 3 trucks)'),
        ('mat', (('P_RR', 'RR'),), 'rec', 'tail lights right + zone (missing on 3 trucks)'),
        ('mat', ('FRL_L', 'FRL_F', 'FRL_S', 'FRL_W'), 'req', 'flare materials'),
    )),
    ('Paint zones (materials)', (
        ('mat', (('P_F', 'F'),), 'rec', 'front'),
        ('mat', (('P_R', 'R'),), 'rec', 'rear'),
        ('mat', (('P_ML', 'ML'), ('P_MR', 'MR')), 'rec', 'sides'),
        ('mat', (('P_RO', 'RO'),), 'rec', 'roof'),
        ('mat', (('P_HO', 'HO'),), 'rec', 'hood (on HOOD)'),
        ('mat', (('P_BF', 'BF'),), 'rec', 'front bumper (on BUMP_F)'),
        ('mat', (('P_BR', 'BR'),), 'rec', 'rear bumper (on BUMP_R)'),
        ('mat', ('P_LR',), 'rec', 'low LOD body (painted)'),
    )),
    ('Other materials', (
        ('mat', ('GLASS_F',), 'rec', 'windscreen (shatters)'),
        ('mat', ('GLASS_ML', 'GLASS_MR'), 'rec', 'side windows (shatter)'),
        ('mat', ('GLASS_R',), 'rec', 'rear window (shatters)'),
        ('mat', ('PERSO',), 'req', 'driver'),
        ('mat', ('SHADOW',), 'req', 'on D_SPLANE'),
        ('mat', ('D_SHADOW',), 'rec', 'on D_SHADOW'),
    )),
)
CHECK_LEVELS = {'req': 'Required', 'rec': 'Recommended', 'opt': 'Optional'}


def _base_name(n):
    return n[:-4] if len(n) > 4 and n[-4] == '.' and n[-3:].isdigit() else n


def checklist_scope(context):
    """Objects to check: the active object's TDU model, else the scene."""
    col = tdu_root(context.object)
    return list(col.all_objects) if col is not None else list(context.scene.objects)


def checklist_state(objects):
    """[(section, [(item, missing names, found names)])]."""
    obj_names = {_inst_name(o) for o in objects}
    mat_names = {_base_name(sl.material.name) for o in objects if o.type == 'MESH'
                 for sl in o.material_slots if sl.material}
    out = []
    for title, items in TRAFFIC_CHECKLIST:
        rows = []
        for item in items:
            kind, names = item[0], item[1]
            have = obj_names if kind == 'obj' else mat_names
            missing, found = [], []
            for n in names:
                alts = n if isinstance(n, tuple) else (n,)
                hit = next((a for a in alts if a in have), None)
                (found.append(hit) if hit else missing.append(alts[0]))
            rows.append((item, missing, found))
        out.append((title, rows))
    return out


def draw_checklist(lay, context):
    state = checklist_state(checklist_scope(context))
    unset = sorted({_base_name(sl.material.name) for o in checklist_scope(context) if o.type == 'MESH'
                    for sl in o.material_slots if sl.material and not sl.material.tdu.is_tdu})
    r = lay.row(align=True)
    r.operator(_matmod.MATERIAL_OT_tdu_fix_traffic.bl_idname, icon='MATERIAL').scope = 'MODEL'
    r.label(text='%d without TDU settings' % len(unset) if unset else 'all materials set up')
    tot = {}
    for _, rows in state:
        for item, missing, _ in rows:
            t = tot.setdefault(item[2], [0, 0])
            t[1] += 1
            t[0] += not missing
    lay.label(text='  '.join('%s %d/%d' % (CHECK_LEVELS[k], *tot[k]) for k in ('req', 'rec', 'opt') if k in tot),
              icon='CHECKMARK' if tot.get('req', [0, 0])[0] == tot.get('req', [0, 0])[1] else 'ERROR')
    lay.label(text='Click a name to select it; names: docs/traffic-materials.md', icon='INFO')
    for title, rows in state:
        box = lay.box()
        box.label(text=title)
        c = box.column(align=True)
        for (kind, names, level, note), missing, found in rows:
            r = c.row(align=True)
            ok = not missing
            r.label(text='', icon='CHECKMARK' if ok else ('ERROR' if level == 'req' else
                                                          'QUESTION' if level == 'rec' else 'DOT'))
            label = ' '.join(n[0] if isinstance(n, tuple) else n for n in names)
            sub = r.row(align=True)
            sub.enabled = bool(found)
            op = sub.operator(TDU_OT_select_named.bl_idname, text=label)
            op.names, op.kind = ' '.join(found), kind
            r.label(text=('missing ' + ' '.join(missing) + ' - ' if missing and found else '') +
                    ('' if ok else CHECK_LEVELS[level].lower() + ': ') + note)


class TDU_OT_select_named(bpy.types.Operator):
    """Select these objects (or the objects that use these materials)"""
    bl_idname = 'tdu.select_named'
    bl_label = 'Select'
    bl_options = {'INTERNAL'}
    names: StringProperty()
    kind: StringProperty(default='obj')

    def execute(self, context):
        want = set(self.names.split())
        objs = checklist_scope(context)
        if self.kind == 'obj':
            hit = [o for o in objs if _inst_name(o) in want]
        else:
            hit = [o for o in objs if o.type == 'MESH' and
                   any(sl.material and _base_name(sl.material.name) in want for sl in o.material_slots)]
        for x in context.selected_objects:
            x.select_set(False)
        for o in hit:
            if o.visible_get():
                o.select_set(True)
        if hit:
            context.view_layer.objects.active = hit[0]
            if self.kind == 'mat':
                for k, sl in enumerate(hit[0].material_slots):
                    if sl.material and _base_name(sl.material.name) in want:
                        hit[0].active_material_index = k
                        break
        hidden = sum(1 for o in hit if not o.visible_get())
        self.report({'INFO'}, 'Selected %d object%s%s' % (len(hit) - hidden, '' if len(hit) == 1 else 's',
                                                         ' (%d hidden)' % hidden if hidden else ''))
        return {'FINISHED'}


class VIEW3D_PT_tdu_traffic_check(_TDUPanel, bpy.types.Panel):
    """What a custom traffic car needs: checks the active TDU model, or the
    whole scene for a model that wasn't imported"""
    bl_label = 'TDU Traffic checklist'
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        kinds = active_kind(context)
        return not kinds or 'traffic' in kinds

    def draw(self, context):
        draw_checklist(self.layout, context)


class VIEW3D_PT_tdu_traffic(_TDUPanel, bpy.types.Panel):
    bl_label = 'TDU Traffic'

    @classmethod
    def poll(cls, context):
        return 'traffic' in active_kind(context)

    def draw(self, context):
        lay = self.layout
        sc = context.scene
        lay.prop(sc, 'tdu_traffic_paint')
        _matmod.draw_lights(lay, sc, lightbar=any(m.name.upper().startswith('GYRO') for m in bpy.data.materials))
        draw_physics(lay, context)
        draw_groups(lay, context, TRAFFIC_GROUPS, 'Traffic groups')
        draw_check(lay, {'traffic'})


class VIEW3D_PT_tdu_model(_TDUPanel, bpy.types.Panel):
    bl_label = 'TDU Model'

    @classmethod
    def poll(cls, context):
        kinds = active_kind(context)
        return not kinds or kinds & {'model', 'terrain'}

    def draw(self, context):
        lay = self.layout
        cols = [c for c in bpy.data.collections if c.get('tdu_kind') in ('model', 'terrain')]
        if not cols:
            lay.label(text='No imported TDU model')
            return
        col = tdu_root(context.object)
        if col is not None:
            lay.label(text='%s (%s, from %s)' % (col.get('tdu_model', col.name), col['tdu_kind'],
                                                 col.get('tdu_source', '?')), icon='OUTLINER_COLLECTION')
        draw_check(lay, {'model', 'terrain'})


def is_mount(name):
    # empties that mark a real position (rim / tyre mounts, exhaust effects)
    return name.startswith(('D_RIM_', 'D_TIRE_', 'EXH_FX'))


_INTERIOR = ('COCK', 'STEER', 'SEAT', 'BACK', 'HAND', 'FOOT', 'PSG', 'DVR', 'GEAR', 'RADIO',
             'INT_', 'D_INT_', 'HBK')
_WHEEL = ('FORK', 'STIRRUP', 'STIR', 'DISC', 'BRAKE', 'SPRG', 'D_RIM', 'D_TIRE')

# group id, label, shown by default
GROUPS = (('exterior', 'Exterior (HQ)', True), ('interior_hq', 'Interior (HQ)', True), ('wheels', 'Wheels', True),
          ('lod_int', 'LOD interior', True), ('lod_ext', 'LOD exterior', False), ('lod_wheels', 'LOD wheels', False),
          ('shadow', 'Shadow', False), ('flares', 'Flares & effects', False))


TRAFFIC_GROUPS = (('t_body', 'Body', True), ('t_parts', 'Breakable parts', True), ('t_wheels', 'Wheels', True),
                  ('t_driver', 'Driver (PERSO)', True), ('t_hinges', 'Hinges', True), ('t_lod', 'LOD', False),
                  ('t_shadow', 'Shadow', False), ('t_flares', 'Flares', False))
ALL_GROUPS = GROUPS + TRAFFIC_GROUPS
TRAFFIC_PARTS = ('HOOD', 'BUMP_F', 'BUMP_R', 'DOOR_')


def traffic_group(name, hinged=()):
    if name.startswith(('D_SHADOW', 'DS-CA', 'D_SPLANE')):
        return 't_shadow'
    if name.startswith(('FA_', 'EXH_FX')):
        return 't_flares'
    if name.startswith('WLR_') or name.endswith('_LR'):
        return 't_lod'
    if name.startswith('PERSO'):
        return 't_driver'
    if name.startswith(('FORK', 'STIRRUP', 'DISC', 'RIM_')):
        return 't_wheels'
    if name in hinged or name.startswith(TRAFFIC_PARTS) or re.match(r'SP_?\d', name):
        return 't_parts'
    return 't_body'


def group_for(kind, name, names, interior_bank=False):
    if kind == 'traffic':
        return traffic_group(name)
    if kind == 'car':
        return object_group(name, names, interior_bank)
    return None


def object_group(name, names, interior_bank=False):
    """Display group of an instance (name based, TDU naming conventions).
    In an interior bank (<car>_I.bnk) everything is interior except the
    shadow caster D_CAST*."""
    if name.startswith('D_CAST'):
        return 'shadow'
    if interior_bank:
        return 'interior_hq'
    if name.startswith(('D_SHADOW', 'DS-CA', 'D_SPLANE')):
        return 'shadow'
    if name.startswith(('FA_', 'EXH_FX')):
        return 'flares'
    if name.startswith('WLR_'):
        return 'lod_wheels'
    if name.endswith('_LR') and name[:-3] + '_HR' in names:
        return 'lod_ext'
    if name.startswith(_INTERIOR):
        return 'lod_int'           # the car bank's own interior is the LOD one
    if name.startswith(_WHEEL):
        return 'wheels'
    return 'exterior'


def apply_group_visibility(scene):
    for col in car_collections():
        for o in list(col.all_objects):
            g = o.get('tdu_group')
            if g is None:
                continue
            show = getattr(scene, 'tdu_show_' + g, True)
            o.hide_set(not show)
            o.hide_render = not show


def _group_update(self, context):
    apply_group_visibility(self)


def is_low_lod(name, names):
    # *_LR when a *_HR twin exists, and WLR_* (flat wheel impostors)
    return name.startswith('WLR_') or (name.endswith('_LR') and name[:-3] + '_HR' in names)


def build_terrain(name, t):
    """Grid mesh of a heightmap sector: columns along +X, rows along -Y
    (game +Z), heights on Z, UV 0..1 over the whole sector."""
    import numpy as np
    n = t.side
    sx = t.size_x / (n - 1)
    sz = t.size_z / (n - 1)
    r, c = np.divmod(np.arange(n * n), n)
    h = np.asarray(t.heights, np.float32)
    co = np.empty((n * n, 3), np.float32)
    co[:, 0] = c * sx
    co[:, 1] = -r * sz
    co[:, 2] = h
    rr, cc = np.divmod(np.arange((n - 1) * (n - 1)), n - 1)
    v0 = rr * n + cc
    quads = np.stack([v0, v0 + n, v0 + n + 1, v0 + 1], axis=1)   # counter-clockwise from above
    me = bpy.data.meshes.new(name)
    me.from_pydata(co.tolist(), [], quads.tolist())
    uv = me.uv_layers.new(name='UVMap')
    lv = quads.ravel()
    lr, lc = np.divmod(lv, n)
    uvs = np.empty((len(lv), 2), np.float32)
    uvs[:, 0] = lc / (n - 1)
    uvs[:, 1] = 1.0 - lr / (n - 1)
    uv.data.foreach_set('uv', uvs.ravel())
    me.update(calc_edges=True)
    me.validate(clean_customdata=False)
    me.polygons.foreach_set('use_smooth', [True] * len(me.polygons))
    me.update()
    return me


AVATAR_SHARED = ('COMMON_MAPS.BNK', 'COMMON_CLOTHES.BNK', 'COMMON_BODIES.BNK')


def avatar_shared_banks(path):
    """Shared texture banks of the avatar folder (Euro/Bnk/Avatar), used
    automatically for banks inside it: clothes and bodies take masks and
    maps from COMMON_MAPS / COMMON_CLOTHES, like cars from Common_car."""
    parts = os.path.normpath(os.path.abspath(path)).split(os.sep)
    idx = [i for i, p in enumerate(parts) if p.upper() == 'AVATAR']
    if not idx:
        return []
    root = os.sep.join(parts[:idx[-1] + 1])
    me = os.path.normcase(os.path.abspath(path))
    out = []
    for dirpath, dirs, files in os.walk(root):
        for f in files:
            fp = os.path.join(dirpath, f)
            if f.upper() in AVATAR_SHARED and os.path.normcase(fp) != me:
                out.append(fp)
    out.sort(key=lambda fp: AVATAR_SHARED.index(os.path.basename(fp).upper()))
    return out


def import_car(context, path, opts, report):
    """Import every model of a bank (or the ones named in opts['models']).
    A bank with one model gets one collection named like the file; a bank
    with several models gets one collection per model inside it."""
    extra = [opts['texture_dir']] if opts['texture_dir'] else None
    only = [m.strip() for m in (opts.get('models') or '').split(',') if m.strip()] or None
    skipped = []
    common = [opts['common_bank']] if opts['common_bank'] else []
    if opts.get('avatar_shared', True):
        shared = avatar_shared_banks(path)
        if shared:
            report({'INFO'}, 'Shared avatar banks: ' + ', '.join(os.path.basename(x) for x in shared))
        common += shared
    cars = tdu_formats.load_models(path, strings_file=opts['strings_file'] or None,
                                   load_textures=opts['textures'], extra_texture_dirs=extra,
                                   common_banks=common or None,
                                   only=only, skipped=skipped)
    for name, why in skipped:
        report({'WARNING'}, 'Model %s skipped: %s' % (name, why))
    if opts['common_bank'] and not os.path.isfile(opts['common_bank']):
        report({'WARNING'}, 'Common bank not found: ' + opts['common_bank'])
    stem = os.path.splitext(os.path.basename(path))[0]

    folder = os.path.join(os.path.dirname(path), stem + '_textures')
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        folder = os.path.join(tempfile.gettempdir(), stem + '_textures')

    if len(cars) == 1:
        return import_model(context, cars[0], stem, context.scene.collection, folder, path, opts, report)
    bank_col = bpy.data.collections.new(stem)
    context.scene.collection.children.link(bank_col)
    for car in cars:
        import_model(context, car, car.name, bank_col, folder, path, opts, report)
    report({'INFO'}, 'TDU import: %d models from %s: %s'
           % (len(cars), os.path.basename(path), ', '.join(c.name for c in cars)))
    return bank_col


def _game_world(car):
    """Car-space (game axes, row-vector) matrix of every instance."""
    by_off = {i.offset: i for i in car.instances}
    memo = {}

    def world(i):
        if i.offset not in memo:
            m = car_rows(i.matrix)
            memo[i.offset] = m @ world(i.parent) if i.parent is not None else m
        return memo[i.offset]
    return world


def car_rows(m16):
    return Matrix((m16[0:4], m16[4:8], m16[8:12], m16[12:16]))


def match_hinges(car, items=None):
    """{instance index: [Hinge or Lock, ...]}: an item belongs to the mesh
    instance whose car-space position is its rigid body's position."""
    items = car.hinges if items is None else items
    if not items:
        return {}
    world = _game_world(car)
    out = {}
    for h in items:
        best, bd = None, 0.02
        for k, inst in enumerate(car.instances):
            if not inst.object:
                continue
            t = world(inst)[3]
            pos = h.pos if isinstance(h, tdu_formats.Body) else h.body
            d = max(abs(t[j] - pos[j]) for j in range(3))
            if d < bd:
                best, bd = k, d
        if best is not None:
            out.setdefault(best, []).append(h)
    return out


def build_hinges(part, inst, hinges, col, car):
    """One empty per hinge, child of the part, Z = hinge axle.  The part
    keeps its game origin (the 3DD position); its rest matrix is stored so
    the hinge angles can swing it."""
    pw = _game_world(car)(inst)
    part['tdu_rest'] = [v for row in part.matrix_basis for v in row]
    for n, h in enumerate(hinges):
        # game local Y becomes Blender local Z (game_matrix), so the axle
        # goes in the Y row: the empty's arrow and its swing follow the axle
        from mathutils import Vector
        x, y = Vector(h.perp1).normalized(), Vector(h.axle).normalized()
        z = x.cross(y)
        hc = Matrix(((*x, 0), (*y, 0), (*z, 0), (*h.pivot, 1)))
        local = hc @ pw.inverted()
        if len(hinges) == 1:
            suffix = ''
        else:
            suffix = '_L' if h.pivot[0] > h.body[0] else '_R'   # game +X = left (FL is +X)
        ob = bpy.data.objects.new('HINGE_%s%s' % (inst.name, suffix), None)
        ob.empty_display_type, ob.empty_display_size = 'SINGLE_ARROW', 0.35
        ob['tdu_hinge'] = True
        ob['tdu_group'] = 't_hinges'
        ob['tdu_hinge_min'], ob['tdu_hinge_max'] = h.min, h.max
        never = h.breaks_at is not None and h.breaks_at >= tdu_formats.NEVER_BREAKS / 10
        ob['tdu_breaks_at'] = (300.0 if never else h.breaks_at) if h.breaks_at is not None else 0.0
        ob['tdu_breakable'] = h.breaks_at is not None
        ob['tdu_hinge_can_break'] = h.breaks_at is not None and not never
        ob['tdu_hinge_swings'] = abs(h.max - h.min) > 1e-4
        if not ob['tdu_hinge_swings']:
            ob['tdu_hinge_min'], ob['tdu_hinge_max'] = 0.0, math.radians(45)   # used when swinging is turned on
        ob['tdu_dhk_index'] = car.hinges.index(h)
        col.objects.link(ob)
        ob.parent = part
        ob.matrix_parent_inverse = Matrix.Identity(4)
        ob.matrix_basis = game_matrix([v for row in local for v in row])
        ob.show_in_front = True


def _hinge_update(self, context):
    if not self.get('tdu_hinge') or self.parent is None:
        return
    lo, hi = (self.get('tdu_hinge_min', -3.2), self.get('tdu_hinge_max', 3.2)) if self.tdu_hinge_swings else (0.0, 0.0)
    if not lo - 1e-4 <= self.tdu_hinge_angle <= hi + 1e-4:
        self.tdu_hinge_angle = min(max(self.tdu_hinge_angle, lo), hi)   # re-enters with the clamped value
        return
    swing_part(self.parent)


def _swings_update(self, context):
    if not self.get('tdu_hinge'):
        return
    if not self.tdu_hinge_swings and abs(self.tdu_hinge_angle) > 1e-6:
        self.tdu_hinge_angle = 0.0
    elif self.tdu_hinge_swings and abs(self.tdu_hinge_max - self.tdu_hinge_min) < 1e-5:
        self.tdu_hinge_max = math.radians(45)


def swing_part(part):
    rest = part.get('tdu_rest')
    if rest is None:
        return
    m = Matrix((rest[0:4], rest[4:8], rest[8:12], rest[12:16]))
    for h in part.children:
        if h.get('tdu_hinge') and abs(h.tdu_hinge_angle) > 1e-6:
            hb = h.matrix_basis
            m = m @ hb @ Matrix.Rotation(h.tdu_hinge_angle, 4, 'Z') @ hb.inverted()
    part.matrix_basis = m


def blender_to_rows(mb):
    """Inverse of game_matrix: Blender matrix -> game row-vector Matrix."""
    return (CONV_INV @ mb @ CONV).transposed()


def stored_world(col):
    """Car-space (game) matrices of every instance from the stored 3DD
    hierarchy: the positions the game uses, whatever was moved in Blender."""
    entries = {e['name']: e for e in json.loads(col['tdu_hierarchy'])}
    memo = {}

    def world(name):
        if name not in memo:
            e = entries[name]
            m = car_rows(e['matrix'])
            memo[name] = m @ world(e['parent']) if e['parent'] else m
        return memo[name]
    return world


def export_hinges(col, filepath, report):
    """Write the .dhk (or a copy of the source bank) with the hinges as
    they are in Blender."""
    src = col.get('tdu_source_path', '')
    if not src or not os.path.isfile(src):
        raise ValueError('source bank not found (%s): re-import the traffic car' % (src or col.get('tdu_source')))
    bank_bytes, dhk_path, dhk = tdu_formats.bank_file(src, '.dhk')
    hinges, locks, bodies = tdu_formats.read_physics(dhk)
    never = tdu_formats.NEVER_BREAKS
    world = stored_world(col)
    changed, changed_locks, changed_bodies = [], [], []
    for ob in col.all_objects:
        if not ob.get('tdu_hinge') or ob.parent is None:
            continue
        k = ob.get('tdu_dhk_index')
        if k is None or k >= len(hinges):
            continue
        h = hinges[k]
        part = _inst_name(ob.parent)
        local = blender_to_rows(ob.matrix_basis)        # in the part's frame (unaffected by the swing)
        car = local @ world(part)
        new = (tuple(car[3][:3]), tuple(car[1][:3]), tuple(car[0][:3]))
        old = (h.pivot, h.axle, h.perp1)
        lo, hi = (ob.tdu_hinge_min, ob.tdu_hinge_max) if ob.tdu_hinge_swings else (0.0, 0.0)
        brk = (ob.tdu_breaks_at if ob.tdu_hinge_can_break else never) if h.breaks_at is not None else None
        moved = max(abs(a - b) for u, v in zip(new, old) for a, b in zip(u, v))
        if moved > 1e-4 or abs(lo - h.min) > 1e-5 or abs(hi - h.max) > 1e-5 or \
                (brk is not None and abs(brk - h.breaks_at) > 1e-3):
            h.pivot, h.axle, h.perp1 = new
            h.min, h.max, h.breaks_at = lo, hi, brk
            changed.append(h)
            report({'INFO'}, '%s: pivot (%.3f %.3f %.3f) axle (%.2f %.2f %.2f) %s%s' % (
                ob.name, *h.pivot, *h.axle,
                '%d..%d deg' % (round(math.degrees(lo)), round(math.degrees(hi))) if hi - lo > 1e-5 else 'no swing',
                '' if brk is None else (', never breaks' if brk >= never else ', breaks at %g' % brk)))
    for ob in col.all_objects:
        for k in ob.get('tdu_lock_indices') or ():
            v = ob.tdu_lock_breaks if ob.tdu_lock_can_break else never
            if k < len(locks) and abs(locks[k].breaks_at - v) > 1e-3:
                locks[k].breaks_at = v
                changed_locks.append(locks[k])
                report({'INFO'}, '%s: lock %s' % (_inst_name(ob), 'never breaks' if v >= never else 'breaks at %g' % v))
        k = ob.get('tdu_body_index')
        if k is not None and k < len(bodies) and not ob.get('tdu_driven'):
            b = bodies[k]
            new = (ob.tdu_mass, ob.tdu_friction, ob.tdu_bounce)
            if any(abs(x - y) > 1e-4 for x, y in zip(new, (b.mass, b.friction, b.bounce))):
                b.mass, b.friction, b.bounce = new
                changed_bodies.append(b)
                report({'INFO'}, '%s: mass %g kg, friction %g, bounce %g' % (_inst_name(ob), *new))
    new_dhk = tdu_formats.write_dhk(dhk, changed, changed_locks, changed_bodies)
    out = new_dhk if filepath.lower().endswith('.dhk') else tdu_formats.patch_bank(bank_bytes, dhk_path, new_dhk)
    if os.path.abspath(filepath).lower() == os.path.abspath(src).lower() or os.path.exists(filepath):
        bak = filepath + '.bak'
        if os.path.exists(filepath) and not os.path.exists(bak):
            import shutil
            shutil.copy2(filepath, bak)
            report({'INFO'}, 'Backup of the old file: ' + os.path.basename(bak))
    with open(filepath, 'wb') as f:
        f.write(out)
    return len(changed) + len(changed_locks) + len(changed_bodies)


class TDU_OT_export_hinges(bpy.types.Operator, ExportHelper):
    """Write the traffic car's hinges (position, axle, limits, breaking
    strength) and lock strengths into its .dhk: a copy of the source bank,
    or the .dhk alone"""
    bl_idname = 'tdu.export_hinges'
    bl_label = 'Export physics (.dhk)'
    filename_ext = '.bnk'
    filter_glob: StringProperty(default='*.bnk;*.dhk', options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        col = tdu_root(context.object)
        return col is not None and col.get('tdu_kind') == 'traffic' and 'tdu_hierarchy' in col

    def invoke(self, context, event):
        col = tdu_root(context.object)
        src = col.get('tdu_source_path', '')
        if src:
            stem, ext = os.path.splitext(src)
            self.filepath = stem + '_hinges' + ext
        return super().invoke(context, event)

    def execute(self, context):
        col = tdu_root(context.object)
        try:
            n = export_hinges(col, self.filepath, self.report)
        except (ValueError, OSError, KeyError) as e:
            self.report({'ERROR'}, 'Hinge export failed: %s' % e)
            return {'CANCELLED'}
        self.report({'INFO'}, 'Wrote %s (%d value%s changed)' % (os.path.basename(self.filepath), n, '' if n == 1 else 's'))
        return {'FINISHED'}


def hinge_objects(context):
    return [o for o in context.scene.objects if o.get('tdu_hinge')]


class TDU_OT_close_hinges(bpy.types.Operator):
    """Swing every hinged traffic part back to its game position"""
    bl_idname = 'tdu.close_hinges'
    bl_label = 'Close all'

    def execute(self, context):
        for h in hinge_objects(context):
            h.tdu_hinge_angle = 0.0
        return {'FINISHED'}


def import_model(context, car, col_name, parent_col, folder, path, opts, report):
    root_col = bpy.data.collections.new(col_name)
    parent_col.children.link(root_col)
    kind = car.kind
    root_col['tdu_kind'] = kind
    textures = TextureCache(car, folder, opts['pack'])

    _matmod.ensure_light_props(context.scene)
    if kind in ('car', 'traffic'):
        for cube in car.cubemaps:          # all reflection sources available in the panel
            textures.get(cube)
    base_meshes = {g: build_mesh(g, prims, opts['normals']) for g, prims in car.geoms.items()
                   if g not in car.terrains}
    for g, t in car.terrains.items():
        base_meshes[g] = build_terrain(g, t)
    materials = {}

    def material(mname):
        if mname not in materials:
            materials[mname] = build_material(mname, car.materials.get(mname), textures)
        return materials[mname]

    # materials live on the mesh (normal Blender behaviour).  Instances that
    # share geometry and material bank share the mesh; a different bank gets
    # its own copy of the mesh.
    variants = {}

    def mesh_for(inst):
        geom = inst.object
        nslots = max((p.material for p in car.geoms[geom]), default=0) + 1
        nslots = max(1, min(nslots, max(len(inst.materials), 1), 64))
        bank = tuple(inst.materials[:nslots]) if opts['materials'] else ()
        key = (geom, bank)
        if key not in variants:
            me = base_meshes[geom]
            if any(k[0] == geom for k in variants):
                me = me.copy()
                me.name = '%s.%s' % (geom, bank[0] if bank else 'var')
            # never materials.clear(): Blender resets every face's material
            # index to 0 when the list is cleared
            for k in range(nslots):
                mat = material(bank[k]) if k < len(bank) else None
                if k < len(me.materials):
                    me.materials[k] = mat
                else:
                    me.materials.append(mat)
            variants[key] = me
        return variants[key]

    names = {i.name for i in car.instances}
    has_children = {i.parent.offset for i in car.instances if i.parent is not None}
    roots = [i.name for i in car.instances if i.parent is None]
    interior_bank = kind == 'car' and (car.name.upper().endswith('_I')
                                       or any(r.upper().endswith('_I') for r in roots))
    root_col['tdu_interior'] = interior_bank

    # complete original hierarchy (names, parents, local matrices, geometry,
    # material banks) for the checker / restore and the exporter.  Models
    # imported without a .3DD have no game hierarchy to check.
    if not car.synthetic_instances:
        root_col['tdu_hierarchy'] = json.dumps([
            {'name': i.name, 'parent': i.parent.name if i.parent else '',
             'matrix': list(i.matrix), 'geometry': i.object or '', 'materials': list(i.materials)}
            for i in car.instances])
    root_col['tdu_source'] = os.path.basename(path)
    root_col['tdu_source_path'] = os.path.abspath(path)
    root_col['tdu_model'] = car.name

    hinge_parts = match_hinges(car) if kind == 'traffic' else {}
    lock_parts = match_hinges(car, car.locks) if kind == 'traffic' else {}
    body_parts = match_hinges(car, car.bodies) if kind == 'traffic' else {}
    hinged = {car.instances[k].name for k in list(hinge_parts) + list(lock_parts)}
    objects = {}
    for idx, inst in enumerate(car.instances):
        data = mesh_for(inst) if inst.object and inst.object in base_meshes else None
        ob = bpy.data.objects.new(inst.name, data)
        ob['tdu_instance'] = inst.name
        if data is None:
            # every dummy is required by the game.  mounts (rim / tyre / exhaust fx):
            # spheres; markers (driver hands, feet, seats ...): arrows; chain
            # dummies (D_CAR, FORK_*, STIRRUP_*, DISC_*): plain axes
            if is_mount(inst.name):
                ob.empty_display_type, ob.empty_display_size = 'SPHERE', 0.1
            elif inst.offset in has_children:
                ob.empty_display_type, ob.empty_display_size = 'PLAIN_AXES', 0.15
            else:
                ob.empty_display_type, ob.empty_display_size = 'ARROWS', 0.1
        root_col.objects.link(ob)
        objects[inst.offset] = ob

    for inst in car.instances:
        ob = objects[inst.offset]
        if inst.parent is not None:
            ob.parent = objects[inst.parent.offset]
            ob.matrix_parent_inverse = Matrix.Identity(4)
        if inst.object in car.terrains:
            ob.matrix_basis = Matrix.Identity(4)   # grid is built in Blender space already
        else:
            ob.matrix_basis = game_matrix(inst.matrix)
        # display groups follow the car / traffic naming rules
        if kind == 'traffic':
            ob['tdu_group'] = traffic_group(inst.name, hinged)
        elif kind == 'car':
            ob['tdu_group'] = object_group(inst.name, names, interior_bank)

    for k, hs in hinge_parts.items():
        build_hinges(objects[car.instances[k].offset], car.instances[k], hs, root_col, car)
    for k, lks in lock_parts.items():
        ob = objects[car.instances[k].offset]
        ob['tdu_lock_indices'] = [car.locks.index(lk) for lk in lks]
        never = lks[0].breaks_at >= tdu_formats.NEVER_BREAKS / 10
        ob['tdu_lock_breaks'] = 300.0 if never else lks[0].breaks_at
        ob['tdu_lock_can_break'] = not never
    for k, bs in body_parts.items():
        ob = objects[car.instances[k].offset]
        b = bs[0]
        ob['tdu_body_index'] = car.bodies.index(b)
        ob['tdu_mass'], ob['tdu_friction'], ob['tdu_bounce'] = b.mass, b.friction, b.bounce
        ob['tdu_driven'] = b.mass <= 0
        ob['tdu_chassis'] = b.mass == max(x.mass for x in car.bodies)

    if opts['scale'] != 1.0:
        for inst in car.instances:
            if inst.parent is None:
                objects[inst.offset].scale *= opts['scale']

    if interior_bank:
        # the HQ interior replaces the car bank's LOD interior
        context.scene.tdu_show_lod_int = False
    apply_group_visibility(context.scene)

    if opts.get('world_env', 'NONE') != 'NONE':
        faces = car.cubemaps.get(opts['world_env'])
        if faces:
            img = textures.images.get(opts['world_env']) or cubemap_image(opts['world_env'], faces, folder)
            set_world(context, img, opts['world_env'])
        else:
            report({'WARNING'}, '%s not available (set the common bank)' % opts['world_env'])

    missing = sorted({t for m in car.materials.values() for k, t in m.layers_compat
                      if t and t.upper() not in car.textures})
    if kind not in ('car', 'traffic'):
        # reflection selectors: replaced in-game by the captured scene
        missing = [t for t in missing if t.upper() not in ('CUBEMAP', 'CUBEMAPB', 'CUBEINT', 'CUBEINTB')]
    report({'INFO'}, 'TDU import %s (%s): %d objects, %d meshes, %d materials, %d textures (%d from common bank)'
           % (car.name, kind, len(objects), len(set(variants.values())), len(materials),
              len(car.textures), len(car.shared_textures)))
    if car.terrains:
        report({'INFO'}, '%s: terrain imported at its own origin (world placement of sectors '
               'is not decoded yet)' % car.name)
    for name, msg in car.texture_errors:
        report({'WARNING'}, 'Texture %s could not be read: %s' % (name, msg))
    if car.hinges:
        report({'INFO'}, '%s: %d hinges from the .dhk (open them in the TDU Traffic panel)'
               % (car.name, sum(len(v) for v in hinge_parts.values())))
    if missing and opts['textures']:
        if kind in ('car', 'traffic'):
            report({'WARNING'}, 'Textures not found (set the common bank in the add-on preferences, '
                   'or an extra texture folder): ' + ', '.join(missing))
        else:
            report({'WARNING'}, '%s: textures not in this bank or the shared banks: %s (some, like the '
                   'LOD body FRONT / BACK maps, are created by the game at runtime)' % (car.name, ', '.join(missing)))
    return root_col


class TDUImporterPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    common_bank: StringProperty(
        name='Common bank', subtype='FILE_PATH',
        description='Path to common_car.bnk (shared car textures: cubemaps, lights, plates, LOD ...). '
                    'Textures the imported car needs are loaded from it automatically')

    def draw(self, context):
        self.layout.prop(self, 'common_bank')


def _prefs(context):
    addon = context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


class IMPORT_OT_tdu(bpy.types.Operator, ImportHelper):
    """Import a Test Drive Unlimited bank (.bnk) or loose .3DG/.3DD/.2DM files: cars, rims, avatars, clothes, pedestrians, interiors, world sectors"""
    bl_idname = 'import_scene.tdu_car'
    bl_label = 'Import TDU bank'
    bl_options = {'REGISTER', 'UNDO', 'PRESET'}

    filename_ext = '.bnk'
    filter_glob: StringProperty(default='*.bnk;*.3dg;*.3dd;*.2dm', options={'HIDDEN'})

    import_materials: BoolProperty(name='Materials', default=True)
    import_textures: BoolProperty(name='Textures (2DB → DDS)', default=True)
    pack_textures: BoolProperty(name='Pack textures into .blend', default=False)
    use_normals: BoolProperty(name='Use stored normals', default=True,
                              description='Apply the game normals as custom split normals')
    texture_dir: StringProperty(name='Extra texture folder', subtype='DIR_PATH',
                                description='Folder with shared .2db/.dds/.bnk files (cubemaps, LOD, light textures...)')
    strings_file: StringProperty(name='Strings file', subtype='FILE_PATH',
                                 description='Optional text file with full object names (one per line) to resolve names longer than 8 characters')
    scale: FloatProperty(name='Scale', default=1.0, min=0.001, max=1000.0)
    avatar_shared: BoolProperty(name='Shared avatar banks', default=True,
                                description='For banks in the Avatar folder: also take textures from '
                                            'COMMON_MAPS, COMMON_CLOTHES and COMMON_BODIES in that folder')
    models: StringProperty(name='Models', default='',
                           description='Banks can hold several models (bodies, clothes, pedestrians, sector terrain + objects). '
                                       'Comma-separated model names to import; empty = all')
    common_bank: StringProperty(name='Common bank', subtype='FILE_PATH',
                                description='Override for this import; empty = path from the add-on preferences')
    world_env: bpy.props.EnumProperty(
        name='World', default='NONE',
        items=[('NONE', 'Keep current', 'Do not change the scene world'),
               ('CUBEMAP', 'Game outdoor (CUBEMAP)', 'Use the game\'s outdoor reflection cubemap as environment'),
               ('CUBEINT', 'Game interior (CUBEINT)', 'Use the game\'s interior reflection cubemap as environment')],
        description='Needs the common bank')

    def execute(self, context):
        prefs = _prefs(context)
        common = self.common_bank or (prefs.common_bank if prefs else '')
        opts = dict(common_bank=bpy.path.abspath(common) if common else '',
                    materials=self.import_materials, textures=self.import_textures,
                    pack=self.pack_textures, normals=self.use_normals,
                    texture_dir=bpy.path.abspath(self.texture_dir) if self.texture_dir else '',
                    strings_file=bpy.path.abspath(self.strings_file) if self.strings_file else '',
                    scale=self.scale, world_env=self.world_env, models=self.models,
                    avatar_shared=self.avatar_shared)
        try:
            import_car(context, self.filepath, opts, self.report)
        except (ValueError, KeyError, OSError) as e:
            self.report({'ERROR'}, 'TDU import failed: %s' % e)
            return {'CANCELLED'}
        return {'FINISHED'}


PANEL_CLASSES = (TDU_OT_check_hierarchy, TDU_OT_restore_missing, TDU_OT_close_hinges, TDU_OT_export_hinges,
                 TDU_OT_select_part, TDU_OT_select_named,
                 VIEW3D_PT_tdu_car, VIEW3D_PT_tdu_traffic, VIEW3D_PT_tdu_traffic_check, VIEW3D_PT_tdu_model)


def menu_func(self, context):
    self.layout.operator(IMPORT_OT_tdu.bl_idname, text='Test Drive Unlimited (.bnk, .3dg)')


def register():
    materials.register()
    for c in PANEL_CLASSES:
        bpy.utils.register_class(c)
    # same names as the custom properties set at import: they share storage
    bpy.types.Object.tdu_hinge_min = FloatProperty(name='Min angle', subtype='ANGLE', update=_hinge_update,
                                                   description='Lower hinge limit (written to the .dhk)')
    bpy.types.Object.tdu_hinge_max = FloatProperty(name='Max angle', subtype='ANGLE', update=_hinge_update,
                                                   description='Upper hinge limit (written to the .dhk)')
    bpy.types.Object.tdu_breaks_at = FloatProperty(name='Breaks at', min=1.0, soft_max=5000.0,
                                                   description='Havok breaking threshold (300 on most parts)')
    bpy.types.Object.tdu_lock_breaks = FloatProperty(
        name='Lock breaks at', min=0.1, soft_max=5000.0,
        description='Havok breaking threshold of the lock holding this part (lower = comes off sooner)')
    bpy.types.Object.tdu_hinge_swings = BoolProperty(
        name='Swings', default=True, update=_swings_update,
        description='Off: the hinge is locked (limits 0 / 0 in the file), the part stays put until it breaks off')
    bpy.types.Object.tdu_hinge_can_break = BoolProperty(
        name='Can break off', default=True,
        description='Off: the hinge never breaks (written as a threshold no crash reaches)')
    bpy.types.Object.tdu_lock_can_break = BoolProperty(
        name='Can break', default=True,
        description='Off: the lock never breaks (written as a threshold no crash reaches)')
    bpy.types.Object.tdu_mass = FloatProperty(name='Mass', min=0.1, soft_max=5000.0, unit='MASS',
                                              description='Rigid body mass (inertia is scaled with it)')
    bpy.types.Object.tdu_friction = FloatProperty(name='Friction', min=0.0, soft_max=2.0,
                                                  description='Havok surface friction')
    bpy.types.Object.tdu_bounce = FloatProperty(name='Bounce', min=0.0, soft_max=1.0,
                                                description='Havok restitution (0 = dead, 1 = fully elastic)')
    bpy.types.Object.tdu_hinge_angle = FloatProperty(
        name='Open', subtype='ANGLE', default=0.0, soft_min=-1.75, soft_max=1.75, update=_hinge_update,
        description='Swing the part around this hinge (limits from the .dhk)')
    for gid, label, default in ALL_GROUPS:
        setattr(bpy.types.Scene, 'tdu_show_' + gid,
                BoolProperty(name=label, default=default, update=_group_update,
                             description='Show or hide this group of TDU car parts'))
    bpy.utils.register_class(TDUImporterPreferences)
    bpy.utils.register_class(IMPORT_OT_tdu)
    bpy.types.TOPBAR_MT_file_import.append(menu_func)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_func)
    bpy.utils.unregister_class(IMPORT_OT_tdu)
    bpy.utils.unregister_class(TDUImporterPreferences)
    for gid, _, _ in ALL_GROUPS:
        delattr(bpy.types.Scene, 'tdu_show_' + gid)
    del bpy.types.Object.tdu_hinge_angle
    del bpy.types.Object.tdu_lock_breaks
    for k in ('tdu_hinge_swings', 'tdu_hinge_can_break', 'tdu_lock_can_break', 'tdu_mass', 'tdu_friction', 'tdu_bounce'):
        delattr(bpy.types.Object, k)
    del bpy.types.Object.tdu_hinge_min, bpy.types.Object.tdu_hinge_max, bpy.types.Object.tdu_breaks_at
    for c in reversed(PANEL_CLASSES):
        bpy.utils.unregister_class(c)
    materials.unregister()


if __name__ == '__main__':
    register()
