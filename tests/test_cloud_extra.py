"""The cloud queue's Extra step (Bench R, replic-cloud): it comes after P1 and P4 for every queued model, and the trial
counts it expects are the ones the preset really plans."""
import collections
import importlib.util
from pathlib import Path

from arena.config import load_config
from arena.replic import runner

ROOT = Path(__file__).resolve().parents[1]


def _cloud_queue():
    spec = importlib.util.spec_from_file_location("cloud_queue", ROOT / "scripts" / "cloud_queue.py")
    cq = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cq)
    return cq


def test_extra_comes_last_for_every_queued_model():
    cq = _cloud_queue()
    assert [name for name, _, _ in cq.STEPS] == ["P2", "P3", "P1 + P4", "Extra"]
    assert cq.STEPS[-1] == ("Extra", ("RM", "RP", "RZ"), "replic-cloud")
    assert cq.STEP_KEYS["EXTRA"] == cq.STEPS[-1]


def test_extra_expects_the_trials_its_preset_plans_for_every_model():
    cq = _cloud_queue()
    preset = load_config()["presets"]["replic-cloud"]
    assert set(preset["bench"]["models"]) == set(cq.MODELS)
    for module in ("RM", "RP", "RZ"):
        per_model = collections.Counter(spec["model"] for spec in runner.plan(module, preset, int(cq.SEED)))
        assert set(per_model) == set(cq.MODELS), module
        assert set(per_model.values()) == {cq.PLANNED[module]}, module
