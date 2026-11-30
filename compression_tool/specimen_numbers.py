"""Specimen numbers per material: S1, S2, ... continuing across files.

The name people see for a specimen is built from the material name they
typed and this number ('SM100CG · S4'), never from the export's file name.

Rules
-----
* The first file saved for a material keeps the export's own specimen
  numbers (specimen 2 in the file is S2). Every later file continues after
  the highest number the material has ever had.
* A number is given once and stored here, keyed by the original file's
  content and the specimen's number in that file. Re-analysing the same
  file, even after its run was deleted, gets the same number back; a
  different specimen never gets a number that was already used.
* Deleting a run leaves a gap. Renaming a material carries its numbers
  along; merging into an existing material gives the moved specimens new
  numbers after the target's highest.

The file is shared by everyone using the library, so every change happens
under persistence.locked_update: two people saving the same material at the
same moment cannot get the same number.
"""

from __future__ import annotations

from typing import Iterable, Optional, Sequence

from .persistence import Workspace, locked_update, read_json, write_json

FILENAME = "specimen_numbers.json"


def _path(ws: Workspace):
    return ws.root / FILENAME


def _load(ws: Workspace) -> dict:
    try:
        data = read_json(_path(ws))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _key(sha256: str, number_in_file: Optional[int], position: int) -> str:
    return f"{sha256}:{number_in_file if number_in_file is not None else f'#{position}'}"


def assign(
    ws: Workspace, material: str, sha256: str, numbers_in_file: Sequence[Optional[int]],
) -> list[int]:
    """Numbers for the specimens of one source file, in the given order."""
    with locked_update(_path(ws)):
        data = _load(ws)
        entry = data.setdefault(material, {"high": 0, "by_source": {}})
        by_source: dict = entry.setdefault("by_source", {})
        first_file = not by_source or all(k.startswith(sha256 + ":") for k in by_source)
        used = set(by_source.values())
        out: list[int] = []
        for pos, own in enumerate(numbers_in_file, start=1):
            key = _key(sha256, own, pos)
            if key in by_source:
                n = int(by_source[key])
            elif first_file and own is not None and own > 0 and own not in used:
                n = int(own)
            else:
                n = max(int(entry.get("high", 0)), max(used, default=0)) + 1
            by_source[key] = n
            used.add(n)
            entry["high"] = max(int(entry.get("high", 0)), n)
            out.append(n)
        write_json(data, _path(ws))
    return out


def lookup(ws: Workspace, material: str, sha256: str, number_in_file: Optional[int]) -> Optional[int]:
    entry = _load(ws).get(material) or {}
    n = (entry.get("by_source") or {}).get(_key(sha256, number_in_file, 0))
    return int(n) if n is not None else None


def move(ws: Workspace, old: str, new: str) -> None:
    """Rename a material's numbers. Into an existing material, the moved
    specimens that the target does not already know get numbers after the
    target's highest, in their old order."""
    if old == new:
        return
    with locked_update(_path(ws)):
        data = _load(ws)
        src = data.pop(old, None)
        if not src:
            return
        if new not in data:
            data[new] = src
        else:
            dst = data[new]
            dst_by = dst.setdefault("by_source", {})
            high = max(int(dst.get("high", 0)), max(dst_by.values(), default=0))
            for key, _n in sorted((src.get("by_source") or {}).items(), key=lambda kv: kv[1]):
                if key in dst_by:
                    continue
                high += 1
                dst_by[key] = high
            dst["high"] = high
        write_json(data, _path(ws))


def forget(ws: Workspace, material: str) -> None:
    """Drop a deleted material's numbers."""
    with locked_update(_path(ws)):
        data = _load(ws)
        if data.pop(material, None) is not None:
            write_json(data, _path(ws))


def materials_numbered(ws: Workspace) -> Iterable[str]:
    return _load(ws).keys()
