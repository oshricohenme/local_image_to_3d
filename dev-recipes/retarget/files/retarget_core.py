"""Moves one skeleton's animation onto another rig, in Blender (bpy).

Every rig is read by its shape, not its bone names: the hips are where the legs and the spine meet, the chest is
where the arms leave the spine, and each limb follows its longest line of bones. That covers any naming (Unreal
mannequin and Quaternius, Mixamo, Rigify, SOMA from Kimodo) and UniRig's skeletons, whose bones are only numbered.
Names help with two things only: telling left from right, and finding the head when the neck has several bones.

The motion moves over as world-space rotations, relative to each rig's rest pose, after turning the source to face
the way the target faces. Each target bone first takes the direction its source bone had at rest, so an A-pose
clip works on a T-pose rig and back. The hips carry the travel, scaled by hip height.
"""
import math
import re

import bpy
from mathutils import Matrix, Quaternion, Vector

UP = Vector((0.0, 0.0, 1.0))
HIPS = re.compile(r"pelvis|hips?\b|hips?$", re.I)
HEAD = re.compile(r"head", re.I)


class RigError(RuntimeError):
    """A rig Lift can't read: no skeleton, or no hips, spine and legs."""


def _rot(m):
    return m.to_3x3().normalized().to_quaternion()


def side_of(name):
    """"L", "R" or None from a bone name: LeftArm, upperarm_l, DEF-thigh.L, L_Thigh."""
    n = name.lower()
    if "left" in n:
        return "L"
    if "right" in n:
        return "R"
    if re.search(r"(^|[^a-z])l([^a-z]|$)", n):
        return "L"
    if re.search(r"(^|[^a-z])r([^a-z]|$)", n):
        return "R"
    return None


class Rig:
    """One armature, read by shape. `bones` maps a canonical part (hips, spine, chest, neck, head,
    shoulder.L, upper_arm.L, forearm.L, hand.L, thigh.L, shin.L, foot.L, toe.L and the .R ones) to a bone name."""

    def __init__(self, obj):
        self.obj = obj
        self.W = obj.matrix_world.copy()
        bones = obj.data.bones
        if len(bones) < 5:
            raise RigError(f"{obj.name} has {len(bones)} bones; Lift needs a skeleton with hips, a spine and legs")
        self._size = {}
        pts = [self.W @ p for b in bones for p in (b.head_local, b.tail_local)]
        self.ground = min(p.z for p in pts)
        self.height = max(p.z for p in pts) - self.ground or 1.0
        self.bones = {}
        self._read()

    # ---- shape helpers
    def size(self, b):
        if b.name not in self._size:
            self._size[b.name] = 1 + sum(self.size(c) for c in b.children)
        return self._size[b.name]

    def chain(self, b):
        out = [b]
        while b.children:
            b = max(b.children, key=lambda c: (self.size(c), c.length))
            out.append(b)
        return out

    def end(self, b):
        return self.W @ self.chain(b)[-1].tail_local

    def span(self, b):
        """The lowest and highest point of b and everything below it (hands can hang below the hips)."""
        zs = [(self.W @ p).z for x in [b] + list(b.children_recursive) for p in (x.head_local, x.tail_local)]
        return min(zs), max(zs)

    def head(self, b):
        return self.W @ b.head_local

    def length(self, b):
        return (self.W @ b.tail_local - self.W @ b.head_local).length

    # ---- reading
    def _is_hips(self, b):
        if len(b.children) < 3:
            return False
        z = self.head(b).z
        spans = [self.span(c) for c in b.children]
        return (sum(lo < z - 0.25 * self.height for lo, _ in spans) >= 2
                and sum(hi > z + 0.1 * self.height for _, hi in spans) >= 1)

    def _read(self):
        bones = self.obj.data.bones
        found = [b for b in bones if self._is_hips(b)]
        if not found:
            raise RigError(f"couldn't find the hips of {self.obj.name}: no bone where two legs and a spine meet")
        named = [b for b in found if HIPS.search(b.name)]
        hips = (named or sorted(found, key=lambda b: len(b.parent_recursive)))[0]
        self.bones["hips"] = hips.name
        spine_root = max(hips.children, key=lambda c: self.span(c)[1])
        legs = sorted((c for c in hips.children if c != spine_root), key=lambda c: self.span(c)[0])[:2]

        # Spine: up the main line until a bone that two arms leave from.
        seq, b = [spine_root], spine_root
        while True:
            arms = self._arms(b)
            if len(arms) >= 2 or not b.children:
                break
            b = max(b.children, key=lambda c: (self.size(c), c.length))
            seq.append(b)
        chest = b
        if len(seq) > 1:
            self.bones["spine"] = seq[0].name
        self.bones["chest"] = chest.name
        arms = sorted(arms, key=lambda c: -self.size(c))[:2]
        rest = [c for c in chest.children if c not in arms]
        if rest:
            neck = max(rest, key=lambda c: self.end(c).z)
            nc = self.chain(neck)
            self.bones["neck"] = nc[0].name
            heads = [x for x in nc if HEAD.search(x.name) and not re.search(r"end|top|leaf", x.name, re.I)]
            self.bones["head"] = (heads[0] if heads else nc[min(1, len(nc) - 1)]).name

        left = self._left(legs, arms)
        for root in legs:
            self._limb(root, ("thigh", "shin", "foot", "toe"), "L" if root in left else "R", leg=True)
        for root in arms:
            self._limb(root, ("shoulder", "upper_arm", "forearm", "hand"), "L" if root in left else "R", leg=False)
        self.forward = self._forward()

    def _arms(self, b):
        """Children of b whose line ends well out to the side: arms."""
        h = self.head(b)
        out = []
        for c in b.children:
            e = self.end(c)
            if Vector((e.x - h.x, e.y - h.y)).length > 0.2 * self.height and abs(e.z - h.z) < 0.35 * self.height:
                out.append(c)
        return out

    def _left(self, legs, arms):
        """Which leg and arm roots are on the left. Names first; else the side the toes and up axis put on the left
        (a rig with no toes is taken to face -Y, glTF's and Blender's front)."""
        left = set()
        for pair in (legs, arms):
            if len(pair) < 2:
                continue
            s = [side_of(c.name) or side_of(self.chain(c)[1 if len(self.chain(c)) > 1 else 0].name) for c in pair]
            if sorted(x or "" for x in s) == ["L", "R"]:
                left.add(pair[s.index("L")])
                continue
            lv = UP.cross(self._toe_forward(legs) or Vector((0, -1, 0)))
            left.add(max(pair, key=lambda c: (self.end(c) - self.head(c.parent or c)).dot(lv)))
        return left

    def _toe_forward(self, legs):
        v = Vector((0, 0, 0))
        for root in legs:
            c = self.chain(root)
            if len(c) >= 3:
                d = self.W @ c[-1].tail_local - self.W @ c[2].head_local
                v += Vector((d.x, d.y, 0))
        return v.normalized() if v.length > 1e-6 else None

    def _limb(self, root, names, side, leg):
        c = self.chain(root)
        if leg:
            total = sum(self.length(b) for b in c)
            while len(c) > 3 and self.length(c[0]) < 0.12 * total and abs(self.head(c[0]).z - self.head(c[1]).z) < 0.05 * self.height:
                c.pop(0)  # a short hip bone before the thigh
            parts = dict(zip(names, c[:4])) if len(c) >= 4 else dict(zip(names[:3], c[:3]))
        else:
            hand = next((i for i, b in enumerate(c) if len(b.children) >= 3), len(c) - 1)
            c = c[:hand + 1]
            if len(c) >= 4:
                parts = dict(zip(names, [c[0]] + c[-3:]))
            elif len(c) == 3:
                parts = dict(zip(names[1:], c))
            else:
                return
        for part, b in parts.items():
            self.bones[f"{part}.{side}"] = b.name

    def _forward(self):
        if "thigh.L" in self.bones and "thigh.R" in self.bones:
            bl = self.obj.data.bones
            d = self.head(bl[self.bones["thigh.L"]]) - self.head(bl[self.bones["thigh.R"]])
            f = Vector((d.x, d.y, 0)).cross(UP)
            if f.length > 1e-6:
                return f.normalized()
        return Vector((0, -1, 0))

    # ---- poses
    def rest(self, part):
        b = self.obj.data.bones[self.bones[part]]
        m = self.W @ b.matrix_local
        return _rot(m), m.translation.copy(), (self.W.to_3x3() @ b.matrix_local.to_3x3()).col[1].normalized()

    def posed(self, part):
        pb = self.obj.pose.bones[self.bones[part]]
        m = self.W @ pb.matrix
        return _rot(m), m.translation.copy()


def _facing(src_fwd, tgt_fwd):
    a = math.atan2(tgt_fwd.y, tgt_fwd.x) - math.atan2(src_fwd.y, src_fwd.x)
    return Quaternion(UP, a)


def _order(arm):
    out, todo = [], [b for b in arm.data.bones if b.parent is None]
    while todo:
        b = todo.pop(0)
        out.append(b)
        todo.extend(b.children)
    return out


def retarget(src_obj, tgt_obj, frames, action_name="Motion", in_place=False, progress=None):
    """Keys tgt_obj's bones for each source frame in `frames` (keyed from frame 1). Returns the new action and the
    parts that moved. Bones the source has no match for keep their rest pose relative to their parent."""
    src, tgt = Rig(src_obj), Rig(tgt_obj)
    parts = [p for p in tgt.bones if p in src.bones]
    if "hips" not in parts or not any(p.startswith("thigh") for p in parts):
        raise RigError("the motion's skeleton and the character's skeleton have too little in common to retarget")
    F = _facing(src.forward, tgt.forward)
    s_rest, t_rest, C = {}, {}, {}
    for p in parts:
        sq, _, sd = src.rest(p)
        tq, _, td = tgt.rest(p)
        s_rest[p], t_rest[p] = F @ sq, tq
        C[p] = Quaternion() if p == "hips" else (F @ sd).rotation_difference(td)
    _, s_h0, _ = src.rest("hips")
    _, t_h0, _ = tgt.rest("hips")
    s_h0 = F @ s_h0
    k = (t_h0.z - tgt.ground) / max(s_h0.z - src.ground, 1e-6)

    Wt = tgt.W
    Wt_inv, Wt_rot_inv = Wt.inverted(), _rot(Wt).inverted()
    order = _order(tgt_obj)
    names = {tgt.bones[p]: p for p in parts}
    tgt_obj.animation_data_create()
    for pb in tgt_obj.pose.bones:
        pb.matrix_basis = Matrix()
        pb.rotation_mode = "QUATERNION"
    action = bpy.data.actions.new(action_name)
    tgt_obj.animation_data.action = action
    prev = {}
    scene = bpy.context.scene
    first = None
    for i, f in enumerate(frames):
        scene.frame_set(int(f))
        world = {}
        for p in parts:
            q, pos = src.posed(p)
            world[p] = (F @ q) @ s_rest[p].inverted() @ C[p].inverted() @ t_rest[p]
            if p == "hips":
                travel = (F @ pos) - s_h0
                if first is None:
                    first = travel.copy()
                if in_place:
                    travel.x, travel.y = first.x, first.y
                hips_pos = t_h0 + travel * k
        M = {}
        for b in order:
            rest_rel = b.parent.matrix_local.inverted() @ b.matrix_local if b.parent else b.matrix_local
            base = M[b.parent.name] @ rest_rel if b.parent else b.matrix_local
            p = names.get(b.name)
            if p is None:
                M[b.name] = base
                continue
            loc = Wt_inv @ hips_pos if p == "hips" else base.translation
            M[b.name] = Matrix.LocRotScale(loc, Wt_rot_inv @ world[p], None)
            parent_m = M[b.parent.name] if b.parent else Matrix()
            basis = rest_rel.inverted() @ parent_m.inverted() @ M[b.name]
            pb = tgt_obj.pose.bones[b.name]
            q = basis.to_quaternion()
            if b.name in prev and prev[b.name].dot(q) < 0:
                q.negate()  # the same rotation, kept continuous so the keys don't spin the long way round
            prev[b.name] = q
            pb.rotation_quaternion = q
            pb.keyframe_insert("rotation_quaternion", frame=i + 1)
            if p == "hips":
                pb.location = basis.translation
                pb.keyframe_insert("location", frame=i + 1)
        if progress:
            progress((i + 1) / len(frames))
    scene.frame_start, scene.frame_end = 1, len(frames)
    return action, parts
