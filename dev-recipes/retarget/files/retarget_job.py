"""Runs one retarget job in Blender's main thread (bpy isn't safe on the worker's job thread).

argv: a JSON file with task, inputs, settings, out_dir and clips (the libraries' folder). Prints [Stage] lines and
"Retargeting: N%|" progress, and the output path last as "output: <path>".
"""
import json
import os
import sys

import bpy
from retarget_core import RigError, retarget

LIBRARIES = {  # the setting's prefix → the file whose skeleton uses Unreal mannequin names
    "UAL1": os.path.join("ual1", "Animation Library[Standard]", "Unreal Engine", "AL_Standard.fbx"),
    "UAL2": os.path.join("ual2", "Universal Animation Library 2 [Standard]", "Unreal-Godot", "UAL2_Standard.glb"),
}


def main(spec):
    s = spec["settings"]
    task, inputs, out_dir = spec["task"], spec["inputs"], spec["out_dir"]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if task == "clip":
        library, _, clip = s["clip"].partition("/")
        motion_path = os.path.join(spec["clips"], LIBRARIES[library])
        character_path = inputs["character"]
    else:
        library, clip = None, s["clip"].strip()
        motion_path, character_path = inputs["motion"], inputs["character"]

    stage("Reading the character")
    character, _ = load_file(character_path, "character")
    stage("Reading the motion")
    source, source_objects = load_file(motion_path, "motion")
    action = pick_action(source, clip)
    start, end = (int(round(x)) for x in action.frame_range)
    print(f"motion: {action.name}, frames {start}–{end} at {bpy.context.scene.render.fps} fps", flush=True)

    stage("Moving the motion onto the character")
    name = clip or os.path.splitext(os.path.basename(motion_path))[0]
    _, parts = retarget(source, character, range(start, end + 1), action_name=name.split("|")[-1],
                        in_place=s["in_place"], progress=Progress())
    print(f"matched parts: {', '.join(sorted(parts))}", flush=True)

    for o in source_objects:
        bpy.data.objects.remove(o, do_unlink=True)
    for a in list(bpy.data.actions):
        if a is not character.animation_data.action:
            bpy.data.actions.remove(a)

    stage("Saving")
    out = os.path.join(out_dir, f"animated.{s['format']}")
    save(character, out, s["format"])
    print(f"output: {out}", flush=True)


def stage(name):
    print(f"[Stage] {name}", flush=True)


class Progress:
    def __init__(self):
        self.pct = -1

    def __call__(self, fraction):
        pct = int(fraction * 100)
        if pct != self.pct:
            self.pct = pct
            print(f"Retargeting: {pct}%|", flush=True)


def load_file(path, role):
    before = set(bpy.data.objects)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".bvh":
        bpy.ops.import_anim.bvh(filepath=path, update_scene_fps=True, update_scene_duration=True)
    elif ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    else:
        raise RigError(f"the {role} must be a BVH, FBX or GLB file, not {ext or 'a file with no extension'}")
    new = [o for o in bpy.data.objects if o not in before]
    arms = [o for o in new if o.type == "ARMATURE"]
    if not arms:
        raise RigError(f"the {role} file has no skeleton")
    return max(arms, key=lambda a: len(a.data.bones)), new


def pick_action(arm, clip):
    """The clip named `clip` (an FBX names it Rig|Rig|Walk_Loop, a GLB Walk_Loop), or the armature's own when it has one."""
    actions = [a for a in bpy.data.actions if a.fcurves or getattr(a, "layers", None)]
    if clip:
        match = [a for a in actions if a.name == clip or a.name.split("|")[-1] == clip]
        if not match:
            names = ", ".join(sorted(a.name.split("|")[-1] for a in actions)[:60])
            raise RigError(f"the motion file has no clip named {clip!r}. It has: {names}")
        action = match[0]
    elif arm.animation_data and arm.animation_data.action:
        action = arm.animation_data.action
    elif actions:
        action = actions[0]
    else:
        raise RigError("the motion file has no animation")
    arm.animation_data_create()
    arm.animation_data.action = action
    if getattr(action, "slots", None):  # Blender 4.4+: an action animates nothing until one of its slots is chosen
        arm.animation_data.action_slot = action.slots[0]
    return action


def save(character, path, fmt):
    bpy.ops.object.select_all(action="DESELECT")
    for o in [character] + list(character.children_recursive):
        o.select_set(True)
    if fmt == "fbx":
        bpy.ops.export_scene.fbx(filepath=path, use_selection=True, add_leaf_bones=False, bake_anim=True,
                                 bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False)
    else:
        bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_animations=True,
                                  export_animation_mode="ACTIVE_ACTIONS")
    if not os.path.isfile(path):
        raise RuntimeError(f"Blender finished without writing {os.path.basename(path)}")


if __name__ == "__main__":
    with open(sys.argv[1]) as f:
        try:
            main(json.load(f))
        except RigError as e:
            print(f"RigError: {e}", flush=True)
            sys.exit(2)
