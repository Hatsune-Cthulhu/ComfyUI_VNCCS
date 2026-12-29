"""Shared costume definitions, stored the way the pose library stores pose sets.

A costume normally lives inside one character: its prompt, seed and settings are a
dict in that character's config, and its sprites are directories under the character
folder. That makes an outfit impossible to reuse across characters - the only way to
have "the same outfit" on two bodies is to duplicate it, after which the two copies
drift.

A library entry is that shared definition on its own: one file per entry under
CostumeLibrary/local/<id>.json, named by its id exactly as PoseSetLibrary does, with
the preview embedded as base64 WebP so publishing, editing and deleting cannot leave
a thumbnail behind.

A character opts in by putting {"library_id": <id>} in its costume dict. Edits to a
linked costume write through to the entry, so changing the prompt or seed on one
character changes it for every character using that entry - one design, one source.
Detaching forks the definition back into the character, after which it is independent;
that is also the only way to delete a linked costume, so a shared design cannot be
removed from underneath the characters using it.

The sprites stay per character. That is the point: one design, rendered on as many
bodies as you have characters.
"""

import base64
import json
import re
import uuid
from pathlib import Path

from PIL import Image

from ..utils import (
    atomic_output_path, character_dir, character_storage_lock, log_event,
    safe_join_under, validate_costume_info,
)
from .pose_sets import preview_bytes, text, thumbnail

ROOT = Path(__file__).resolve().parents[1] / "CostumeLibrary"
MAX_ENTRIES = 4000
MAX_NAME = 160
MAX_DESCRIPTION = 4000


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError("Invalid library identifier")
    return value


def library_path(name):
    return Path(safe_join_under(str(ROOT), "local", identifier(name) + ".json"))


def read_json(path):
    with open(path, "rb") as handle:
        return json.load(handle)


def write_json(path, value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    with atomic_output_path(str(path)) as temporary:
        Path(temporary).write_bytes(data)


def record_fields(data):
    """Normalise and validate one library entry.

    `preview` is optional: the definition is what matters, and a character can render
    its own preview from the definition at any time. Validating it goes through the
    same thumbnail path the pose library uses, so a corrupt string cannot be served.
    """
    if not isinstance(data, dict):
        raise ValueError("Costume entry must be an object")
    costume = validate_costume_info(data.get("costume") or {})
    preview = data.get("preview")
    if preview is not None:
        preview = preview_bytes(preview)
    return {
        "id": identifier(data.get("id")),
        "name": text(data.get("name"), "name", MAX_NAME, True),
        "description": text(data.get("description", ""), "description", MAX_DESCRIPTION),
        "costume": costume,
        "preview": preview,
    }


def load_entry(library_id):
    path = library_path(library_id)
    if not path.is_file():
        raise FileNotFoundError("Costume library entry no longer exists")
    return record_fields(read_json(path))


def list_entries():
    """Summaries for the picker - no preview bytes, which belong in their own request."""
    entries = []
    local = ROOT / "local"
    if not local.is_dir():
        return entries
    for path in sorted(local.glob("*.json")):
        try:
            record = read_json(path)
            entries.append({
                "id": identifier(record.get("id")),
                "name": text(record.get("name"), "name", MAX_NAME, True),
                "description": text(record.get("description", ""), "description", MAX_DESCRIPTION),
                "has_preview": isinstance(record.get("preview"), str),
            })
        except (OSError, ValueError, json.JSONDecodeError) as error:
            log_event("warning", component="Storage", level="warning",
                      message=f"skipping unreadable costume library entry {path.name}: {error}")
        if len(entries) >= MAX_ENTRIES:
            break
    return entries


def preview_bytes_for(library_id):
    record = load_entry(library_id)
    if not isinstance(record.get("preview"), str):
        raise FileNotFoundError("This costume has no preview")
    return base64.b64decode(record["preview"], validate=True)


def save_entry(data):
    """Create, or update in place when an id is supplied."""
    if not isinstance(data, dict):
        raise ValueError("Request must be an object")
    record = {**data, "id": identifier(data["id"]) if data.get("id") else uuid.uuid4().hex}
    record = record_fields(record)
    with character_storage_lock(str(ROOT)):
        write_json(library_path(record["id"]), record)
    return record


def delete_entry(library_id):
    """Refuse while linked: characters would silently lose their definition."""
    links = linked_characters(library_id)
    if links:
        shown = ", ".join(f"{link['character']} / {link['costume']}" for link in links[:4])
        more = "" if len(links) <= 4 else f" and {len(links) - 4} more"
        raise ValueError(f"Still linked to {len(links)} costume(s): {shown}{more}. "
                         "Detach them first.")
    path = library_path(library_id)
    if not path.is_file():
        raise FileNotFoundError("Costume library entry no longer exists")
    with character_storage_lock(str(ROOT)):
        path.unlink()
    return {"deleted": True, "id": library_id}


def resolve(library_id):
    """The costume dict a character inherits, or {} when the entry is unavailable.

    Empty rather than raising: a pod that has not pulled the library yet must still
    be able to open the character, and a costume that resolves to {} behaves like an
    unconfigured one rather than crashing generation.
    """
    try:
        return load_entry(library_id)["costume"]
    except (FileNotFoundError, ValueError) as error:
        log_event("warning", component="Storage", level="warning",
                  message=f"costume library entry {library_id} unavailable: {error}")
        return {}


def _cache_preview_b64(character, costume):
    """Thumbnail the character's existing costume preview, if it has one.

    Publishing must not need a GPU run: the clothes designer has already written
    cache/preview_<costume>.png for any costume that has been previewed.
    """
    from ..utils import costume_cache_name
    cleaned = "".join(c for c in costume if c.isalnum() or c in " _-").strip()
    cache_dir = Path(character_dir(character)) / "cache"
    for base in dict.fromkeys([costume.replace(" ", "_"), costume_cache_name(cleaned)]):
        path = cache_dir / f"preview_{base}.png"
        if path.is_file():
            with Image.open(path) as image:
                return thumbnail(image)
    return None


def publish_from_character(character, costume, name=None, description=""):
    """Publish a costume's definition, then link that character to it."""
    from ..utils import link_costume, load_costume_info
    info = load_costume_info(character, costume)
    definition = {key: value for key, value in info.items()
                  if key not in ("library_id", "generated_revision")}
    if not definition:
        raise ValueError("This costume has no settings to publish yet.")
    record = save_entry({
        "name": name or costume,
        "description": description,
        "costume": definition,
        "preview": _cache_preview_b64(character, costume),
    })
    link_costume(character, costume, record["id"])
    return record


def update_definition(library_id, info):
    """Merge edited costume fields into an entry (write-through from a character)."""
    definition = validate_costume_info(info)
    definition.pop("library_id", None)
    definition.pop("generated_revision", None)
    if not definition:
        return {}
    with character_storage_lock(str(ROOT)):
        record = load_entry(library_id)
        record["costume"] = {**record["costume"], **definition}
        write_json(library_path(record["id"]), record)
        return record["costume"]


def linked_characters(library_id):
    """Every character/costume pair pointing at this entry.

    Runs without the library lock, so it cannot deadlock against the link path, which
    takes a character lock and then reads the library.
    """
    from ..utils import list_characters, load_config
    links = []
    for name in list_characters():
        try:
            config = load_config(name) or {}
        except (OSError, ValueError):
            continue
        for costume, entry in (config.get("costumes") or {}).items():
            if isinstance(entry, dict) and entry.get("library_id") == library_id:
                links.append({"character": name, "costume": costume})
    return links


def apply_to_characters(library_id, mappings):
    """Link one entry onto several characters, one costume each.

    mappings: [{"character": ..., "costume": ...}]. The link path takes a character
    lock and then reads the library, so this loops without holding the library lock.
    """
    from ..utils import link_costume
    load_entry(library_id)                      # fail before touching any character
    return {"id": library_id,
            "linked": [link_costume(item["character"], item["costume"], library_id)
                       for item in mappings]}
