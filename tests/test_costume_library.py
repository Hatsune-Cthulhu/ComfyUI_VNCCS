"""Shared costume definitions: storage, resolution and graceful degradation.

A library entry is a standalone costume definition that characters reference by id.
The definition is the single source of truth for a linked costume, and a missing
entry must not stop a character from opening.
"""

import base64
import io
import json

import pytest
from PIL import Image

import utils
from nodes import costume_library


def image_b64(size=(64, 64), colour=(200, 30, 30, 255), fmt="PNG"):
    buffer = io.BytesIO()
    Image.new("RGBA", size, colour).save(buffer, format=fmt)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path / "CostumeLibrary"
    (root / "local").mkdir(parents=True)
    monkeypatch.setattr(costume_library, "ROOT", root)
    return root


@pytest.fixture
def character(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "base_output_dir", lambda: str(tmp_path / "characters"))
    root = tmp_path / "characters" / "Alice"
    root.mkdir(parents=True)
    (root / "Alice_config.json").write_text(json.dumps({
        "character_info": {"name": "Alice"},
        "costumes": {},
        "costume_ids": {},
    }))
    return root


def write_costume(character_root, name, info):
    config = json.loads((character_root / "Alice_config.json").read_text())
    config["costumes"][name] = info
    config["costume_ids"][name] = "id-" + name
    (character_root / "Alice_config.json").write_text(json.dumps(config))


def test_save_list_load_roundtrip(library):
    record = costume_library.save_entry({
        "name": "Skirt", "description": "purple holographic",
        "costume": {"prompt": "purple skirt", "seed": 7},
    })
    assert (library / "local" / f"{record['id']}.json").is_file(), "filename is the id"
    assert [entry["name"] for entry in costume_library.list_entries()] == ["Skirt"]
    assert costume_library.load_entry(record["id"])["costume"]["prompt"] == "purple skirt"


def test_preview_is_stored_as_base64_webp(library):
    record = costume_library.save_entry({
        "name": "Skirt", "costume": {"prompt": "x"}, "preview": image_b64(),
    })
    assert costume_library.list_entries()[0]["has_preview"] is True
    raw = costume_library.preview_bytes_for(record["id"])
    with Image.open(io.BytesIO(raw)) as image:
        assert image.format == "WEBP"
        assert max(image.size) <= 360, "thumbnailed like the pose library"


def test_garbage_preview_is_rejected(library):
    with pytest.raises(ValueError):
        costume_library.save_entry({"name": "Skirt", "costume": {}, "preview": "not-an-image"})


def test_delete_removes_the_entry(library):
    record = costume_library.save_entry({"name": "Skirt", "costume": {}})
    costume_library.delete_entry(record["id"])
    assert costume_library.list_entries() == []
    with pytest.raises(FileNotFoundError):
        costume_library.load_entry(record["id"])


def test_resolve_is_empty_when_the_entry_is_missing(library):
    assert costume_library.resolve("0" * 32) == {}, "missing entry degrades, never raises"


def test_character_inherits_the_library_definition(library, character):
    record = costume_library.save_entry({
        "name": "Skirt", "costume": {"prompt": "purple skirt", "seed": 7},
    })
    write_costume(character, "Skirt", {"library_id": record["id"], "prompt": "stale copy"})

    info = utils.load_costume_info("Alice", "Skirt")

    assert info["prompt"] == "purple skirt", "library wins over the character's stale copy"
    assert info["seed"] == 7
    assert info["library_id"] == record["id"], "the link survives for the UI"


def test_character_falls_back_to_local_fields_without_the_entry(library, character):
    write_costume(character, "Skirt", {"library_id": "1" * 32, "prompt": "local fallback"})

    info = utils.load_costume_info("Alice", "Skirt")

    assert info["prompt"] == "local fallback", "an unpulled library must not break the character"


def test_local_costume_is_untouched(library, character):
    write_costume(character, "Plain", {"prompt": "no library"})
    assert utils.load_costume_info("Alice", "Plain")["prompt"] == "no library"


# --- linking, write-through, detach and deletion -----------------------------


def make_character(parent, name="Bob"):
    root = parent / name
    root.mkdir()
    (root / f"{name}_config.json").write_text(json.dumps(
        {"character_info": {"name": name}, "costumes": {}, "costume_ids": {}}))
    return root


def test_publish_links_the_source_character_and_stores_a_preview(library, character):
    utils.save_costume_info("Alice", "Skirt", {"prompt": "purple skirt", "seed": 7})
    cache = character / "cache"
    cache.mkdir(exist_ok=True)
    (cache / "preview_Skirt.png").write_bytes(base64.b64decode(image_b64()))

    record = costume_library.publish_from_character("Alice", "Skirt")

    assert record["preview"], "preview taken from the cached costume preview"
    assert costume_library.load_entry(record["id"])["costume"]["prompt"] == "purple skirt"
    saved = json.loads((character / "Alice_config.json").read_text())["costumes"]["Skirt"]
    assert saved == {"library_id": record["id"]}, "the character keeps only the link"


def test_edit_on_one_linked_character_reaches_the_other(library, character):
    utils.save_costume_info("Alice", "Skirt", {"prompt": "first", "seed": 1})
    record = costume_library.publish_from_character("Alice", "Skirt")
    make_character(character.parent, "Bob")
    utils.link_costume("Bob", "Skirt", record["id"])

    utils.save_costume_entry("Alice", "Skirt", {"prompt": "edited on Alice", "seed": 2}, create=False)

    assert utils.load_costume_info("Bob", "Skirt")["prompt"] == "edited on Alice"
    assert utils.load_costume_info("Bob", "Skirt")["seed"] == 2
    assert costume_library.load_entry(record["id"])["costume"]["prompt"] == "edited on Alice"


def test_linked_costume_cannot_be_deleted(library, character):
    utils.save_costume_info("Alice", "Skirt", {"prompt": "x"})
    costume_library.publish_from_character("Alice", "Skirt")
    with pytest.raises(ValueError):
        utils.delete_costume("Alice", "Skirt")


def test_detach_forks_the_definition_and_allows_deletion(library, character):
    utils.save_costume_info("Alice", "Skirt", {"prompt": "purple", "seed": 7})
    record = costume_library.publish_from_character("Alice", "Skirt")
    costume_library.update_definition(record["id"], {"prompt": "purple edited"})

    info = utils.detach_costume("Alice", "Skirt")

    assert info["prompt"] == "purple edited", "detach takes the current definition"
    assert "library_id" not in info
    assert costume_library.load_entry(record["id"])["costume"]["prompt"] == "purple edited"
    utils.delete_costume("Alice", "Skirt")           # now allowed
    assert costume_library.list_entries(), "the entry itself survives"


def test_apply_to_characters_and_delete_refusal(library, character):
    utils.save_costume_info("Alice", "Skirt", {"prompt": "shared"})
    record = costume_library.publish_from_character("Alice", "Skirt")
    make_character(character.parent, "Bob")

    costume_library.apply_to_characters(record["id"], [{"character": "Bob", "costume": "Skirt"}])

    assert utils.load_costume_info("Bob", "Skirt")["prompt"] == "shared"
    assert {link["character"] for link in costume_library.linked_characters(record["id"])} == {"Alice", "Bob"}
    with pytest.raises(ValueError, match="Detach"):
        costume_library.delete_entry(record["id"])
