"""Kimodo launcher against fake kimodo/torch modules: settings reach the model, the BVH comes first, the preview second."""
import subprocess

import numpy as np
import pytest

from conftest import FakeJob, defaults, module


class FakeModel:
    fps = 30

    def __init__(self, device):
        self.calls, self.device = [], device
        self.skeleton = FakeSkeleton()

    def modules(self):
        return []

    def to(self, device):
        self.moved = device

    def __call__(self, texts, num_frames, **kw):
        self.calls.append((texts, num_frames, kw))
        t = sum(num_frames)
        return {"posed_joints": np.zeros((1, t, 77, 3)), "global_rot_mats": np.zeros((1, t, 77, 3, 3))}


class FakeSkeleton:
    root_idx = 0

    def to(self, device):
        self.device = device
        return self


@pytest.fixture
def kimodo(launcher, monkeypatch):
    saved, seeds = [], []

    def save_motion_bvh(path, local, root, skeleton, fps, standard_tpose):
        saved.append((path, fps, standard_tpose))
        open(path, "w").write("HIERARCHY")

    def texts_and_frames(prompt, duration, fps):  # upstream's: one entry per sentence
        texts = [t.strip() + "." for t in prompt.split(".") if t.strip()]
        return texts, [int(float(duration) * fps)] * len(texts)

    fakes = {
        "kimodo": module("kimodo", load_model=lambda name, device, default_family: FakeModel(device)),
        "kimodo.exports": module("kimodo.exports"),
        "kimodo.exports.bvh": module("kimodo.exports.bvh", save_motion_bvh=save_motion_bvh),
        "kimodo.scripts": module("kimodo.scripts"),
        "kimodo.scripts.generate": module("kimodo.scripts.generate", get_texts_and_num_frames_from_prompt=texts_and_frames),
        "kimodo.skeleton": module("kimodo.skeleton", SOMASkeleton30=type("SOMASkeleton30", (), {}),
                                  global_rots_to_local_rots=lambda rots, skeleton: rots),
        "kimodo.tools": module("kimodo.tools", seed_everything=seeds.append),
        "motion_correction": module("motion_correction"),
        "motion_correction._motion_correction": module("motion_correction._motion_correction"),
        "torch": module("torch", from_numpy=lambda a: a, float64="float64"),
    }
    previews = []

    def run(cmd, check):
        previews.append(cmd)
        open(cmd[-1], "w").write("glTF")

    monkeypatch.setattr(subprocess, "run", run)
    mod = launcher("kimodo", fakes)
    mod.saved, mod.seeds, mod.previews = saved, seeds, previews
    return mod


def job(tmp_path, prompt, **changes):
    return FakeJob("text_to_motion", {"prompt": prompt}, {**defaults("kimodo", "text_to_motion"), **changes}, tmp_path)


def test_defaults_match_upstream_and_the_bvh_comes_first(kimodo, tmp_path):
    model = kimodo.load({})
    assert model.moved == "mps" and model.device == "mps"  # built on the CPU (float64 stats), then moved
    out = kimodo.run(model, job(tmp_path, "A zombie shuffles forward. It turns around."))
    assert [p.rsplit("/", 1)[1] for p in out] == ["motion.bvh", "preview.glb"]  # chains into Retarget take the BVH
    texts, frames, kw = model.calls[0]
    assert texts == ["A zombie shuffles forward.", "It turns around."] and frames == [150, 150]
    assert kw["num_denoising_steps"] == 100 and kw["num_transition_frames"] == 5 and kw["post_processing"] is True
    assert kw["cfg_type"] == "separated" and kw["cfg_weight"] == [2.0, 2.0]  # generate.py's default
    assert kimodo.seeds == [1] and kimodo.saved[0][1:] == (30, True)  # a standing rest pose, for Retarget
    assert kimodo.previews[0][-2:] == out


def test_guidance_zero_turns_it_off(kimodo, tmp_path):
    model = kimodo.load({})
    kimodo.run(model, job(tmp_path, "walk", text_guidance=0, clean_up_feet=False))
    kw = model.calls[0][2]
    assert kw["cfg_type"] == "nocfg" and "cfg_weight" not in kw and kw["post_processing"] is False


def test_an_empty_prompt_is_refused(kimodo, tmp_path):
    with pytest.raises(ValueError, match="Describe the motion"):
        kimodo.run(kimodo.load({}), job(tmp_path, "   "))


def test_the_text_encoder_runs_here_not_on_a_server(kimodo):
    import os

    assert os.environ["TEXT_ENCODER_MODE"] == "local"
