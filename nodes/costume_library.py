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

A character opts in by putting {"library_id": <id>} in its costume dict. The library
definition is then read-only for that character - fork it to a local copy to change
it - which keeps "which prompt produced this sprite" unambiguous.

The sprites stay per character. That is the point: one design, rendered on as many
bodies as you have characters.
"""

import base64
import json
import re
import uuid
from pathlib import Path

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
