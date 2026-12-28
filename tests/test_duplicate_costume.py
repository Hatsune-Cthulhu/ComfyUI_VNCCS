"""Duplicating a costume copies its settings, generated images and preview.

The copy has to be a *usable* costume - same prompts, seed and settings, same sprites,
a thumbnail already in place - without touching the source.
"""

import json

import pytest

import utils


def _seed_character(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "base_output_dir", lambda: str(tmp_path / "characters"))
    root = tmp_path / "characters" / "Alice"
    (root / "Sprites" / "Dress" / "neutral").mkdir(parents=True)
    (root / "Sprites" / "Dress" / "neutral" / "sprite_pose_0001.png").write_bytes(b"png")
    (root / "Sheets" / "Dress" / "neutral").mkdir(parents=True)
    (root / "Sheets" / "Dress" / "neutral" / "sheet.png").write_bytes(b"png")
    (root / "cache").mkdir()
    (root / "cache" / "preview_Dress.png").write_bytes(b"png")
    (root / "cache" / "preview_info_Dress.json").write_text("{}")
    (root / "Alice_config.json").write_text(json.dumps({
        "character_info": {"name": "Alice"},
        "costumes": {"Dress": {"prompt": "red silk dress", "seed": 42, "top": "silk"}},
        "costume_ids": {"Dress": "source-id"},
    }))
    return root


def test_duplicate_copies_settings_sprites_and_ids(tmp_path, monkeypatch):
    root = _seed_character(tmp_path, monkeypatch)

    result = utils.duplicate_costume("Alice", "Dress", "Dress Blue")

    assert result["source"] == "Dress"
    assert result["costume"] == "Dress Blue"
    assert (root / "Sprites" / "Dress Blue" / "neutral" / "sprite_pose_0001.png").read_bytes() == b"png"
    assert (root / "Sheets" / "Dress Blue" / "neutral" / "sheet.png").exists()

    config = json.loads((root / "Alice_config.json").read_text())
    assert config["costumes"]["Dress Blue"] == {"prompt": "red silk dress", "seed": 42, "top": "silk"}
    assert config["costume_ids"]["Dress Blue"] == result["costume_id"]
    assert config["costume_ids"]["Dress Blue"] != "source-id"
    assert config["costumes"]["Dress"] == {"prompt": "red silk dress", "seed": 42, "top": "silk"}
    assert config["costume_ids"]["Dress"] == "source-id"


def test_duplicate_copies_the_preview_cache(tmp_path, monkeypatch):
    root = _seed_character(tmp_path, monkeypatch)

    utils.duplicate_costume("Alice", "Dress", "Gown")

    cache = {path.name for path in (root / "cache").iterdir()}
    assert "preview_Gown.png" in cache
    assert "preview_info_Gown.json" in cache
    assert "preview_Dress.png" in cache, "source preview must survive"


def test_duplicate_rejects_taken_and_reserved_names(tmp_path, monkeypatch):
    _seed_character(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        utils.duplicate_costume("Alice", "Dress", "Dress")
    with pytest.raises(ValueError):
        utils.duplicate_costume("Alice", "Dress", "Naked")


def test_duplicate_reports_a_missing_source(tmp_path, monkeypatch):
    _seed_character(tmp_path, monkeypatch)
    with pytest.raises(FileNotFoundError):
        utils.duplicate_costume("Alice", "Tuxedo", "Tuxedo 2")


def test_duplicate_cleans_up_when_saving_fails(tmp_path, monkeypatch):
    root = _seed_character(tmp_path, monkeypatch)
    monkeypatch.setattr(utils, "save_config", lambda name, data: "")

    with pytest.raises(OSError):
        utils.duplicate_costume("Alice", "Dress", "Doomed")

    assert not (root / "Sprites" / "Doomed").exists(), "half-copied sprites must be removed"
    assert not (root / "Sheets" / "Doomed").exists()
