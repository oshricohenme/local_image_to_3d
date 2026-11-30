"""Kimodo launcher (nv-tlabs/kimodo, Kimodo-SOMA-RP-v1.2): text → motion on NVIDIA's SOMA skeleton.

Mirrors kimodo/scripts/generate.py (kimodo_gen), which picks CUDA or the CPU, with the model on MPS instead:
- the text encoder (LLM2Vec on Llama 3 8B Instruct, about 16 GB in bf16) loads locally, never from Kimodo's
  default text-encoder server at 127.0.0.1:9550;
- the motion is saved as BVH the way generate.py's --bvh does, then files/preview.py (Blender, in its own
  process: bpy wants the main thread) turns it into an animated stick-figure GLB for Lift's viewer.

Outputs: [motion.bvh, preview.glb]. The BVH comes first, so a chain into Retarget gets the motion.
"""
import os
import subprocess
import sys

os.environ["TEXT_ENCODER_MODE"] = "local"
os.environ.setdefault("LOCAL_CACHE", "true")  # load weights from the cache Lift downloaded to, without asking the Hub first
os.environ.setdefault("TEXT_ENCODER_DEVICE", "mps")
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

import kimodo  # noqa: E402,F401  (the install check imports this file: these prove the install works)
import motion_correction._motion_correction  # noqa: E402,F401  (built in prepare)
import torch  # noqa: E402

FILES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "files")
MODEL = "Kimodo-SOMA-RP-v1.2"


def load(ctx):
    from kimodo import load_model

    print("[Stage] Loading Kimodo and its text encoder (Llama 3 8B, about 16 GB)", flush=True)
    # Kimodo keeps its normalisation stats and rest skeleton in float64, which MPS can't hold: build it on the CPU,
    # make those float32, then move it. (The text encoder isn't a submodule; TEXT_ENCODER_DEVICE already put it on MPS.)
    model = load_model(MODEL, device="cpu", default_family="Kimodo")
    for mod in model.modules():
        for name, buf in mod._buffers.items():
            if buf is not None and buf.dtype == torch.float64:
                mod._buffers[name] = buf.float()
    model.to("mps")
    model.device = "mps"
    return model


def run(model, job):
    from kimodo.exports.bvh import save_motion_bvh
    from kimodo.scripts.generate import get_texts_and_num_frames_from_prompt
    from kimodo.skeleton import SOMASkeleton30, global_rots_to_local_rots
    from kimodo.tools import seed_everything

    s = job.settings
    prompt = job.inputs["prompt"].strip()
    if not prompt:
        raise ValueError("Describe the motion, e.g. \"A person walks forward slowly.\"")
    texts, num_frames = get_texts_and_num_frames_from_prompt(prompt, str(s["duration"]), model.fps)
    seed_everything(s["seed"])
    # Upstream's default is separated guidance at [2.0, 2.0] (text, constraints); Lift has no constraints yet.
    g = float(s["text_guidance"])
    cfg = {"cfg_type": "nocfg"} if g == 0 else {"cfg_type": "separated", "cfg_weight": [g, 2.0]}
    print(f"[Stage] Making the motion ({', '.join(texts)})", flush=True)
    out = model(texts, num_frames, constraint_lst=[], num_denoising_steps=s["steps"], num_samples=1, multi_prompt=True,
                num_transition_frames=s["transition_frames"], post_processing=s["clean_up_feet"], return_numpy=True, **cfg)

    print("[Stage] Saving the motion", flush=True)
    skeleton = model.skeleton
    if isinstance(skeleton, SOMASkeleton30):
        skeleton = skeleton.somaskel77  # the model already gives its output on the 77-joint skeleton
    skeleton = skeleton.to("cpu")
    joints = torch.from_numpy(out["posed_joints"][0])
    local = global_rots_to_local_rots(torch.from_numpy(out["global_rot_mats"][0]), skeleton)
    bvh = os.path.join(job.out_dir, "motion.bvh")
    save_motion_bvh(bvh, local, joints[:, skeleton.root_idx, :], skeleton=skeleton, fps=model.fps,
                    standard_tpose=s["standard_tpose"])

    print("[Stage] Making the preview", flush=True)
    glb = os.path.join(job.out_dir, "preview.glb")
    subprocess.run([sys.executable, os.path.join(FILES, "preview.py"), bvh, glb], check=True)
    return [bvh, glb]
