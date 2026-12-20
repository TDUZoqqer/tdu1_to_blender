"""TDU material data on Blender materials.

The authoritative values live in `material.tdu` (a PropertyGroup) and are a
1:1 copy of the game's MAT. / PAR. / LAY. records:

  * colours exactly as stored (D3DMATERIAL9 layout: diffuse, ambient,
    specular, emissive, float4 each, not colour-managed)
  * render states (blend src/dst, alpha-test reference + the raw state bytes)
  * shader id, shader feature flags, every PAR parameter (id, type, float4)
  * every texture slot: slot type, texture name, raw 16-byte slot settings
  * the raw 8-byte names and the complete raw records, so an exporter can
    rebuild the bytes even for fields that are not decoded yet

The node tree is only a preview generated from those values (forward
specular model mapped onto a Principled BSDF) and can be rebuilt at any time.
"""

import math
import re

import bpy
from bpy.props import (BoolProperty, CollectionProperty, FloatVectorProperty,
                       IntProperty, StringProperty, PointerProperty)

D3DBLEND_ITEMS = [
    ('1', 'Zero', 'D3DBLEND_ZERO'), ('2', 'One', 'D3DBLEND_ONE'),
    ('3', 'Src Color', ''), ('4', 'Inv Src Color', ''),
    ('5', 'Src Alpha', ''), ('6', 'Inv Src Alpha', ''),
    ('7', 'Dest Alpha', ''), ('8', 'Inv Dest Alpha', ''),
    ('9', 'Dest Color', ''), ('10', 'Inv Dest Color', ''),
    ('11', 'Src Alpha Sat', ''),
]
PARAM_POWER = 0x1B
PARAM_REFLECTION = 0x3E    # x = intensity, y = fresnel power, z = fresnel minimum
REFLECTION_INFO = {
    'CUBEMAP': 'scene reflection, sharp (replaced in-game by the captured scene)',
    'CUBEMAPB': 'scene reflection, blurred (replaced in-game by the captured scene)',
    'CUBEINT': 'static interior cubemap', 'CUBEINTB': 'static interior cubemap, blurred'}


def _on_change(self, context):
    mat = self.id_data
    if isinstance(mat, bpy.types.Material) and mat.tdu.auto_preview:
        build_preview(mat)


def _on_image(self, context):
    img = self.image
    if img is not None:
        name = img.get('tdu_texture') or img.name.rsplit('.', 1)[0]
        name = name.upper()
        if name.endswith('_EQUIRECT'):
            name = name[:-9]
        if self.texture != name:
            self.texture = name           # triggers the preview rebuild
            return
    _on_change(self, context)


# texture address modes: raw D3D9 values in slot settings bytes 8 (U) and 9 (V)
WRAP_ITEMS = [('WRAP', 'Repeat', 'D3DTADDRESS_WRAP (1)'), ('MIRROR', 'Mirror', 'D3DTADDRESS_MIRROR (2)'),
              ('CLAMP', 'Clamp', 'D3DTADDRESS_CLAMP (3)'), ('BORDER', 'Border', 'D3DTADDRESS_BORDER (4)')]
WRAP_EXTENSION = {1: 'REPEAT', 2: 'MIRROR', 3: 'EXTEND', 4: 'CLIP'}


def _wrap_get(byte):
    def get(self):
        try:
            v = bytes.fromhex(self.settings)[byte]
        except (ValueError, IndexError):
            return 0
        return min(max(v, 1), 4) - 1
    return get


def _wrap_set(byte):
    def set_(self, value):
        b = bytearray.fromhex(self.settings) if self.settings else bytearray(16)
        b[byte] = value + 1
        self.settings = b.hex()
        _on_change(self, bpy.context)
    return set_


class TDULayer(bpy.types.PropertyGroup):
    index: IntProperty(name='Slot index', min=0, max=7, description='Position in the LAY. record (0-7); fixed by the shader template')
    kind: StringProperty(name='Slot', update=_on_change)
    kind_raw: StringProperty(name='Slot (raw hex)')
    kind_orig: StringProperty(options={'HIDDEN'})
    texture_orig: StringProperty(options={'HIDDEN'})
    texture: StringProperty(name='Texture', update=_on_change)
    texture_raw: StringProperty(name='Texture (raw hex)')
    image: PointerProperty(type=bpy.types.Image, name='Image', update=_on_image,
                           description='Texture for this slot (its name is what the game file stores)')
    wrap_u: bpy.props.EnumProperty(name='Wrap U', items=WRAP_ITEMS, get=_wrap_get(8), set=_wrap_set(8))
    wrap_v: bpy.props.EnumProperty(name='Wrap V', items=WRAP_ITEMS, get=_wrap_get(9), set=_wrap_set(9))
    settings: StringProperty(name='Settings (hex)', description='16 raw bytes of slot settings. Bytes 8-10 look like D3D filters (1 point, 2 linear, 3 anisotropic): 02 02 01 on used slots, 01 01 01 on unused ones')


class TDUParam(bpy.types.PropertyGroup):
    pid: IntProperty(name='Id')
    ptype: IntProperty(name='Type')
    size: IntProperty(name='Size')
    label: StringProperty(name='Meaning')
    value: FloatVectorProperty(name='Value', size=4, update=_on_change)


class TDUMaterial(bpy.types.PropertyGroup):
    is_tdu: BoolProperty(default=False)
    auto_preview: BoolProperty(name='Live preview', default=True,
                               description='Rebuild the preview node tree whenever a TDU value changes')
    name_raw: StringProperty(name='Name (raw hex)')

    diffuse: FloatVectorProperty(name='Diffuse', size=4, subtype='COLOR_GAMMA', soft_min=0, soft_max=1, update=_on_change)
    ambient: FloatVectorProperty(name='Ambient', size=4, subtype='COLOR_GAMMA', soft_min=0, soft_max=1, update=_on_change)
    specular: FloatVectorProperty(name='Specular', size=4, subtype='COLOR_GAMMA', soft_min=0, soft_max=1, update=_on_change)
    emissive: FloatVectorProperty(name='Emissive', size=4, subtype='COLOR_GAMMA', soft_min=0, soft_max=1, update=_on_change)

    src_blend: bpy.props.EnumProperty(name='Src blend', items=D3DBLEND_ITEMS, update=_on_change)
    dst_blend: bpy.props.EnumProperty(name='Dst blend', items=D3DBLEND_ITEMS, update=_on_change)
    alpha_ref: IntProperty(name='Alpha ref', min=0, max=255, update=_on_change)
    states_raw: StringProperty(name='Render states (hex)', description='16 bytes at MAT+0x20; byte 7 = alpha ref, 8/9 = blend src/dst')

    shader_id: StringProperty(name='Shader id', description='8-byte effect identifier from PAR.')
    par_header: StringProperty(name='PAR header (hex)')
    par_flags: StringProperty(name='Shader flags (hex)', description='48 bytes of per-shader feature flags')
    lay_header: StringProperty(name='LAY header (hex)')
    params: CollectionProperty(type=TDUParam)
    layers: CollectionProperty(type=TDULayer)

    def _get_paint(self):
        try:
            return bytes.fromhex(self.par_flags)[0x28] != 0
        except (ValueError, IndexError):
            return False

    def _set_paint(self, value):
        b = bytearray.fromhex(self.par_flags)
        if len(b) > 0x28:
            b[0x28] = 1 if value else 0
            self.par_flags = b.hex()

    uses_paint: BoolProperty(name='Uses car paint colour', get=_get_paint, set=_set_paint,
                             description='Part takes the car\'s paint colour (shader flag; ZModeler called this PNT)')
    preview_group: PointerProperty(type=bpy.types.NodeTree)
    show_advanced: BoolProperty(name='Advanced', default=False)

    def _get_mode(self):
        src, dst = int(self.src_blend), int(self.dst_blend)
        if (src, dst) == (5, 6):
            return 2
        if (src, dst) in ((5, 2), (2, 2)):
            return 3
        if (src, dst) == (9, 1):
            return 4
        if (src, dst) == (2, 1):
            return 1 if self.alpha_ref >= 0x20 else 0
        return 5

    def _set_mode(self, v):
        if v == 5:
            return
        self['_mode_busy'] = 1
        auto = self.auto_preview
        self.auto_preview = False
        if v in (0, 1):
            self.src_blend, self.dst_blend = '2', '1'
            if v == 1 and self.alpha_ref < 0x20:
                self.alpha_ref = 127
            if v == 0 and self.alpha_ref >= 0x20:
                self.alpha_ref = 0
        elif v == 2:
            self.src_blend, self.dst_blend = '5', '6'
        elif v == 3:
            self.src_blend, self.dst_blend = '5', '2'
        elif v == 4:
            self.src_blend, self.dst_blend = '9', '1'
        self.auto_preview = auto
        if auto:
            build_preview(self.id_data)

    blend_mode: bpy.props.EnumProperty(
        name='Transparency', get=_get_mode, set=_set_mode,
        items=[('OPAQUE', 'Opaque', 'src One / dst Zero'),
               ('CUTOUT', 'Cutout', 'Opaque with alpha test (threshold below)'),
               ('BLEND', 'Alpha blend', 'src SrcAlpha / dst InvSrcAlpha (glass, decals)'),
               ('ADD', 'Additive', 'src SrcAlpha / dst One (flares, glows)'),
               ('MULTIPLY', 'Multiply', 'src DestColor / dst Zero (shadows)'),
               ('CUSTOM', 'Custom', 'Other blend combination, see Advanced')])

    raw_mat: StringProperty(name='MAT. record (hex)')
    raw_par: StringProperty(name='PAR. record (hex)')
    raw_lay: StringProperty(name='LAY. record (hex)')

    def param(self, pid):
        for p in self.params:
            if p.pid == pid:
                return p
        return None


# ---------------------------------------------------------------------------
# fill from parsed file data
# ---------------------------------------------------------------------------

def fill(mat, tmat, names):
    """Copy a tdu_formats.Material into mat.tdu (1:1)."""
    from .tdu_formats import PARAM_NAMES
    t = mat.tdu
    t.auto_preview = False
    t.is_tdu = True
    t.name_raw = tmat.name_raw.hex()
    t.diffuse, t.ambient = tmat.diffuse, tmat.ambient
    t.specular, t.emissive = tmat.specular, tmat.emissive
    t.states_raw = tmat.states.hex()
    for prop, val in (('src_blend', tmat.src_blend), ('dst_blend', tmat.dst_blend)):
        try:
            setattr(t, prop, str(val))
        except TypeError:
            pass
    t.alpha_ref = tmat.alpha_ref
    t.shader_id = tmat.shader_id.hex()
    t.par_header = tmat.par_header.hex()
    t.par_flags = tmat.par_flags.hex()
    t.lay_header = tmat.lay_header.hex()
    t.params.clear()
    for p in tmat.params:
        q = t.params.add()
        q.pid, q.ptype, q.size, q.value = p.pid, p.ptype, p.size, p.value
        q.label = PARAM_NAMES.get(p.pid, 'unknown')
        q.name = '0x%02X' % p.pid
    t.layers.clear()
    for L in tmat.layers:
        q = t.layers.add()
        q.index = L.index
        q.kind, q.kind_raw = L.kind, L.kind_raw.hex()
        q.texture, q.texture_raw = L.texture, L.texture_raw.hex()
        q.kind_orig, q.texture_orig = L.kind, L.texture
        q.settings = L.settings.hex()
        q.name = '%d %s' % (L.index, L.kind)
        if L.texture:
            q.image = _find_image(L.texture)
    t.raw_mat, t.raw_par, t.raw_lay = tmat.raw_mat.hex(), tmat.raw_par.hex(), tmat.raw_lay.hex()
    t.auto_preview = True


# ---------------------------------------------------------------------------
# preview node tree (derived from mat.tdu only)
# ---------------------------------------------------------------------------

def _lin(c):
    """Game colours are gamma-space; node sockets are linear."""
    def f(x):
        x = max(0.0, x)
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
    return (f(c[0]), f(c[1]), f(c[2]), 1.0)


_FRONT = re.compile(r'LGT_F[LR]1?$')
_REAR = re.compile(r'LGT_R[LR]1?$')


def light_role(mat_name):
    """TDU decides the light function by material name: only LGT_FL/FR(1)
    react to the headlight (blue) channel; LGT_RL/RR(1) use red = brake,
    green = reverse (blue = turn signal, unused in the game); any other
    name gets no light function."""
    base = re.sub(r'\.\d{3}$', '', mat_name).upper()
    if _FRONT.match(base):
        return 'FRONT'
    if _REAR.match(base):
        return 'REAR'
    return None


def power_to_roughness(power):
    """Blinn-Phong exponent -> GGX roughness (standard approximation)."""
    return max(0.02, min(1.0, math.sqrt(2.0 / (max(power, 0.0) + 2.0))))


_PICKED = {}


def _find_image(name):
    if not name:
        return None
    img = _PICKED.get(name.upper())
    if img is not None:
        try:
            img.name                            # removed when the file was reloaded
            return img
        except ReferenceError:
            del _PICKED[name.upper()]
    key = name.lower()
    for img in bpy.data.images:
        if img.name.lower() == key or img.get('tdu_texture', '').lower() == key:
            return img
    return None


def _set_method(mat, method, show_backface=True):
    if hasattr(mat, 'surface_render_method'):
        mat.surface_render_method = method
    elif hasattr(mat, 'blend_method'):
        mat.blend_method = 'BLEND' if method == 'BLENDED' else 'HASHED'
    if hasattr(mat, 'use_backface_culling'):
        mat.use_backface_culling = False


TRAFFIC_PAINT = '6664d63183343866'


def traffic_layout(t):
    """Traffic-car paint (Vehicules/Traffic*): the colour is set by the game
    at runtime.  Returns (shading slot, decal slot) or None.
      traffic paint shader: SHADOW = BODY_MAP (UV 1), DETAIL = LTG_OF (UV 2),
                            NORMAL = TS_RAY / TS_DIRT (UV 3, tiling)
      low LOD body (P_LR):  DETAIL = BODY_MAP (UV 1), DETAIL2 = LTG_OF (UV 2)"""
    slots = {l.kind.upper(): l.texture.upper() for l in t.layers if l.texture}
    if t.shader_id == TRAFFIC_PAINT:
        return 'SHADOW', 'DETAIL'
    if slots.get('DETAIL') == 'BODY_MAP' and 'DETAIL2' in slots:
        return 'DETAIL', 'DETAIL2'
    return None


def build_preview(mat):
    t = mat.tdu
    if not t.is_tdu:
        return
    if hasattr(mat, 'use_nodes') and not mat.use_nodes:
        mat.use_nodes = True
    # everything lives in one node group, so the material's own tree is just
    # [TDU preview] -> [Material Output]
    gname = 'TDU preview: ' + mat.name
    grp = t.preview_group
    if grp is None or grp.bl_idname != 'ShaderNodeTree':
        grp = bpy.data.node_groups.new(gname, 'ShaderNodeTree')
        t.preview_group = grp
    grp.name = gname
    grp.nodes.clear()
    if not any(i.in_out == 'OUTPUT' for i in grp.interface.items_tree):
        grp.interface.new_socket('Shader', in_out='OUTPUT', socket_type='NodeSocketShader')
    mt = mat.node_tree
    mt.nodes.clear()
    gnode = mt.nodes.new('ShaderNodeGroup'); gnode.node_tree = grp
    gnode.label = 'TDU preview (edit values in the TDU panel)'; gnode.width = 260
    mout = mt.nodes.new('ShaderNodeOutputMaterial'); mout.location = (350, 0)
    mt.links.new(gnode.outputs[0], mout.inputs['Surface'])
    N, L = grp.nodes, grp.links
    out = N.new('NodeGroupOutput')
    out.location = (900, 0)
    bsdf = N.new('ShaderNodeBsdfPrincipled')
    bsdf.location = (250, 0)

    layers = {l.kind.upper(): l.texture for l in t.layers if l.texture}
    _PICKED.clear()
    for l in t.layers:
        if l.texture and l.image:
            _PICKED[l.texture.upper()] = l.image
    dif = _lin(t.diffuse)
    spec = _lin(t.specular)
    emi = _lin(t.emissive)
    p = t.param(PARAM_POWER)
    power = p.value[0] if p else 10.0
    src, dst = int(t.src_blend), int(t.dst_blend)

    # diffuse = material diffuse x colour texture
    base_out = None
    color_tex = colour_texture(t)
    img = _find_image(color_tex)
    alpha_out = None
    # livery: a PAINT* material with a colour texture that is set to opaque
    # (blend One/Zero, no alpha test).  Its alpha masks livery (1) over the
    # paint colour (0) and nothing becomes transparent.  Paint parts set to
    # alpha blend / alpha test (wheel arches, fuel caps ...) stay transparent.
    is_paint = re.sub(r'\.\d{3}$', '', mat.name).upper().startswith('PAINT')
    livery = bool(img) and is_paint and (src, dst) == (2, 1) and t.alpha_ref < 0x20
    # avatar skin (SKIN slot): the alpha channel is a mask (mostly ~0), not
    # transparency; using it cuts holes into the body
    skin = bool(img) and layers.get('SKIN') == color_tex
    if skin:
        img.alpha_mode = 'NONE'
    traffic = traffic_layout(t)
    mat['tdu_traffic'] = bool(traffic)
    if traffic:
        img = None
        shade_kind, decal_kind = traffic
        # paint colour (scene setting, live) x baked shading, decals over it
        # by their alpha
        pa = N.new('ShaderNodeAttribute'); pa.attribute_type = 'VIEW_LAYER'
        pa.attribute_name = 'tdu_traffic_paint'; pa.location = (-600, 750)
        pa.label = 'traffic paint colour (TDU Lights panel)'
        base_out = pa.outputs['Color']
        simg = _find_image(layers.get(shade_kind))
        if simg:
            sn = N.new('ShaderNodeTexImage'); sn.image = simg; sn.location = (-600, 500)
            sn.label = 'Paint shading: ' + layers[shade_kind]
            mm = N.new('ShaderNodeMix'); mm.data_type = 'RGBA'; mm.blend_type = 'MULTIPLY'
            mm.location = (-300, 600); mm.inputs['Factor'].default_value = 1.0; mm.label = 'paint x shading'
            L.new(base_out, mm.inputs[6]); L.new(sn.outputs['Color'], mm.inputs[7])
            base_out = mm.outputs[2]
        dimg = _find_image(layers.get(decal_kind))
        if dimg:
            dn = N.new('ShaderNodeTexImage'); dn.image = dimg; dn.location = (-600, 250)
            dn.label = 'Decals: ' + layers[decal_kind]
            md = N.new('ShaderNodeMix'); md.data_type = 'RGBA'; md.blend_type = 'MIX'
            md.location = (-100, 400); md.label = 'decals over paint (alpha)'
            L.new(dn.outputs['Alpha'], md.inputs['Factor'])
            L.new(base_out, md.inputs[6]); L.new(dn.outputs['Color'], md.inputs[7])
            base_out = md.outputs[2]
    if img:
        tn = N.new('ShaderNodeTexImage'); tn.image = img; tn.location = (-600, 300)
        tn.label = 'DETAIL/COLOR: ' + color_tex
        mix = N.new('ShaderNodeMix'); mix.data_type = 'RGBA'
        mix.location = (-250, 300)
        mix.inputs[6].default_value = dif
        L.new(tn.outputs['Color'], mix.inputs[7])
        if livery:
            mix.blend_type = 'MIX'; mix.label = 'livery over paint (alpha mask)'
            L.new(tn.outputs['Alpha'], mix.inputs['Factor'])
        else:
            mix.blend_type = 'MULTIPLY'; mix.label = 'x diffuse'
            mix.inputs['Factor'].default_value = 1.0
            alpha_out = None if skin else tn.outputs['Alpha']
        base_out = mix.outputs[2]
    # material family: x tiling material texture (UV 1) x baked shadow/AO (UV 2)
    for k, (kind, label, y) in enumerate((('MATERIAL', 'MATERIAL: ', 650), ('SHADOW', 'SHADOW: ', 500))):
        mimg = None if traffic else _find_image(layers.get(kind))
        if not mimg:
            continue
        mt = N.new('ShaderNodeTexImage'); mt.image = mimg; mt.location = (-600, y)
        mt.label = label + layers[kind]
        mm = N.new('ShaderNodeMix'); mm.data_type = 'RGBA'; mm.blend_type = 'MULTIPLY'
        mm.location = (-100, y); mm.inputs['Factor'].default_value = 1.0
        mm.label = 'x ' + kind.lower()
        if base_out is not None:
            L.new(base_out, mm.inputs[6])
        else:
            mm.inputs[6].default_value = dif
        L.new(mt.outputs['Color'], mm.inputs[7])
        base_out = mm.outputs[2]
    if base_out:
        L.new(base_out, bsdf.inputs['Base Color'])
    else:
        bsdf.inputs['Base Color'].default_value = dif
    bsdf.inputs['Alpha'].default_value = t.diffuse[3]

    # specular colour -> tint + level; gloss map masks the specular level
    smax = max(spec[:3]) if max(spec[:3]) > 0 else 0.0
    bsdf.inputs['Specular Tint'].default_value = (
        (spec[0] / smax, spec[1] / smax, spec[2] / smax, 1.0) if smax else (1, 1, 1, 1))
    level = min(1.0, smax)
    bsdf.inputs['Roughness'].default_value = power_to_roughness(power)
    img = _find_image(layers.get('GLOSS'))
    if img:
        tn = N.new('ShaderNodeTexImage'); tn.image = img; tn.location = (-600, -50)
        tn.label = 'GLOSS: ' + layers['GLOSS']
        _noncolor(img)
        m = N.new('ShaderNodeMath'); m.operation = 'MULTIPLY'; m.location = (-250, -50)
        m.inputs[1].default_value = level; m.label = 'x specular level'
        L.new(tn.outputs['Color'], m.inputs[0])
        L.new(m.outputs[0], bsdf.inputs['Specular IOR Level'])
        gloss_out = tn.outputs['Color']
    else:
        bsdf.inputs['Specular IOR Level'].default_value = level
        gloss_out = None

    img = _find_image(layers.get('NORMAL'))
    if img:
        tn = N.new('ShaderNodeTexImage'); tn.image = img; tn.location = (-750, -350)
        tn.label = 'NORMAL: ' + layers['NORMAL']
        _noncolor(img)
        # three kinds of normal maps in TDU:
        #   WS_*   object space, Y up (part shape baked in)       -> swizzle
        #   TS_*   tangent space, Y up (green = up)                -> swizzle
        #   others decided by content: blue-dominant = standard tangent
        #          space (interior *_N maps), green = Y-up tangent,
        #          rainbow = object space
        nkind = normal_map_kind(img, layers['NORMAL'])
        nm = N.new('ShaderNodeNormalMap'); nm.location = (0, -350)
        nm.space = 'OBJECT' if nkind == 'OBJECT_YUP' else 'TANGENT'
        if _uv_for(t, 'NORMAL'):
            nm.uv_map = _uv_for(t, 'NORMAL')
        nm.label = {'OBJECT_YUP': 'normal map (object space, Y up)', 'TANGENT_YUP': 'normal map (tangent, Y up)',
                    'TANGENT': 'normal map (tangent)'}[nkind]
        if nkind == 'TANGENT':
            L.new(tn.outputs['Color'], nm.inputs['Color'])
        else:
            # Y up: R = X, G = up, B = depth -> Blender (R, 1-B, G)
            sep = N.new('ShaderNodeSeparateColor'); sep.location = (-420, -350)
            inv = N.new('ShaderNodeMath'); inv.operation = 'SUBTRACT'; inv.location = (-300, -420)
            inv.inputs[0].default_value = 1.0
            comb = N.new('ShaderNodeCombineColor'); comb.location = (-180, -350)
            comb.label = 'swizzle Y-up -> Z-up'
            L.new(tn.outputs['Color'], sep.inputs['Color'])
            L.new(sep.outputs['Red'], comb.inputs['Red'])
            L.new(sep.outputs['Blue'], inv.inputs[1])
            L.new(inv.outputs[0], comb.inputs['Green'])
            L.new(sep.outputs['Green'], comb.inputs['Blue'])
            L.new(comb.outputs['Color'], nm.inputs['Color'])
        if traffic:
            # TS_RAY / TS_DIRT are scratch / dirt maps the game fades in with
            # damage; at full strength they streak the clean body
            nm.label = 'scratches / dirt (damage, not connected)'
        else:
            L.new(nm.outputs['Normal'], bsdf.inputs['Normal'])

    # emissive colour (always on) + light texture (lights switched off, strength 0)
    bsdf.inputs['Emission Color'].default_value = emi
    bsdf.inputs['Emission Strength'].default_value = 1.0 if max(emi[:3]) > 0 else 0.0
    # switchable lights: TEXLIGHT is the lit-state texture, GLOSSLIGHT the
    # glow mask (R = brake, G = reverse, B = headlight).  The switches are
    # scene properties read through Attribute nodes, so toggling them needs
    # no rebuild.
    lit_img = _find_image(layers.get('TEXLIGHT'))
    mask_img = _find_image(layers.get('GLOSSLIGHT'))
    # traffic corner panels: the mask itself says which light is where
    role = light_role(mat.name) or ('FRONT' if traffic else None)
    if re.sub(r'\.\d{3}$', '', mat.name).upper().startswith('GYRO'):
        role = 'GYRO'
    channels = [('Red', 'tdu_brake'), ('Green', 'tdu_reverse')]
    if role == 'GYRO':
        channels = [('Red', 'tdu_lightbar'), ('Green', 'tdu_lightbar'), ('Blue', 'tdu_lightbar')]
    elif role == 'FRONT':
        channels.append(('Blue', 'tdu_headlight'))
    if (lit_img or mask_img) and role:
        def attr(name, y):
            a = N.new('ShaderNodeAttribute'); a.attribute_type = 'VIEW_LAYER'
            a.attribute_name = name; a.location = (-450, y); a.label = name
            return a.outputs['Fac']
        if lit_img:
            tn = N.new('ShaderNodeTexImage'); tn.image = lit_img; tn.location = (-750, -650)
            tn.label = 'Light (on state): ' + layers['TEXLIGHT']
            L.new(tn.outputs['Color'], bsdf.inputs['Emission Color'])
        elif base_out:
            L.new(base_out, bsdf.inputs['Emission Color'])
        if mask_img:
            _noncolor(mask_img)
            mn = N.new('ShaderNodeTexImage'); mn.image = mask_img; mn.location = (-750, -950)
            mn.label = 'Glow mask: ' + layers['GLOSSLIGHT']
            sep = N.new('ShaderNodeSeparateColor'); sep.location = (-600, -950)
            L.new(mn.outputs['Color'], sep.inputs['Color'])
            total = None
            for i, (chan, prop) in enumerate(channels):
                m = N.new('ShaderNodeMath'); m.operation = 'MULTIPLY'; m.location = (-300, -900 - i * 120)
                m.label = '%s x %s' % (chan.lower(), prop[4:])
                L.new(sep.outputs[chan], m.inputs[0]); L.new(attr(prop, -900 - i * 120), m.inputs[1])
                if total is None:
                    total = m.outputs[0]
                else:
                    ad = N.new('ShaderNodeMath'); ad.operation = 'ADD'; ad.location = (-150, -900 - i * 120)
                    L.new(total, ad.inputs[0]); L.new(m.outputs[0], ad.inputs[1])
                    total = ad.outputs[0]
        else:
            total = attr('tdu_headlight' if role == 'FRONT' else 'tdu_brake', -900)
        st = N.new('ShaderNodeMath'); st.operation = 'MULTIPLY'; st.location = (0, -900)
        st.label = 'x light strength'
        L.new(total, st.inputs[0]); L.new(attr('tdu_light_strength', -1300), st.inputs[1])
        L.new(st.outputs[0], bsdf.inputs['Emission Strength'])

    shader_out = bsdf.outputs['BSDF']

    # cubemap reflection, added on top like the game's forward shader:
    # cube(R) * intensity * (fmin + (1 - fmin) * (1 - N.V) ^ fpow) [* gloss]
    rp = t.param(PARAM_REFLECTION)
    refl_tex = layers.get('REFLECTION')
    env_img = _find_image(refl_tex)
    if rp and env_img and rp.value[0] > 0:
        inten, fpow, fmin = rp.value[0], max(rp.value[1], 0.0), min(max(rp.value[2], 0.0), 1.0)
        tc = N.new('ShaderNodeTexCoord'); tc.location = (-750, -900)
        env = N.new('ShaderNodeTexEnvironment'); env.image = env_img; env.location = (-550, -900)
        env.label = 'REFLECTION: %s' % refl_tex
        L.new(tc.outputs['Reflection'], env.inputs['Vector'])
        geo = N.new('ShaderNodeNewGeometry'); geo.location = (-750, -1150)
        dot = N.new('ShaderNodeVectorMath'); dot.operation = 'DOT_PRODUCT'; dot.location = (-550, -1150)
        L.new(geo.outputs['Normal'], dot.inputs[0]); L.new(geo.outputs['Incoming'], dot.inputs[1])
        one_minus = N.new('ShaderNodeMath'); one_minus.operation = 'SUBTRACT'; one_minus.location = (-380, -1150)
        one_minus.inputs[0].default_value = 1.0; one_minus.use_clamp = True
        L.new(dot.outputs['Value'], one_minus.inputs[1])
        pw = N.new('ShaderNodeMath'); pw.operation = 'POWER'; pw.location = (-220, -1150)
        pw.inputs[1].default_value = fpow
        L.new(one_minus.outputs[0], pw.inputs[0])
        fr = N.new('ShaderNodeMapRange'); fr.location = (-60, -1150); fr.label = 'fresnel'
        fr.inputs['To Min'].default_value = fmin
        fr.inputs['To Max'].default_value = 1.0
        L.new(pw.outputs[0], fr.inputs['Value'])
        k = N.new('ShaderNodeMath'); k.operation = 'MULTIPLY'; k.location = (100, -1150)
        k.inputs[1].default_value = inten; k.label = 'x intensity (0x3E.x)'
        L.new(fr.outputs['Result'], k.inputs[0])
        weight = k.outputs[0]
        if gloss_out is not None:
            gm = N.new('ShaderNodeMath'); gm.operation = 'MULTIPLY'; gm.location = (100, -1000)
            gm.label = 'x gloss map'
            L.new(weight, gm.inputs[0]); L.new(gloss_out, gm.inputs[1])
            weight = gm.outputs[0]
        em = N.new('ShaderNodeEmission'); em.location = (250, -900); em.label = 'cubemap reflection'
        L.new(env.outputs['Color'], em.inputs['Color'])
        L.new(weight, em.inputs['Strength'])
        add = N.new('ShaderNodeAddShader'); add.location = (450, -300)
        L.new(shader_out, add.inputs[0]); L.new(em.outputs[0], add.inputs[1])
        shader_out = add.outputs[0]

    # alpha source: the colour texture's alpha; materials without a colour
    # texture use the gloss map as alpha (TDU quirk: MIRROR, TS_LOGO, PAINT1
    # cut out with their black/white gloss texture)
    alpha_label = 'colour alpha'
    if alpha_out is None and gloss_out is not None and not livery and not traffic:
        alpha_out = gloss_out
        alpha_label = 'gloss map as alpha'

    def alpha_test(src_socket):
        gt = N.new('ShaderNodeMath'); gt.operation = 'GREATER_THAN'; gt.location = (0, -200)
        gt.inputs[1].default_value = t.alpha_ref / 255.0
        gt.label = 'alpha test %d (%s)' % (t.alpha_ref, alpha_label)
        L.new(src_socket, gt.inputs[0])
        L.new(gt.outputs[0], bsdf.inputs['Alpha'])

    CUTOUT_REF = 0x20       # refs like 2 just mean "alpha > 0"; 127 / 204 are real cut-outs

    # blend states -> Blender transparency
    if livery:                                   # livery paint is solid
        _set_method(mat, 'DITHERED')
    elif src == 5 and dst == 6:                  # alpha blend
        if alpha_out:
            if t.alpha_ref >= CUTOUT_REF:
                alpha_test(alpha_out)
                _set_method(mat, 'DITHERED')
            else:
                L.new(alpha_out, bsdf.inputs['Alpha'])
                _set_method(mat, 'BLENDED')
        else:
            _set_method(mat, 'BLENDED')
    elif src == 5 and dst == 2 or src == 2 and dst == 2:   # additive (flares)
        tr = N.new('ShaderNodeBsdfTransparent'); tr.location = (250, 250)
        em = N.new('ShaderNodeEmission'); em.location = (250, 400)
        em.inputs['Color'].default_value = emi if max(emi[:3]) else dif
        if base_out:
            L.new(base_out, em.inputs['Color'])
        add = N.new('ShaderNodeAddShader'); add.location = (450, 300)
        L.new(tr.outputs[0], add.inputs[0]); L.new(em.outputs[0], add.inputs[1])
        if alpha_out:
            ma = N.new('ShaderNodeMath'); ma.operation = 'MULTIPLY'; ma.location = (100, 450)
            L.new(alpha_out, ma.inputs[0]); ma.inputs[1].default_value = 1.0
            L.new(ma.outputs[0], em.inputs['Strength'])
        shader_out = add.outputs[0]
        _set_method(mat, 'BLENDED')
    elif src == 9 and dst == 1:                  # multiply (shadow decals)
        tr = N.new('ShaderNodeBsdfTransparent'); tr.location = (250, 250)
        if base_out:
            L.new(base_out, tr.inputs['Color'])
        else:
            tr.inputs['Color'].default_value = dif
        shader_out = tr.outputs[0]
        _set_method(mat, 'BLENDED')
    elif t.alpha_ref >= CUTOUT_REF and alpha_out:    # opaque with alpha test
        alpha_test(alpha_out)
        _set_method(mat, 'DITHERED')
    else:
        _set_method(mat, 'DITHERED')

    # cut-out materials must also cut their additive reflection
    if t.alpha_ref >= CUTOUT_REF and alpha_out and not livery \
            and shader_out.node.bl_idname == 'ShaderNodeAddShader' and not (src == 5 and dst == 2):
        mix = N.new('ShaderNodeMixShader'); mix.location = (500, -150)
        tr = N.new('ShaderNodeBsdfTransparent'); tr.location = (350, -50)
        gt = next(n for n in N if n.bl_idname == 'ShaderNodeMath' and n.label.startswith('alpha test'))
        L.new(gt.outputs[0], mix.inputs['Fac'])
        L.new(tr.outputs[0], mix.inputs[1]); L.new(shader_out, mix.inputs[2])
        shader_out = mix.outputs[0]

    L.new(shader_out, out.inputs[0])
    _apply_wrap(t, N, L)
    # Solid view "Texture" mode shows the active image node: make that the
    # colour texture, never a mask / normal / reflection image
    color_node = next((n for n in N if n.bl_idname == 'ShaderNodeTexImage'
                       and n.label.startswith('DETAIL/COLOR')), None)
    if color_node is None:
        # no colour texture: an unconnected 1x1 image in the diffuse colour,
        # only so Solid view shows the material colour instead of a
        # reflection / mask image
        iname = 'tdu_solid_' + mat.name
        flat = bpy.data.images.get(iname) or bpy.data.images.new(iname, 1, 1)
        flat['tdu_internal'] = True
        fc = _traffic_colour() if traffic else t.diffuse
        flat.pixels[:] = (min(max(fc[0], 0), 1), min(max(fc[1], 0), 1),
                          min(max(fc[2], 0), 1), 1.0)
        color_node = N.new('ShaderNodeTexImage'); color_node.image = flat
        color_node.label = 'Solid view colour (not used for rendering)'
        color_node.location = (-750, 600)
    N.active = color_node
    for n in N:
        n.select = n is color_node
    # Solid view "Material" colour: diffuse x average colour of the texture
    vc = _traffic_colour() if traffic else dif[:3]
    cimg = color_node.image if color_node is not None else None
    if cimg is not None and not cimg.get('tdu_internal'):
        avg = _average_colour(cimg)
        if avg:
            vc = [a * b for a, b in zip(vc, avg)]
    mat.diffuse_color = (*vc, 1.0)


def _traffic_colour():
    sc = bpy.context.scene
    return tuple(sc.tdu_traffic_paint) if sc is not None and hasattr(sc, 'tdu_traffic_paint') else (0.08, 0.18, 0.45)


def _average_colour(img):
    """Mean RGB of an image (cached on the image)."""
    if 'tdu_avg' in img:
        return tuple(img['tdu_avg'])
    try:
        import numpy as np
        w, h = img.size
        if not w or not h:
            return None
        px = np.empty(w * h * 4, np.float32)
        img.pixels.foreach_get(px)
        avg = [float(v) for v in px.reshape(-1, 4)[:, :3].mean(0)]
    except Exception:
        return None
    img['tdu_avg'] = avg
    return tuple(avg)


def _uv_for(t, kind):
    """UV layer a slot reads: MATERIAL -> UV 1; DETAIL2 and, in the material
    shaders (with MATERIAL / SHADOW slots), the atlas maps -> UV 2."""
    traffic = traffic_layout(t)
    if traffic:
        return {traffic[0]: 'UVMap', traffic[1]: 'UVMap.001', 'NORMAL': 'UVMap.002',
                # the light textures share the decal sheet's layout
                'TEXLIGHT': 'UVMap.001', 'GLOSSLIGHT': 'UVMap.001'}.get(kind)
    kinds = {l.kind.upper() for l in t.layers}
    material_family = 'MATERIAL' in kinds or 'SHADOW' in kinds
    if kind == 'MATERIAL':
        return 'UVMap'
    if kind == 'DETAIL2':
        return 'UVMap.001'
    if material_family and kind in ('DETAIL', 'NORMAL', 'GLOSS', 'SHADOW'):
        return 'UVMap.001'
    return None


_LABEL_KIND = (('Paint shading: ', ('SHADOW', 'DETAIL')), ('Decals: ', ('DETAIL2', 'DETAIL')), ('MATERIAL: ', ('MATERIAL',)), ('SHADOW: ', ('SHADOW',)), ('DETAIL2: ', ('DETAIL2',)),('DETAIL/COLOR: ', ('DETAIL', 'COLOR')), ('GLOSS: ', ('GLOSS',)), ('NORMAL: ', ('NORMAL',)),
               ('Light (on state): ', ('TEXLIGHT',)), ('Glow mask: ', ('GLOSSLIGHT',)))


def _apply_wrap(t, N, L):
    """Texture address modes per slot (D3D: 1 wrap, 2 mirror, 3 clamp,
    4 border).  Same mode on both axes -> image node extension; different
    modes -> per-axis UV math in front of the node."""
    slots = {l.kind.upper(): l for l in t.layers if l.texture}
    for node in list(N):
        if node.bl_idname != 'ShaderNodeTexImage':
            continue
        layer = None
        for prefix, kinds in _LABEL_KIND:
            if node.label.startswith(prefix):
                layer = next((slots[k] for k in kinds if k in slots), None)
                break
        if layer is None:
            continue
        try:
            b = bytes.fromhex(layer.settings)
            u, v = b[8], b[9]
        except (ValueError, IndexError):
            continue
        uvname = _uv_for(t, layer.kind.upper())
        if u == v or not (u and v):
            node.extension = WRAP_EXTENSION.get(u or v, 'REPEAT')
            if uvname:
                uvn = N.new('ShaderNodeUVMap'); uvn.uv_map = uvname
                uvn.location = node.location.x - 200, node.location.y
                L.new(uvn.outputs['UV'], node.inputs['Vector'])
            continue
        uvn = N.new('ShaderNodeUVMap'); uvn.location = node.location.x - 520, node.location.y
        if uvname:
            uvn.uv_map = uvname
        sep = N.new('ShaderNodeSeparateXYZ'); sep.location = node.location.x - 360, node.location.y
        comb = N.new('ShaderNodeCombineXYZ'); comb.location = node.location.x - 120, node.location.y
        comb.label = 'wrap U %s / V %s' % (WRAP_EXTENSION.get(u, '?').lower(), WRAP_EXTENSION.get(v, '?').lower())
        L.new(uvn.outputs['UV'], sep.inputs[0])
        for i, (mode, axis) in enumerate(((u, 'X'), (v, 'Y'))):
            m = N.new('ShaderNodeMath'); m.location = node.location.x - 240, node.location.y - i * 60
            if mode == 1:
                m.operation = 'FRACT'
            elif mode == 2:
                m.operation = 'PINGPONG'; m.inputs[1].default_value = 1.0
            else:                                   # clamp / border
                m.operation = 'ADD'; m.inputs[1].default_value = 0.0; m.use_clamp = True
            L.new(sep.outputs[axis], m.inputs[0])
            L.new(m.outputs[0], comb.inputs[axis])
        L.new(comb.outputs[0], node.inputs['Vector'])
        node.extension = 'EXTEND'


def normal_map_kind(img, texname):
    """'OBJECT_YUP', 'TANGENT_YUP' or 'TANGENT' (see build_preview)."""
    up = (texname or '').upper()
    if up.startswith('WS_'):
        return 'OBJECT_YUP'
    if up.startswith('TS_'):
        return 'TANGENT_YUP'
    cached = img.get('tdu_nmap')
    if cached in ('OBJECT_YUP', 'TANGENT_YUP', 'TANGENT'):
        return cached
    kind = 'OBJECT_YUP'
    try:
        import numpy as np
        w, h = img.size
        a = np.empty(w * h * 4, np.float32)
        img.pixels.foreach_get(a)
        a = a.reshape(-1, 4)[::7]
        r, g, b = a[:, 0].mean(), a[:, 1].mean(), a[:, 2].mean()
        if b > g + 0.15 and b > r + 0.15:
            kind = 'TANGENT'
        elif g > b + 0.15 and g > r + 0.15:
            kind = 'TANGENT_YUP'
    except Exception:
        pass
    img['tdu_nmap'] = kind
    return kind


def _noncolor(img):
    try:
        img.colorspace_settings.name = 'Non-Color'
    except TypeError:
        pass


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def shader_features(t):
    """What the material needs from the game shader, read from its slots and
    states (replaces ZModeler's name tags; an exporter picks the shader
    template from this for new materials)."""
    kinds = {l.kind.upper(): l.texture for l in t.layers}
    f = []
    if kinds.get('NORMAL'):
        f.append('normal map')
    if kinds.get('TEXLIGHT'):
        f.append('switchable light')
    if kinds.get('GLOSSLIGHT'):
        f.append('glow mask')
    if 'COLOR' in kinds:
        f.append('unlit colour')
    if kinds.get('REFLECTION'):
        f.append('reflection')
    has_color = colour_texture(t)
    if t.alpha_ref >= 0x20 and not has_color and kinds.get('GLOSS'):
        f.append('gloss map as alpha')
    return f


class MATERIAL_OT_tdu_rebuild(bpy.types.Operator):
    """Rebuild the preview node tree from the TDU values"""
    bl_idname = 'material.tdu_rebuild_preview'
    bl_label = 'Rebuild preview'
    bl_options = {'REGISTER', 'UNDO'}

    all: BoolProperty(name='All TDU materials', default=False)

    def execute(self, context):
        mats = ([m for m in bpy.data.materials if m.tdu.is_tdu] if self.all
                else [context.material] if context.material else [])
        for m in mats:
            build_preview(m)
        return {'FINISHED'}


SHADER_NAMES = {
    '57736c1cb8573118': 'Standard',
    '6664d63183343866': 'Traffic paint (colour set by the game)',
    'f85eae55c4df88c2': 'Normal mapped',
    'efbeadde6ba9dafc': 'Flare (unlit, additive)',
    'ee8945bc32ce78ac': 'Shadow (multiply)',
    'ff8945bc32df78ac': 'Unlit colour',
    '2a94d3318334381b': 'Plate (normal mapped)',
    '4e5c0da09021b1ca': 'Material + normal map (disc, interior)',
    '62f89b71727ff069': 'Material + normal map (variant)',
    '5ce6895701359cb3': 'Material',
    '57736c1cdddddddd': 'Standard, two layers (interior glass)',
    '957bb57eb416ad7d': 'Unlit (screen)',
}
def colour_texture(t):
    """Texture that gives the base colour.  Cars: DETAIL / COLOR.  Avatar
    shaders use other slots: bodies SKIN (DETAIL there is a tiling grain
    map), eyes / teeth TEX, clothes the first slot (OCCLUSION, holding the
    garment texture) with pattern layers LAYER1-3."""
    kinds = {l.kind.upper(): l.texture for l in t.layers if l.texture}
    for k in ('SKIN', 'TEX'):
        if kinds.get(k):
            return kinds[k]
    if any(l.kind.upper().startswith('LAYER') for l in t.layers):
        first = min(t.layers, key=lambda l: l.index)
        if first.texture:
            return first.texture
    if kinds.get('DETAIL') or kinds.get('COLOR'):
        return kinds.get('DETAIL') or kinds.get('COLOR')
    # other avatar shaders (HAIR on eyebrows / hair / beards ...): the first
    # textured slot that is not clearly a map of another kind
    for l in sorted(t.layers, key=lambda l: l.index):
        if l.texture and l.kind.upper() not in _NOT_COLOUR:
            return l.texture
    return None


_NOT_COLOUR = {'NORMAL', 'GLOSS', 'REFLECTION', 'GLOSSLIGHT', 'TEXLIGHT', 'SHADOW', 'MATERIAL',
               'DETAIL2', 'SKIN2', 'SPECULAR', 'MASK', 'BUMP'}


SLOT_NAMES = {'DETAIL': 'Colour', 'COLOR': 'Colour', 'SKIN': 'Skin (colour)', 'SKIN2': 'Skin 2', 'TEX': 'Colour', 'DETAIL2': 'Detail 2 (UV 2)', 'NORMAL': 'Normal map',
              'GLOSS': 'Gloss / specular', 'REFLECTION': 'Reflection',
              'GLOSSLIGHT': 'Glow mask (R brake, G reverse, B head)',
              'TEXLIGHT': 'Light (on state)', 'MATERIAL': 'Material (tiling, UV 1)', 'SHADOW': 'Shadow / AO (UV 2)'}
REFLECTION_ITEMS = [('CUBEMAP', 'Scene, sharp', 'CUBEMAP: replaced in-game by the captured scene reflection'),
                    ('CUBEMAPB', 'Scene, blurred', 'CUBEMAPB: replaced in-game by the blurred scene reflection'),
                    ('CUBEINT', 'Interior', 'CUBEINT: static interior cubemap'),
                    ('CUBEINTB', 'Interior, blurred', 'CUBEINTB: static interior cubemap, blurred'),
                    ('OTHER', 'Other', 'Custom cubemap name')]


def _refl_layer(t):
    return next((l for l in t.layers if l.kind.upper() == 'REFLECTION'), None)


def _get_refl(self):
    l = _refl_layer(self)
    names = [i[0] for i in REFLECTION_ITEMS]
    if l is None or l.texture.upper() not in names:
        return len(names) - 1
    return names.index(l.texture.upper())


def _set_refl(self, v):
    l = _refl_layer(self)
    name = REFLECTION_ITEMS[v][0]
    if l is None or name == 'OTHER':
        return
    img = next((i for i in bpy.data.images if i.get('tdu_texture', '').upper() == name), None)
    l.texture = name
    l.image = img          # None if that cubemap is not loaded: no stale preview


TDUMaterial.__annotations__['reflection_source'] = bpy.props.EnumProperty(
    name='Reflection', items=REFLECTION_ITEMS, get=_get_refl, set=_set_refl)


class MATERIAL_OT_tdu_open_texture(bpy.types.Operator):
    """Load an image (.dds, .png, .tga or a TDU .2db) into this texture slot"""
    bl_idname = 'material.tdu_open_texture'
    bl_label = 'Open texture'
    bl_options = {'REGISTER', 'UNDO'}

    filepath: StringProperty(subtype='FILE_PATH')
    filter_glob: StringProperty(default='*.dds;*.png;*.tga;*.jpg;*.bmp;*.2db', options={'HIDDEN'})
    slot: IntProperty()
    material: StringProperty()

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        import os
        mat = bpy.data.materials.get(self.material)
        if mat is None:
            return {'CANCELLED'}
        layer = next((l for l in mat.tdu.layers if l.index == self.slot), None)
        if layer is None:
            return {'CANCELLED'}
        path = bpy.path.abspath(self.filepath)
        stem = os.path.splitext(os.path.basename(path))[0]
        if path.lower().endswith('.2db'):
            from . import tdu_formats as T
            with open(path, 'rb') as f:
                name, dds = T.convert_2db(f.read())
            path = os.path.splitext(path)[0] + '.dds'
            with open(path, 'wb') as f:
                f.write(dds)
        img = bpy.data.images.load(path, check_existing=True)
        img['tdu_texture'] = stem.upper()
        if layer.kind.upper() in ('NORMAL', 'GLOSS', 'GLOSSLIGHT'):
            try:
                img.colorspace_settings.name = 'Non-Color'
            except TypeError:
                pass
        layer.image = img
        return {'FINISHED'}


def draw_tdu_material(layout, mat):
    t = mat.tdu
    col = layout.column()
    head = col.row(align=True)
    head.label(text=SHADER_NAMES.get(t.shader_id, 'Shader ' + t.shader_id), icon='SHADING_RENDERED')
    head.prop(t, 'auto_preview', text='', icon='FILE_REFRESH')
    op = head.operator(MATERIAL_OT_tdu_rebuild.bl_idname, text='', icon='NODETREE')
    feats = shader_features(t)
    col.label(text=', '.join(feats) if feats else 'no extra features')
    col.prop(t, 'uses_paint')

    box = layout.box()
    box.label(text='Colour & specular', icon='COLOR')
    c = box.column(align=True)
    c.prop(t, 'diffuse', text='Diffuse')
    c.prop(t, 'specular', text='Specular')
    p = t.param(PARAM_POWER)
    if p:
        c.prop(p, 'value', index=0, text='Specular power')
    c.prop(t, 'emissive', text='Emissive')

    box = layout.box()
    box.label(text='Textures', icon='TEXTURE')
    for l in t.layers:
        if not l.kind or l.kind.upper() == 'REFLECTION':
            continue
        r = box.row(align=True)
        r.label(text=SLOT_NAMES.get(l.kind.upper(), l.kind))
        r.prop(l, 'image', text='')
        o = r.operator(MATERIAL_OT_tdu_open_texture.bl_idname, text='', icon='FILEBROWSER')
        o.slot, o.material = l.index, mat.name
        if l.texture:
            w = box.row(align=True)
            w.label(text='')
            w.prop(l, 'wrap_u', text='U')
            w.prop(l, 'wrap_v', text='V')
        if l.texture and l.image is None:
            box.label(text='   %s: not loaded (set the common bank)' % l.texture, icon='ERROR')

    rl = _refl_layer(t)
    rp = t.param(PARAM_REFLECTION)
    if rl is not None or rp is not None:
        box = layout.box()
        box.label(text='Reflection', icon='WORLD')
        if rl is not None:
            box.prop(t, 'reflection_source', text='Source')
            if t.reflection_source == 'OTHER':
                box.prop(rl, 'texture', text='Cubemap')
        if rp is not None:
            c = box.column(align=True)
            c.prop(rp, 'value', index=0, text='Intensity')
            c.prop(rp, 'value', index=1, text='Fresnel power')
            c.prop(rp, 'value', index=2, text='Fresnel minimum')

    box = layout.box()
    box.label(text='Transparency', icon='MOD_OPACITY')
    box.prop(t, 'blend_mode', text='')
    if t.blend_mode in ('CUTOUT', 'BLEND'):
        box.prop(t, 'alpha_ref', text='Cutout threshold' if t.blend_mode == 'CUTOUT' else 'Alpha test')
    if 'gloss map as alpha' in feats:
        box.label(text='Alpha comes from the gloss map', icon='INFO')

    if any(l.kind.upper() in ('TEXLIGHT', 'GLOSSLIGHT') and l.texture for l in t.layers):
        box = layout.box()
        box.label(text='Light function', icon='LIGHT')
        role = light_role(mat.name)
        if role == 'FRONT':
            box.label(text='Front light: R brake, G reverse, B headlights')
        elif role == 'REAR':
            box.label(text='Rear light: R brake, G reverse (B turn signal, unused in TDU)')
        else:
            box.label(text='No light function in game: name must be LGT_FL/FR/RL/RR', icon='ERROR')

    box = layout.box()
    box.prop(t, 'show_advanced', icon='TRIA_DOWN' if t.show_advanced else 'TRIA_RIGHT', emboss=False)
    if t.show_advanced:
        box.prop(t, 'ambient')
        r = box.row(align=True)
        r.prop(t, 'src_blend'); r.prop(t, 'dst_blend')
        box.prop(t, 'states_raw')
        box.prop(t, 'par_flags')
        box.label(text='Shader parameters (id: value)')
        for prm in t.params:
            r = box.row(align=True)
            r.label(text='0x%02X  %s' % (prm.pid, prm.label))
            r.prop(prm, 'value', text='')
        box.label(text='Slot settings (raw)')
        for l in t.layers:
            r = box.row(align=True)
            r.label(text='%d %s' % (l.index, l.kind))
            r.prop(l, 'settings', text='')


def _light_update(self, context):
    # mirror into ID properties: Attribute nodes (View Layer) read these
    for key in ('tdu_headlight', 'tdu_brake', 'tdu_reverse', 'tdu_lightbar', 'tdu_light_strength'):
        val = getattr(self, key + '_on' if key != 'tdu_light_strength' else key)
        self[key] = float(val)
    self.update_tag()


def _traffic_update(self, context):
    c = tuple(self.tdu_traffic_paint)
    for m in bpy.data.materials:
        if m.get('tdu_traffic'):
            m.diffuse_color = (*c, 1.0)
            flat = bpy.data.images.get('tdu_solid_' + m.name)
            if flat is not None:
                flat.pixels[:] = (*c, 1.0)
    self.update_tag()


def ensure_light_props(scene):
    if 'tdu_traffic_paint' not in scene.keys():
        scene.tdu_traffic_paint = scene.tdu_traffic_paint   # store the default
    for key in ('tdu_headlight', 'tdu_brake', 'tdu_reverse', 'tdu_lightbar'):
        if key not in scene.keys():
            scene[key] = float(getattr(scene, key + '_on'))
    if 'tdu_light_strength' not in scene.keys():
        scene['tdu_light_strength'] = float(scene.tdu_light_strength)


def draw_lights(layout, sc, lightbar=False):
    box = layout.box()
    box.label(text='Lights', icon='LIGHT')
    c = box.column(align=True)
    c.prop(sc, 'tdu_headlight_on', toggle=True, icon='LIGHT_SPOT')
    c.prop(sc, 'tdu_brake_on', toggle=True, icon='LIGHT_POINT')
    c.prop(sc, 'tdu_reverse_on', toggle=True, icon='LIGHT_AREA')
    if lightbar:
        c.prop(sc, 'tdu_lightbar_on', toggle=True, icon='LIGHT_SUN')
    box.prop(sc, 'tdu_light_strength')


# ---------------------------------------------------------------------------
# "Fix materials": set up a material like its vanilla traffic counterpart
# (docs/traffic-materials.md).  Templates: traffic_templates.json, dumped
# from vanilla Compact1 (FRL_G, GYRO from Police1).
# ---------------------------------------------------------------------------

TRAFFIC_ZONES = ('TIRES', 'HO', 'RO', 'CHASSIS', 'BODY', 'F', 'R', 'FL', 'FR', 'RL', 'RR', 'ML', 'MR',
                 'BF', 'BR', 'BFL', 'BFR', 'BRL', 'BRR', 'DF', 'DR', 'DRL', 'DRR', 'DFL', 'DFR',
                 'SP1', 'SP2', 'SP3', 'SP4')
_TEMPLATES = None


def traffic_templates():
    global _TEMPLATES
    if _TEMPLATES is None:
        import json, os
        with open(os.path.join(os.path.dirname(__file__), 'traffic_templates.json'), encoding='utf-8') as f:
            _TEMPLATES = json.load(f)['materials']
    return _TEMPLATES


def base_name(n):
    return n[:-4] if len(n) > 4 and n[-4] == '.' and n[-3:].isdigit() else n


def _zone_guess(z):
    """Closest real zone for a wrong one (RF -> FR, HOOD -> HO)."""
    import difflib
    same = [x for x in TRAFFIC_ZONES if sorted(x) == sorted(z)]
    if same:
        return same[0]
    m = difflib.get_close_matches(z, TRAFFIC_ZONES, 1, 0.5)
    return m[0] if m else None


def traffic_role(name):
    """(template key or None, what it is, warning or '')."""
    n = base_name(name).upper()
    T = traffic_templates()
    zone = n[2:] if n.startswith('P_') else n
    lights = {'FL': 'left headlight', 'FR': 'right headlight', 'RL': 'left tail lights', 'RR': 'right tail lights'}
    if zone in lights:
        return 'P_' + zone, 'paint zone %s with %s' % (zone, lights[zone]), ''
    if n in T and n != 'TYRE':
        what = {'P_LR': 'low LOD body (painted)', 'GLASS_LR': 'low LOD glass', 'PERSO': 'driver',
                'SHADOW': 'shadow plane', 'D_SHADOW': 'blob shadow', 'BOTTOM': 'underside',
                'GYRO': 'police light bar', 'BRAKE_F_01': 'brake disc', 'WLR_FR_01': 'wheel LOD',
                'TYPE1': 'rim'}.get(n)
        if what is None:
            what = ('paint zone ' + zone) if n.startswith('P_') else ('breakable glass' if n.startswith('GLASS') else
                                                                     'flare' if n.startswith('FRL_') else n)
        warn = "D_SHADOW's texture is the car's own <CAR>_TR: set it in the slot" if n == 'D_SHADOW' else ''
        return n, what, warn
    if zone in TRAFFIC_ZONES:
        key = 'P_BF' if zone.startswith('B') and zone != 'BODY' else 'P_ML'
        return key, 'paint zone ' + zone, ''
    if n.startswith('P_'):
        g = _zone_guess(zone)
        return 'P_ML', 'painted, no damage zone', '%s is not a game damage zone (gets the paint colour only)%s' % (
            n, ', did you mean P_%s?' % g if g else '')
    if n.startswith('GLASS'):
        return 'GLASS_F', 'glass', '%s is not looked up: drawn as glass, does not shatter (GLASS_F / ML / MR / R do)' % n
    if n.startswith('FRL_'):
        return 'FRL_L', 'flare', ''
    if 'TIRE' in n or 'TYRE' in n:
        return 'TYRE', 'tyre', ''
    if n.startswith(('RIM', 'TYPE', 'WHEEL')):
        return 'TYPE1', 'rim', 'rim texture names come from Common_car (COMPACT1 ...): check the slots'
    if 'BRAKE' in n:
        return 'BRAKE_F_01', 'brake disc', ''
    return None, 'free name', ''


class _TemplateMat:
    """tdu_formats.Material look-alike built from a template, for fill()."""
    def __init__(self, d, name):
        from . import tdu_formats as TF
        self.name = name
        self.name_raw = TF.name_bytes(name)
        self.diffuse, self.ambient, self.specular, self.emissive = (tuple(d[k]) for k in
                                                                  ('diffuse', 'ambient', 'specular', 'emissive'))
        self.states = bytes.fromhex(d['states'])
        self.alpha_ref, self.src_blend, self.dst_blend = self.states[7], self.states[8], self.states[9]
        for k in ('shader_id', 'par_header', 'par_flags', 'lay_header', 'raw_mat', 'raw_par', 'raw_lay'):
            setattr(self, k, bytes.fromhex(d[k]))
        self.params = []
        for pid, ptype, size, value in d['params']:
            q = TF.Param()
            q.pid, q.ptype, q.size, q.value = pid, ptype, size, tuple(value)
            self.params.append(q)
        self.layers = []
        for index, kind, kind_raw, tex, tex_raw, settings in d['layers']:
            L = TF.Layer()
            L.index, L.kind, L.kind_raw = index, kind, bytes.fromhex(kind_raw)
            L.texture, L.texture_raw, L.settings = tex, bytes.fromhex(tex_raw), bytes.fromhex(settings)
            self.layers.append(L)


def light_spelling(mats):
    """'LGT_' when the car's materials use LGT_OF / LGT_ON / LGT_G, else 'LTG_'."""
    for m in mats:
        if m.tdu.is_tdu:
            for L in m.tdu.layers:
                if L.texture.upper().startswith('LGT_'):
                    return 'LGT_'
    return 'LTG_'


def apply_traffic_template(mat, key, spelling='LTG_'):
    from . import tdu_formats as TF
    name = base_name(mat.name).upper()
    tm = _TemplateMat(traffic_templates()[key], name)
    if spelling != 'LTG_':
        for L in tm.layers:
            if L.texture.upper().startswith('LTG_'):
                L.texture = spelling + L.texture[4:]
                L.texture_raw = TF.name_bytes(L.texture)
    fill(mat, tm, None)
    mat.tdu.auto_preview = False
    for q in mat.tdu.layers:                     # template names are not "original" for this material
        q.kind_orig, q.texture_orig = '', ''
    mat.tdu.auto_preview = True
    build_preview(mat)


class MATERIAL_OT_tdu_fix_traffic(bpy.types.Operator):
    """Set materials up like their vanilla traffic counterparts, from their
    names (P_FR = paint zone with the right headlight, GLASS_F = windscreen,
    FRL_W = indicator flare ...)"""
    bl_idname = 'material.tdu_fix_traffic'
    bl_label = 'Fix materials'
    bl_options = {'REGISTER', 'UNDO'}

    scope: bpy.props.EnumProperty(items=[('MODEL', 'Model', 'Every material of the active model (or the scene)'),
                                         ('ACTIVE', 'Active material', 'Only the active material')], default='MODEL')
    overwrite: BoolProperty(name='Also reset set-up materials', default=False,
                            description='Also replace materials that already have TDU settings (e.g. imported ones)')

    def execute(self, context):
        ob = context.object
        objs = list(context.scene.objects)
        if ob is not None:
            for col in bpy.data.collections:
                if 'tdu_kind' in col and ob.name in col.all_objects:
                    objs = list(col.all_objects)
                    break
        users = {}
        for o in objs:
            if o.type == 'MESH':
                for sl in o.material_slots:
                    if sl.material:
                        users.setdefault(sl.material, set()).add(o)
        if self.scope == 'ACTIVE':
            mats = [ob.active_material] if ob is not None and ob.active_material else []
        else:
            mats = list(users)
        spelling = light_spelling(users)
        fixed, skipped = [], []
        for m in mats:
            if m.tdu.is_tdu and not (self.overwrite or self.scope == 'ACTIVE'):
                continue
            key, what, warn = traffic_role(m.name)
            if key is None:
                skipped.append(m.name)
                continue
            apply_traffic_template(m, key, spelling)
            fixed.append(m.name)
            self.report({'INFO'}, '%s: set up as %s (vanilla %s)' % (m.name, what, key))
            if warn:
                self.report({'WARNING'}, warn)
            if m.tdu.shader_id == TRAFFIC_PAINT:
                few = sorted(o.name for o in users.get(m, ()) if len(o.data.uv_layers) < 3)
                if few:
                    self.report({'WARNING'}, '%s: painted panels need 3 UV maps (BODY_MAP, decals, scratches); '
                                'missing on %s' % (m.name, ', '.join(few)))
        if skipped:
            self.report({'WARNING'}, 'Free names, not changed (no vanilla role): ' + ', '.join(sorted(skipped)))
        self.report({'INFO'}, 'Fixed %d material%s' % (len(fixed), '' if len(fixed) == 1 else 's')
                    if fixed else 'Nothing to fix: every material already has TDU settings')
        return {'FINISHED'}


def draw_setup_hint(layout, mat):
    """For a material without TDU settings: what its name makes it, and the fix button."""
    key, what, warn = traffic_role(mat.name)
    box = layout.box()
    if key is None:
        box.label(text='%s: no TDU settings, free name (no vanilla role)' % mat.name, icon='INFO')
        box.label(text='Rename it (P_FR, GLASS_F, FRL_W ...) to give it a job')
        return
    box.label(text='%s: no TDU settings yet' % mat.name, icon='ERROR')
    box.label(text='Name says: %s (vanilla %s)' % (what, key))
    if warn:
        box.label(text=warn, icon='INFO')
    op = box.operator(MATERIAL_OT_tdu_fix_traffic.bl_idname, text='Set up like vanilla', icon='CHECKMARK')
    op.scope = 'ACTIVE'


class MATERIAL_PT_tdu(bpy.types.Panel):
    bl_label = 'TDU Material'
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'material'

    @classmethod
    def poll(cls, context):
        return context.material is not None

    def draw(self, context):
        if not context.material.tdu.is_tdu:
            draw_setup_hint(self.layout, context.material)
            return
        draw_tdu_material(self.layout, context.material)


class VIEW3D_PT_tdu_material(bpy.types.Panel):
    bl_label = 'TDU Material'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'TDU'

    @classmethod
    def poll(cls, context):
        ob = context.object
        return ob is not None and ob.active_material is not None

    def draw(self, context):
        ob = context.object
        self.layout.template_list('MATERIAL_UL_matslots', '', ob, 'material_slots', ob, 'active_material_index', rows=3)
        self.layout.label(text=ob.active_material.name, icon='MATERIAL')
        if not ob.active_material.tdu.is_tdu:
            draw_setup_hint(self.layout, ob.active_material)
            return
        draw_tdu_material(self.layout, ob.active_material)


classes = (TDULayer, TDUParam, TDUMaterial, MATERIAL_OT_tdu_rebuild, MATERIAL_OT_tdu_open_texture,
           MATERIAL_OT_tdu_fix_traffic,
           MATERIAL_PT_tdu, VIEW3D_PT_tdu_material)

_SCENE_PROPS = {
    'tdu_headlight_on': BoolProperty(name='Headlights', default=False, update=_light_update,
                                     description='Glow mask blue channel'),
    'tdu_brake_on': BoolProperty(name='Brake lights', default=False, update=_light_update,
                                 description='Glow mask red channel'),
    'tdu_reverse_on': BoolProperty(name='Reverse lights', default=False, update=_light_update,
                                   description='Glow mask green channel'),
    'tdu_lightbar_on': BoolProperty(name='Light bar', default=False, update=_light_update,
                                    description='Police light bar (GYRO material, all glow mask channels)'),
    'tdu_light_strength': bpy.props.FloatProperty(name='Light strength', default=3.0, min=0.0, soft_max=20.0,
                                                  update=_light_update),
    'tdu_traffic_paint': bpy.props.FloatVectorProperty(
        name='Traffic paint', subtype='COLOR', size=3, min=0.0, max=1.0, default=(0.08, 0.18, 0.45),
        update=_traffic_update,
        description='Body colour of traffic cars (the game picks it at runtime; not stored in the bank)'),
}


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Material.tdu = PointerProperty(type=TDUMaterial)
    for k, v in _SCENE_PROPS.items():
        setattr(bpy.types.Scene, k, v)


def unregister():
    del bpy.types.Material.tdu
    for k in _SCENE_PROPS:
        delattr(bpy.types.Scene, k)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)


# ---------------------------------------------------------------------------
# back to file format (for an exporter)
# ---------------------------------------------------------------------------

def to_format(mat):
    """Build a tdu_formats.Material from mat.tdu, ready for patch_2dm().

    Names keep their original raw bytes unless the readable text was edited
    in Blender, in which case the new text is folded like the game does.
    """
    from . import tdu_formats as T
    t = mat.tdu
    m = T.Material()
    m.name = mat.name
    m.name_raw = bytes.fromhex(t.name_raw)
    m.diffuse, m.ambient = tuple(t.diffuse), tuple(t.ambient)
    m.specular, m.emissive = tuple(t.specular), tuple(t.emissive)
    st = bytearray.fromhex(t.states_raw)
    st[7], st[8], st[9] = t.alpha_ref, int(t.src_blend), int(t.dst_blend)
    m.states = bytes(st)
    m.shader_id = bytes.fromhex(t.shader_id)
    m.par_header = bytes.fromhex(t.par_header)
    m.par_flags = bytes.fromhex(t.par_flags)
    m.lay_header = bytes.fromhex(t.lay_header)
    m.params = []
    for q in t.params:
        p = T.Param()
        p.pid, p.ptype, p.size, p.value = q.pid, q.ptype, q.size, tuple(q.value)
        m.params.append(p)
    m.layers = []
    for q in t.layers:
        L = T.Layer()
        L.index = q.index
        for attr in ('kind', 'texture'):
            raw = bytes.fromhex(getattr(q, attr + '_raw'))
            text = getattr(q, attr)
            keep = text == getattr(q, attr + '_orig')
            setattr(L, attr + '_raw', raw if keep or not text and not raw.strip(b'\0')
                    else T.name_bytes(text))
            setattr(L, attr, text)
        L.settings = bytes.fromhex(q.settings)
        m.layers.append(L)
    return m
