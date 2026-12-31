"""A costume can pin the pose it is generated against.

The designer used to take its base pose from whatever sprite was on screen, and with
nothing selected, the newest file on disk - which made the outfit depend on browsing
history. A pinned pose is stored on the costume, outlives the session, and wins over
the on-screen selection.
"""

import importlib.util
import sys
import types
from pathlib import Path

import pytest
from PIL import Image

import utils


@pytest.fixture
def clothes(monkeypatch, tmp_path):
    monkeypatch.setattr(utils, "base_output_dir", lambda: str(tmp_path / "characters"))
    generator = types.ModuleType("_vnccs.nodes.character_generator")
    for name in ("_call_comfy_node", "_qi2_scale", "_resolution_scale_megapixels",
                 "_resolution_scale_value", "VNCCS_CharacterGenerator"):
        setattr(generator, name, lambda *a, **kw: pytest.fail("must not run generation"))
    generator.H3_FRAME_COUNT = 1
    generator.NATIVE_BACKGROUND_PROMPT = "transparent background"
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "torch", types.ModuleType("torch"))
        patch.setitem(sys.modules, generator.__name__, generator)
        spec = importlib.util.spec_from_file_location(
            "_vnccs.nodes._costume_reference_pose",
            Path(__file__).parents[1] / "nodes/clothes_designer.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def _sprites(tmp_path, poses=(1, 2, 3)):
    neutral = tmp_path / "characters" / "Alice" / "Sprites" / "Naked" / "Neutral"
    neutral.mkdir(parents=True)
    for pose in poses:
        Image.new("RGBA", (8, 8), (10 * pose, 0, 0, 255)).save(neutral / f"sprite_pose_{pose:04d}.png")
    for path in sorted(neutral.iterdir()):          # distinct mtimes: newest is the fallback
        import os
        os.utime(path, (1_600_000_000 + int(path.stem[-4:]), 1_600_000_000 + int(path.stem[-4:])))
    return neutral


def _data(pin=None, shown_pose=None, costume="Dress"):
    data = {"character": "Alice", "costume": costume, "costume_info": {"top": "silk"}}
    if pin is not None:
        data["costume_info"]["reference_pose"] = pin
    if shown_pose is not None:
        data["selected_preview_sprite"] = {"character": "Alice", "costume": costume, "pose_id": shown_pose}
    return data


def test_pinned_pose_is_the_reference(clothes, tmp_path):
    neutral = _sprites(tmp_path)
    path = clothes.ClothesDesigner.reference_sprite_path("Alice", _data(pin=2))
    assert path == str(neutral / "sprite_pose_0002.png")


def test_pin_beats_the_pose_on_screen(clothes, tmp_path):
    neutral = _sprites(tmp_path)
    path = clothes.ClothesDesigner.reference_sprite_path("Alice", _data(pin=2, shown_pose=3))
    assert path == str(neutral / "sprite_pose_0002.png"), "browsing must not re-base the costume"


def test_without_a_pin_the_shown_pose_is_used(clothes, tmp_path):
    neutral = _sprites(tmp_path)
    path = clothes.ClothesDesigner.reference_sprite_path("Alice", _data(shown_pose=3))
    assert path == str(neutral / "sprite_pose_0003.png")


def test_a_pin_with_no_sprite_falls_back_instead_of_failing(clothes, tmp_path):
    neutral = _sprites(tmp_path)
    path = clothes.ClothesDesigner.reference_sprite_path("Alice", _data(pin=9, shown_pose=2))
    assert path == str(neutral / "sprite_pose_0002.png")


def test_pinned_reference_pose_ignores_junk(clothes):
    for junk in (0, -1, True, "3", 3.5):
        assert clothes.ClothesDesigner.pinned_reference_pose({"costume_info": {"reference_pose": junk}}) is None
    assert clothes.ClothesDesigner.pinned_reference_pose({"costume_info": {"reference_pose": 4}}) == 4
    assert clothes.ClothesDesigner.pinned_reference_pose({}) is None
    assert clothes.ClothesDesigner.pinned_reference_pose(None) is None


def test_costume_field_accepts_a_pose_number_or_null():
    assert utils.validate_costume_info({"reference_pose": 3})["reference_pose"] == 3
    assert utils.validate_costume_info({"reference_pose": None})["reference_pose"] is None
    assert "reference_pose" not in utils.validate_costume_info({"top": "silk"})


@pytest.mark.parametrize("bad", [0, -2, True, "3", 2.5, [1]])
def test_costume_field_rejects_junk(bad):
    with pytest.raises(ValueError, match="reference_pose"):
        utils.validate_costume_info({"reference_pose": bad})
