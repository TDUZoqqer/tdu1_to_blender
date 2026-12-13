bl_info = {
    "name": "Test Drive Unlimited vehicle importer (.bnk / .3DG)",
    "author": "Maxim (TDUZoqqer) + Claude",
    "version": (0, 12, 1),
    "blender": (4, 0, 0),
    "location": "File > Import > Test Drive Unlimited (.bnk, .3dg)",
    "description": "Imports TDU1 car banks: geometry, hierarchy, materials and 2DB textures",
    "category": "Import-Export",
    "doc_url": "https://github.com/TDUZoqqer/tdu1_to_blender",
    "tracker_url": "https://github.com/TDUZoqqer/tdu1_to_blender/issues",
}

import json
import os
import re
import tempfile

import bpy
from bpy.props import StringProperty, BoolProperty, FloatProperty
from bpy_extras.io_utils import ImportHelper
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
    nuv = max((len(p.uvs) for p in prims), default=0)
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
            uvs[k].extend(p.uvs[k] if k < len(p.uvs) else [(0.0, 0.0)] * n)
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
        ob['tdu_group'] = object_group(e['name'], set(stored))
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
            self.report({'WARNING'}, 'No imported TDU car in this file')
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


class VIEW3D_PT_tdu_car(bpy.types.Panel):
    bl_label = 'TDU Car'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'TDU'

    def draw(self, context):
        lay = self.layout
        cols = car_collections()
        if not cols:
            lay.label(text='No imported TDU car')
            return
        counts = {}
        for col in cols:
            for o in col.all_objects:
                g = o.get('tdu_group')
                if g:
                    counts[g] = counts.get(g, 0) + 1
        box = lay.box()
        box.label(text='Groups', icon='OUTLINER_OB_GROUP_INSTANCE')
        c = box.column(align=True)
        sc = context.scene
        for gid, label, _ in GROUPS:
            show = getattr(sc, 'tdu_show_' + gid)
            r = c.row(align=True)
            r.prop(sc, 'tdu_show_' + gid, text='', icon='HIDE_OFF' if show else 'HIDE_ON', emboss=False)
            r.label(text=label)
            r.label(text=str(counts.get(gid, 0)))
        r = lay.row(align=True)
        r.operator(TDU_OT_check_hierarchy.bl_idname, icon='CHECKMARK')
        r.operator(TDU_OT_restore_missing.bl_idname, icon='EMPTY_AXIS')
        for col in cols:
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


def is_mount(name):
    # empties that mark a real position (rim / tyre mounts, exhaust effects)
    return name.startswith(('D_RIM_', 'D_TIRE_', 'EXH_FX'))


_INTERIOR = ('COCK', 'STEER', 'SEAT', 'BACK', 'HAND', 'FOOT', 'PSG', 'DVR', 'GEAR', 'RADIO',
             'INT_', 'D_INT_', 'HBK')
_WHEEL = ('FORK', 'STIRRUP', 'STIR', 'DISC', 'BRAKE', 'SPRG', 'D_RIM', 'D_TIRE')

# group id, label, shown by default
GROUPS = (('exterior', 'Exterior (HQ)', True), ('interior', 'Interior', True), ('wheels', 'Wheels', True),
          ('lod_ext', 'LOD exterior', False), ('lod_wheels', 'LOD wheels', False),
          ('shadow', 'Shadow', False), ('flares', 'Flares & effects', False))


def object_group(name, names):
    """Display group of an instance (name based, TDU naming conventions)."""
    if name.startswith(('D_SHADOW', 'DS-CA', 'D_SPLANE')):
        return 'shadow'
    if name.startswith(('FA_', 'EXH_FX')):
        return 'flares'
    if name.startswith('WLR_'):
        return 'lod_wheels'
    if name.endswith('_LR') and name[:-3] + '_HR' in names:
        return 'lod_ext'
    if name.startswith(_INTERIOR):
        return 'interior'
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


def import_car(context, path, opts, report):
    extra = [opts['texture_dir']] if opts['texture_dir'] else None
    car = tdu_formats.load_car(path, strings_file=opts['strings_file'] or None,
                               load_textures=opts['textures'], extra_texture_dirs=extra,
                               common_banks=[opts['common_bank']] if opts['common_bank'] else None)
    if opts['common_bank'] and not os.path.isfile(opts['common_bank']):
        report({'WARNING'}, 'Common bank not found: ' + opts['common_bank'])
    stem = os.path.splitext(os.path.basename(path))[0]

    root_col = bpy.data.collections.new(stem)
    context.scene.collection.children.link(root_col)

    folder = os.path.join(os.path.dirname(path), stem + '_textures')
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        folder = os.path.join(tempfile.gettempdir(), stem + '_textures')
    textures = TextureCache(car, folder, opts['pack'])

    _matmod.ensure_light_props(context.scene)
    for cube in car.cubemaps:          # all reflection sources available in the panel
        textures.get(cube)
    base_meshes = {g: build_mesh(g, prims, opts['normals']) for g, prims in car.geoms.items()}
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

    # complete original hierarchy (names, parents, local matrices, geometry,
    # material banks) for the checker / restore and the exporter
    root_col['tdu_hierarchy'] = json.dumps([
        {'name': i.name, 'parent': i.parent.name if i.parent else '',
         'matrix': list(i.matrix), 'geometry': i.object or '', 'materials': list(i.materials)}
        for i in car.instances])
    root_col['tdu_source'] = os.path.basename(path)

    objects = {}
    for idx, inst in enumerate(car.instances):
        data = mesh_for(inst) if inst.object else None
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
        ob.matrix_basis = game_matrix(inst.matrix)
        ob['tdu_group'] = object_group(inst.name, names)

    if opts['scale'] != 1.0:
        for inst in car.instances:
            if inst.parent is None:
                objects[inst.offset].scale *= opts['scale']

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
    report({'INFO'}, 'TDU import: %d objects, %d meshes, %d materials, %d textures (%d from common bank)'
           % (len(objects), len(set(variants.values())), len(materials), len(car.textures), len(car.shared_textures)))
    if missing and opts['textures']:
        report({'WARNING'}, 'Textures not found (set the common bank in the add-on preferences, '
               'or an extra texture folder): ' + ', '.join(missing))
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
    """Import a Test Drive Unlimited car (.bnk bank or loose .3DG/.3DD/.2DM files)"""
    bl_idname = 'import_scene.tdu_car'
    bl_label = 'Import TDU car'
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
                    scale=self.scale, world_env=self.world_env)
        try:
            import_car(context, self.filepath, opts, self.report)
        except (ValueError, KeyError, OSError) as e:
            self.report({'ERROR'}, 'TDU import failed: %s' % e)
            return {'CANCELLED'}
        return {'FINISHED'}


def menu_func(self, context):
    self.layout.operator(IMPORT_OT_tdu.bl_idname, text='Test Drive Unlimited (.bnk, .3dg)')


def register():
    materials.register()
    for c in (TDU_OT_check_hierarchy, TDU_OT_restore_missing, VIEW3D_PT_tdu_car):
        bpy.utils.register_class(c)
    for gid, label, default in GROUPS:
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
    for gid, _, _ in GROUPS:
        delattr(bpy.types.Scene, 'tdu_show_' + gid)
    for c in (VIEW3D_PT_tdu_car, TDU_OT_restore_missing, TDU_OT_check_hierarchy):
        bpy.utils.unregister_class(c)
    materials.unregister()


if __name__ == '__main__':
    register()
