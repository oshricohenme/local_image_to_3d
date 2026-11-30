"""Retarget: the launcher (fake Blender job) and the core on procedural rigs (real bpy, skipped without it)."""
import importlib.util
import math
import os
import sys

import pytest

from conftest import RECIPES, FakeJob, defaults

FAKE_JOB = """import json, sys
spec = json.load(open(sys.argv[1]))
print("[Stage] Reading the character", flush=True)
mode = spec["settings"].get("clip")
if mode == "rig-error":
    print("RigError: couldn't find the hips of Armature", flush=True); sys.exit(2)
if mode == "crash":
    sys.exit(-11)
out = spec["out_dir"] + "/animated." + spec["settings"]["format"]
open(out, "w").write(json.dumps(spec))
print("Retargeting: 100%|", flush=True)
print("output: " + out, flush=True)
"""


@pytest.fixture
def retarget(launcher, tmp_path, monkeypatch):
    repo = tmp_path / "models" / "retarget" / "repo"
    repo.mkdir(parents=True)
    monkeypatch.chdir(repo)
    monkeypatch.setitem(sys.modules, "bpy", type(sys)("bpy"))  # the launcher only checks that bpy is installed
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: object())
    mod = launcher("retarget", {})
    files = tmp_path / "files"
    files.mkdir()
    (files / "retarget_job.py").write_text(FAKE_JOB)
    monkeypatch.setattr(mod, "FILES", str(files))
    return mod


def job(tmp_path, task="retarget", **changes):
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    inputs = {"character": "/in/rigged.glb"} | ({"motion": "/in/motion.bvh"} if task == "retarget" else {})
    return FakeJob(task, inputs, {**defaults("retarget", task), **changes}, out)


def test_the_job_gets_inputs_settings_and_the_clips_folder(retarget, tmp_path):
    import json

    j = job(tmp_path, "clip", format="fbx")
    [out] = retarget.run({}, j)
    assert out.endswith("animated.fbx")
    spec = json.loads(open(out).read())
    assert spec["task"] == "clip" and spec["settings"]["clip"] == "UAL1/Idle_Loop"
    assert spec["inputs"] == {"character": "/in/rigged.glb"}
    assert spec["clips"] == str(tmp_path / "models" / "retarget" / "clips")  # next to repo/, where prepare unpacks them
    assert not os.path.exists(tmp_path / "out" / ".retarget.json")


def test_a_rig_it_cant_read_says_why(retarget, tmp_path):
    with pytest.raises(RuntimeError, match="couldn't find the hips of Armature"):
        retarget.run({}, job(tmp_path, clip="rig-error"))


def test_a_crash_before_saving_is_an_error(retarget, tmp_path):
    with pytest.raises(RuntimeError, match="Blender stopped"):
        retarget.run({}, job(tmp_path, clip="crash"))


def test_every_clip_option_names_a_library():
    import yaml

    data = yaml.safe_load((RECIPES / "retarget" / "recipe.yaml").read_text())
    clip = next(s for t in data["tasks"] if t["id"] == "clip" for s in t["settings"] if s["key"] == "clip")
    assert len(clip["options"]) == 86 and clip["default"] in clip["options"]
    assert {o.split("/")[0] for o in clip["options"]} == {"UAL1", "UAL2"}


# ---- the core, with real Blender ------------------------------------------------------------------------------

bpy = pytest.importorskip("bpy") if importlib.util.find_spec("bpy") else None
needs_bpy = pytest.mark.skipif(bpy is None, reason="bpy is not installed (pip install bpy==4.5.17 to run these)")

def _human():
    """A humanoid's bones: (name, parent, head, tail) in metres, facing -Y, in T-pose, named like Unreal's mannequin."""
    bones = [
        ("pelvis", None, (0, 0, 1.0), (0, 0, 1.1)),
        ("spine_01", "pelvis", (0, 0, 1.1), (0, 0, 1.3)),
        ("spine_02", "spine_01", (0, 0, 1.3), (0, 0, 1.45)),
        ("neck_01", "spine_02", (0, 0, 1.45), (0, 0, 1.55)),
        ("head", "neck_01", (0, 0, 1.55), (0, 0, 1.75)),
    ]
    for s, x in (("_l", 1), ("_r", -1)):
        bones += [
            ("clavicle" + s, "spine_02", (0.03 * x, 0, 1.42), (0.15 * x, 0, 1.42)),
            ("upperarm" + s, "clavicle" + s, (0.15 * x, 0, 1.42), (0.45 * x, 0, 1.42)),
            ("lowerarm" + s, "upperarm" + s, (0.45 * x, 0, 1.42), (0.7 * x, 0, 1.42)),
            ("hand" + s, "lowerarm" + s, (0.7 * x, 0, 1.42), (0.78 * x, 0, 1.42)),
            *[(f"finger{i}{s}", "hand" + s, (0.78 * x, 0.02 * (i - 1), 1.42), (0.85 * x, 0.02 * (i - 1), 1.42)) for i in range(3)],
            ("thigh" + s, "pelvis", (0.1 * x, 0, 1.0), (0.1 * x, 0, 0.55)),
            ("calf" + s, "thigh" + s, (0.1 * x, 0, 0.55), (0.1 * x, 0, 0.1)),
            ("foot" + s, "calf" + s, (0.1 * x, 0, 0.1), (0.1 * x, -0.12, 0.02)),
            ("ball" + s, "foot" + s, (0.1 * x, -0.12, 0.02), (0.1 * x, -0.2, 0.0)),
        ]
    return bones


HUMAN = _human()


def _rig(name, bones, rename=False, a_pose=False):
    from mathutils import Matrix, Vector

    data = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    made = {}
    for i, (n, parent, head, tail) in enumerate(bones):
        head, tail = Vector(head), Vector(tail)
        if a_pose and ("arm" in n or "hand" in n or "finger" in n):
            # lower the arms 45 degrees about the shoulder
            sx = 0.15 if head.x > 0 else -0.15
            pivot = Vector((sx, 0, 1.42))
            rot = Matrix.Rotation(math.radians(45 if head.x > 0 else -45), 3, "Y")
            head, tail = pivot + rot @ (head - pivot), pivot + rot @ (tail - pivot)
        e = data.edit_bones.new(f"bone_{i}" if rename else n)
        e.head, e.tail = head, tail
        if parent:
            e.parent = made[parent]
        made[n] = e
    bpy.ops.object.mode_set(mode="OBJECT")
    return obj


def _dir(obj, bone):
    """The bone's direction in the world, as posed."""
    from mathutils import Vector

    m = obj.matrix_world @ obj.pose.bones[bone].matrix
    return (m.to_3x3() @ Vector((0, 1, 0))).normalized()


@needs_bpy
def test_motion_moves_onto_a_numbered_a_posed_rig_facing_the_other_way():
    from mathutils import Euler, Quaternion

    sys.path.insert(0, str(RECIPES / "retarget" / "files"))
    from retarget_core import Rig, retarget

    bpy.ops.wm.read_factory_settings(use_empty=True)
    src = _rig("Source", HUMAN)
    tgt = _rig("Target", HUMAN, rename=True, a_pose=True)
    tgt.rotation_euler = Euler((0, 0, math.pi))  # faces +Y
    tgt.scale = (0.01, 0.01, 0.01)               # an FBX in centimetres
    bpy.context.view_layer.update()

    # Read by shape: the numbered rig's parts land on the same bones as the named one's.
    names = [n for n, *_ in HUMAN]
    rs, rt = Rig(src), Rig(tgt)
    assert {p: names[int(b.split("_")[1])] for p, b in rt.bones.items()} == rs.bones
    assert rs.bones["upper_arm.L"] == "upperarm_l" and rs.bones["toe.R"] == "ball_r"

    # Source motion: raise the left arm forward, bend the right knee, walk 1 m forward over 10 frames.
    src.animation_data_create()
    for f in (1, 10):
        t = (f - 1) / 9
        src.pose.bones["upperarm_l"].rotation_mode = "XYZ"
        src.pose.bones["upperarm_l"].rotation_euler = (0, 0, math.radians(90 * t))
        src.pose.bones["calf_r"].rotation_mode = "XYZ"
        src.pose.bones["calf_r"].rotation_euler = (math.radians(-60 * t), 0, 0)
        src.pose.bones["pelvis"].location = (0, 0, 1.0 * t)  # along the pelvis bone's local Z: horizontal
        for pb in ("upperarm_l", "calf_r", "pelvis"):
            src.pose.bones[pb].keyframe_insert("rotation_euler" if pb != "pelvis" else "location", frame=f)

    retarget(src, tgt, range(1, 11))
    F = Quaternion((0, 0, 1), math.pi)  # source facing → target facing
    for f in (1, 5, 10):
        bpy.context.scene.frame_set(f)
        for part in ("upper_arm.L", "forearm.L", "shin.R", "thigh.L", "chest", "head"):
            ds = F @ _dir(src, rs.bones[part])
            dt = _dir(tgt, rt.bones[part])
            assert math.degrees(ds.angle(dt)) < 2.0, (f, part)
    # the hips travel as far, relative to hip height (both rigs are the same size, the target scaled by 0.01)
    bpy.context.scene.frame_set(1)
    h1 = (tgt.matrix_world @ tgt.pose.bones[rt.bones["hips"]].matrix).translation.copy()
    bpy.context.scene.frame_set(10)
    h10 = (tgt.matrix_world @ tgt.pose.bones[rt.bones["hips"]].matrix).translation.copy()
    s1 = F @ (src.matrix_world @ src.pose.bones["pelvis"].matrix).translation
    bpy.context.scene.frame_set(1)
    s0 = F @ (src.matrix_world @ src.pose.bones["pelvis"].matrix).translation
    assert (s1 - s0).length > 0.5 and ((h10 - h1) - (s1 - s0) * 0.01).length < 1e-3
