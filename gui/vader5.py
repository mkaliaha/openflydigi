# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop actions and presentation for the offline Vader library."""
from flydigi.storage.vader5_library import Library


def _perform(library, request):
    action = request["action"]
    if action == "list":
        return ""
    if action == "import":
        library.import_file(request["path"])
        return "Imported the profile without controller settings."
    if action == "export":
        library.export(request["entry"], request["path"])
        return "Profile exported."
    if action == "remove":
        library.remove(request["entry"])
        return "Removed the local profile."
    raise ValueError("Unknown library operation.")


def local_action(request):
    """Refresh after both success and failure so stale entries disappear."""
    library = Library()
    try:
        message = _perform(library, request)
    except FileExistsError:
        message = "That file already exists. Choose a new name."
    except (KeyError, OSError, ValueError) as exc:
        message = str(exc)
    try:
        entries = library.list()
    except OSError as exc:
        return [], f"Could not read the Vader profile library. {exc}"
    for entry in entries:
        entry["label"] = entry.get("name") or f"Invalid package · {entry['id']}"
    return sorted(entries, key=lambda row: row["label"].casefold()), message
