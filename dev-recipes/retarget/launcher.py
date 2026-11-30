"""Retarget launcher: puts a motion onto a rigged character, in Blender (bpy; no upstream repo).

Tasks:
- retarget: a motion (BVH from Kimodo, or an FBX or GLB clip, such as an Unreal mannequin clip exported from
  Unreal Engine) and a rigged character (from UniRig or anywhere) → the character animated, as GLB or FBX.
- clip: a rigged character and one clip from Quaternius' Universal Animation Library 1 or 2 (CC0), which this
  recipe's prepare step downloads into clips/ next to repo/.

Each job runs files/retarget_job.py in its own Python: bpy wants the main thread, and the worker's jobs run on
another. The work itself is in files/retarget_core.py.
"""
import importlib.util
import json
import os
import subprocess
import sys

if importlib.util.find_spec("bpy") is None:  # the install check imports this file
    raise ImportError("bpy is missing; reinstall Retarget")

FILES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "files")
CLIPS = os.path.join(os.path.dirname(os.getcwd()), "clips")  # lift_worker runs in models/<id>/repo


def load(ctx):
    return {}


def run(state, job):
    spec = os.path.join(job.out_dir, ".retarget.json")
    with open(spec, "w") as f:
        json.dump({"task": job.task, "inputs": job.inputs, "settings": job.settings, "out_dir": job.out_dir, "clips": CLIPS}, f)
    proc = subprocess.Popen([sys.executable, os.path.join(FILES, "retarget_job.py"), spec], cwd=FILES,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    output, said = None, None
    for line in proc.stdout:
        sys.stdout.write(line)
        if line.startswith("output: "):
            output = line[len("output: "):].strip()
        elif line.startswith("RigError: "):
            said = line[len("RigError: "):].strip()
    code = proc.wait()
    os.remove(spec)
    if said:
        raise RuntimeError(f"Retarget couldn't use these files: {said}")
    if code != 0 or not output:
        raise RuntimeError(f"Blender stopped with code {code} before saving the animated character; see the job log")
    return [output]
