"""Procedural selftest shells (no bought content): a single-sided box house with a porch, a door HOLE,
glass windows and a gable roof.  `storeys=2` makes a two-storey house (stair case)."""
import bpy, bmesh, math
from mathutils import Vector
import ho_util as U


def mat(name, col):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.diffuse_color = col
    return m


def plane_wall(bm, p0, p1, z0, z1, holes, mi, outward):
    """Single-sided wall quad grid between p0..p1 with rectangular holes (s0, s1, hz0, hz1); normal = outward."""
    p0 = Vector((p0[0], p0[1], 0)); p1 = Vector((p1[0], p1[1], 0))
    L = (p1 - p0).length; d = (p1 - p0) / L
    xs = sorted(set([0.0, L] + [v for h in holes for v in h[:2]]))
    zs = sorted(set([z0, z1] + [v for h in holes for v in h[2:]]))
    for i in range(len(xs) - 1):
        for k in range(len(zs) - 1):
            xm = (xs[i] + xs[i + 1]) / 2; zm = (zs[k] + zs[k + 1]) / 2
            if any(h[0] < xm < h[1] and h[2] < zm < h[3] for h in holes):
                continue
            a = p0 + d * xs[i]; b = p0 + d * xs[i + 1]
            vs = [bm.verts.new((a.x, a.y, zs[k])), bm.verts.new((b.x, b.y, zs[k])),
                  bm.verts.new((b.x, b.y, zs[k + 1])), bm.verts.new((a.x, a.y, zs[k + 1]))]
            f = bm.faces.new(vs); f.material_index = mi
            f.normal_update()
            if f.normal.dot(Vector(outward)) < 0:
                f.normal_flip()


def quad(bm, pts, mi, want=None):
    f = bm.faces.new([bm.verts.new(p) for p in pts]); f.material_index = mi
    f.normal_update()
    if want is not None and f.normal.dot(Vector(want)) < 0:
        f.normal_flip()
    return f


def box(bm, lo, hi, mi):
    r = bmesh.ops.create_cube(bm, size=1.0)
    for v in r['verts']:
        v.co = Vector((lo[0] if v.co.x < 0 else hi[0], lo[1] if v.co.y < 0 else hi[1], lo[2] if v.co.z < 0 else hi[2]))
    for f in bm.faces:
        if any(v in r['verts'] for v in f.verts):
            f.material_index = mi


def build_house(path, W=10.0, D=8.0, fz=0.5, storeys=1, door_w=1.2, door_h=2.3):
    U.reset_scene()
    names = ['Wall_Siding', 'Glass', 'Roof_Shingles', 'Floor_Porch', 'Foundation_Concrete', 'Window_Frame']
    cols = [(0.8, 0.78, 0.7, 1), (0.6, 0.7, 0.8, 0.3), (0.3, 0.3, 0.32, 1), (0.5, 0.35, 0.2, 1), (0.5, 0.5, 0.5, 1), (0.9, 0.9, 0.9, 1)]
    me = bpy.data.meshes.new('Selftest_House')
    for n, c in zip(names, cols):
        me.materials.append(mat(n, c))
    bm = bmesh.new()
    x0, x1, y0, y1 = -W / 2, W / 2, -D / 2, D / 2
    sh = 2.8
    top = fz + sh * storeys
    # windows per storey: (s0, s1) along each wall; sill 0.9, head 2.1 above each storey floor
    def wins(L, n):
        out = []
        for k in range(n):
            c = L * (k + 1) / (n + 1)
            out.append((c - 0.6, c + 0.6))
        return out
    glass = []
    walls = [((x0, y0), (x1, y0), (0, -1, 0)), ((x1, y0), (x1, y1), (1, 0, 0)),
             ((x1, y1), (x0, y1), (0, 1, 0)), ((x0, y1), (x0, y0), (-1, 0, 0))]
    for wi, (a, b, n) in enumerate(walls):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        holes = []
        for s in range(storeys):
            sz = fz + s * sh
            ws = wins(L, 2)
            if wi == 0 and s == 0:
                ws = [(0.8, 2.0), (L - 2.0, L - 0.8)]     # front: window, door in the middle, window
                holes.append((L / 2 - door_w / 2, L / 2 + door_w / 2, fz, fz + door_h))
            for (s0, s1) in ws:
                holes.append((s0, s1, sz + 0.9, sz + 2.1))
                glass.append((a, b, n, s0, s1, sz + 0.9, sz + 2.1))
        plane_wall(bm, a, b, fz, top, holes, 0, n)
    for (a, b, n, s0, s1, z0, z1) in glass:
        a = Vector((a[0], a[1], 0)); b = Vector((b[0], b[1], 0)); d = (b - a).normalized(); nn = Vector(n)
        inset = -nn * 0.04
        p = [a + d * s0 + inset, a + d * s1 + inset]
        quad(bm, [(p[0].x, p[0].y, z0), (p[1].x, p[1].y, z0), (p[1].x, p[1].y, z1), (p[0].x, p[0].y, z1)], 1, n)
        # frame: 4 thin reveal quads from the wall plane to the glass
        for (u0, u1, zz0, zz1) in ((s0, s0, z0, z1), (s1, s1, z0, z1)):
            q0 = a + d * u0; quad(bm, [(q0.x, q0.y, zz0), (q0.x + inset.x, q0.y + inset.y, zz0),
                                       (q0.x + inset.x, q0.y + inset.y, zz1), (q0.x, q0.y, zz1)], 5)
    # foundation box (top = floor level) and porch slab in front of the door
    box(bm, (x0, y0, 0), (x1, y1, fz - 0.0), 4)
    box(bm, (-2.0, y0 - 2.2, 0), (2.0, y0 - 0.001, fz), 3)
    # gable roof (ridge along X) with gable-end triangles
    ov = 0.4; rh = 2.2
    rz = top + rh
    quad(bm, [(x0 - ov, y0 - ov, top - 0.15), (x1 + ov, y0 - ov, top - 0.15), (x1 + ov, 0, rz), (x0 - ov, 0, rz)], 2, (0, -1, 1))
    quad(bm, [(x0 - ov, 0, rz), (x1 + ov, 0, rz), (x1 + ov, y1 + ov, top - 0.15), (x0 - ov, y1 + ov, top - 0.15)], 2, (0, 1, 1))
    for xx, nx in ((x0, -1), (x1, 1)):
        f = bm.faces.new([bm.verts.new((xx, y0, top)), bm.verts.new((xx, y1, top)), bm.verts.new((xx, 0, rz))])
        f.material_index = 0; f.normal_update()
        if f.normal.x * nx < 0:
            f.normal_flip()
    bm.to_mesh(me); bm.free()
    U.box_uv(me, 0.5)
    o = bpy.data.objects.new('Selftest_House', me); bpy.context.scene.collection.objects.link(o)
    bpy.ops.object.select_all(action='DESELECT'); o.select_set(True)
    bpy.ops.export_scene.fbx(filepath=path, use_selection=True, object_types={'MESH'}, apply_scale_options='FBX_SCALE_UNITS')
    return {'fbx': path, 'tris': U.tris_of(o)}


def run(job):
    return build_house(job['path'], storeys=job.get('storeys', 1), W=job.get('W', 10.0), D=job.get('D', 8.0))
