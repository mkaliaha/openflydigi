# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Portable Vader 5 Pro GPA6 profiles, separate from same-slot recovery files."""
import copy
import json
import os
from pathlib import Path
import uuid

from . import gpa6_backup, gpa6_config, gpa6_haptics, vader5_backup as backup

SCHEMA = "openflydigi.vader5.profile.v1"
DOMAINS = {ram: name for name, ram in gpa6_backup.DOMAINS.items()}


class Profile(gpa6_backup.ProfileConfig):
    """Lossless XMUL, lighting and motor blocks with their source identity."""

    def __init__(self, blocks, source, name):
        super().__init__(blocks[5], blocks[4], blocks[6], source, name=name, cfg_id=source["slot"])
        self._captured_mapping = bytes(self.mapping.blob)
        self.validate()

    @classmethod
    def from_config(cls, config, name=None):
        backup.validate(config)
        if name is None:
            name = f"Profile {config.cfg_id + 1}"
        return cls(config.blocks(), config.source, name)

    def validate(self):
        if (not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 120
                or any(ord(char) < 32 for char in self.name)):
            raise ValueError("Choose a profile name with 1–120 characters and no control characters.")
        self.name.encode("utf-8")
        backup.validate_profile(self)

    def copy(self):
        return copy.deepcopy(self)

    def for_destination(self, current):
        """Build a proposal for the reviewed active slot without switching or writing."""
        self.validate()
        backup.validate(current)
        for key in ("device_type", "features_raw", "firmware", "format_versions", "mock"):
            if self.source[key] != current.source[key]:
                raise ValueError(f"Vader profile {key} differs from the selected controller")
        # Never copy global settings, the slot prefix, grip records or opaque
        # motor bytes. Only the two trigger records have a verified write path.
        motors = gpa6_haptics.MotorConfig(current.motors.blob)
        for side in gpa6_haptics.SIDES:
            record = self.motors.trigger(side)
            motors.set_trigger(side, record["mode"], record["params"])
        blocks = {1: current.global_data, 4: self.lighting, 5: self.mapping.blob, 6: motors.blob}
        candidate = backup.Config(blocks, current.source)
        backup.check_compatible(current, candidate)
        return candidate


def export_config(path, profile):
    profile.validate()
    blocks = {DOMAINS[ram]: raw.hex() for ram, raw in profile.blocks().items()}
    doc = {"schema": SCHEMA, "source": profile.source, "name": profile.name, "blocks": blocks}
    doc["sha256"] = backup._digest(doc)
    gpa6_config.write_snapshot(path, doc)


def load_config(path, *, allow_backup=False):
    """Explicit library imports can extract a profile from a verified full backup."""
    with open(path, "rb") as stream:
        raw = stream.read(gpa6_backup.MAX_PACKAGE_SIZE + 1)
    if len(raw) > gpa6_backup.MAX_PACKAGE_SIZE:
        raise ValueError("Vader profile is too large")
    try:
        doc = json.loads(raw, object_pairs_hook=gpa6_backup._unique_object)
        if allow_backup and isinstance(doc, dict) and doc.get("schema") == backup.SCHEMA:
            return Profile.from_config(backup.unpack_config(raw))
        if (not isinstance(doc, dict) or doc.get("schema") != SCHEMA or
                set(doc) != {"schema", "source", "name", "blocks", "sha256"}):
            raise ValueError("Expected a Vader 5 Pro GPA6 profile package.")
        if doc.pop("sha256") != backup._digest(doc):
            raise ValueError("Vader profile checksum mismatch")
        blocks = backup.decode_blocks(doc["blocks"], DOMAINS)
        return Profile(blocks, doc["source"], doc["name"])
    except (TypeError, KeyError, RecursionError, UnicodeError) as exc:
        raise ValueError("Malformed Vader profile package.") from exc


class Library(gpa6_backup.Library):
    """Share local entry IDs, listing and removal, keeping file formats isolated."""

    def __init__(self, directory=None):
        if directory is None:
            root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
            directory = root / "openflydigi/vader5/profiles"
        super().__init__(directory)

    def add(self, config, *, name=None):
        if isinstance(config, Profile):
            profile = config.copy()
            if name is not None:
                profile.name = name
            profile.validate()
        else:
            profile = Profile.from_config(config, name)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        entry = uuid.uuid4().hex
        export_config(self._path(entry), profile)
        return entry

    def get(self, entry_id):
        return load_config(self._path(entry_id))

    def import_file(self, path, *, name=None):
        return self.add(load_config(path, allow_backup=True), name=name)

    def export(self, entry_id, path):
        export_config(path, self.get(entry_id))


def local_action(request):
    """Worker-side library operations. None opens a controller."""
    library = Library()
    message = ""
    try:
        action = request["action"]
        if action == "import":
            library.import_file(request["path"])
            message = "Imported the profile without controller settings."
        elif action == "export":
            library.export(request["entry"], request["path"])
            message = "Profile exported."
        elif action == "remove":
            library.remove(request["entry"])
            message = "Removed the local profile."
        elif action != "list":
            raise ValueError("Unknown library operation.")
    except FileExistsError:
        message = "That file already exists. Choose a new name."
    except (KeyError, OSError, ValueError) as exc:
        message = str(exc)
    try:
        entries = library.list()
        for entry in entries:
            entry["label"] = entry.get("name") or f"Invalid package · {entry['id']}"
        entries.sort(key=lambda item: item["label"].casefold())
    except OSError as exc:
        return [], f"Could not read the Vader profile library. {exc}"
    return entries, message
