"""Makes an animated preview GLB from a BVH: a plain stick figure, one tapered shape per bone, moving with the
skeleton, so Lift's viewer (which shows meshes, not bare bones) can play Kimodo's motion.

Runs in its own Python with bpy (Blender wants the main thread). argv: motion.bvh preview.glb
"""
import sys

import bpy
from mathutils import Vector


def main(bvh, out):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Kimodo writes centimetres; the shapes below are sized in metres, and glTF is in metres.
    bpy.ops.import_anim.bvh(filepath=bvh, global_scale=0.01, update_scene_fps=True, update_scene_duration=True)
    arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    verts, faces, groups = [], [], []
    for b in arm.data.bones:
        h, t = b.head_local, b.tail_local
        axis = t - h
        n = axis.length
        if n < 1e-4 or (b.parent is None and len(b.children) == 1):  # Kimodo's Root only carries Hips: not a body part
            continue
        side = axis.orthogonal().normalized() * min(0.12 * n, 0.03)
        other = axis.normalized().cross(side)
        mid = h + axis * 0.15
        i = len(verts)
        verts += [h, mid + side, mid + other, mid - side, mid - other, t]
        faces += [(i, i + 1, i + 2), (i, i + 2, i + 3), (i, i + 3, i + 4), (i, i + 4, i + 1),
                  (i + 5, i + 2, i + 1), (i + 5, i + 3, i + 2), (i + 5, i + 4, i + 3), (i + 5, i + 1, i + 4)]
        groups.append((b.name, range(i, i + 6)))
    mesh = bpy.data.meshes.new("Skeleton")
    mesh.from_pydata([arm.matrix_world @ Vector(v) for v in verts], [], faces)
    mat = bpy.data.materials.new("Skeleton")
    mat.use_nodes = True
    next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value = (0.35, 0.55, 0.85, 1)
    mesh.materials.append(mat)
    body = bpy.data.objects.new("Skeleton", mesh)
    bpy.context.scene.collection.objects.link(body)
    for name, idx in groups:
        body.vertex_groups.new(name=name).add(list(idx), 1.0, "REPLACE")
    body.parent = arm
    body.matrix_parent_inverse = arm.matrix_world.inverted()
    body.modifiers.new("Armature", "ARMATURE").object = arm
    bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_animations=True, export_skins=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
