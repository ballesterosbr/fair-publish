"""The state file: what a project has already deposited, one file per target.

``<target>_state.json`` maps each dataset_id.identifier to its record
(``record_id`` in Zenodo, ``persistent_id`` in Dataverse), the policy version and
the release tag it was deposited under, so that a later release updates the
record instead of creating another. For example::

    {"metabolic-biomarker-cohort-wave1":
        {"record_id": "12345", "policy_version": "1.0", "plan_version": "v1.2.0"}}
"""

from __future__ import annotations
import json
import os
from pathlib import Path

STATE_FILENAME = "zenodo_state.json"


def state_filename(target: str) -> str:
    """State filename for a deployment target (e.g. 'zenodo' → zenodo_state.json)."""
    return f"{target.strip().lower()}_state.json"


def load(repo_root: Path, filename: str = STATE_FILENAME) -> dict[str, dict]:
    """Map each dataset_id to its state entry; empty if there is no file yet."""
    path = repo_root / filename
    if not path.exists():
        return {}
    try:
        with path.open() as f:
            raw = json.load(f)
    except json.JSONDecodeError as exc:
        raise ValueError(f"State file is corrupted ({path}): {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(
            f"State file must be a JSON object mapping dataset identifiers to "
            f"entries, found {type(raw).__name__} ({path}).")
    result = {}
    for k, v in raw.items():
        # An entry may be a bare record id. Missing versions become "unknown".
        if isinstance(v, str):
            result[k] = {"record_id": v, "policy_version": "unknown",
                         "plan_version": "unknown"}
        elif isinstance(v, dict):
            result[k] = {"policy_version": "unknown", "plan_version": "unknown", **v}
        else:
            raise ValueError(
                f"State entry for {k!r} must be an object or a string, "
                f"found {type(v).__name__} ({path}).")
    return result


def save(repo_root: Path, state: dict[str, dict],
         filename: str = STATE_FILENAME) -> None:
    """Write the updated state back to its JSON file atomically."""
    path = repo_root / filename
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as f:
        json.dump(state, f, indent=2)
        f.write("\n")
        # A truncated file would make the next run deposit everything again,
        # so the bytes reach the disk before the rename.
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def record_id(entry: dict) -> str:
    """Extract the deposition record ID from a state entry."""
    try:
        return entry["record_id"]
    except (KeyError, TypeError) as exc:
        raise ValueError(
            f"State entry has no record_id and cannot be used to update an "
            f"existing deposit: {entry!r}") from exc


def persistent_id(entry: dict) -> str:
    """Extract the Dataverse persistent identifier from a state entry.

    Raises on an unreadable entry rather than creating a second dataset for one
    already deposited.
    """
    try:
        pid = entry["persistent_id"]
    except (KeyError, TypeError) as exc:
        raise ValueError(
            f"State entry has no persistent_id and cannot be used to update an "
            f"existing deposit: {entry!r}") from exc
    if not str(pid or "").strip():
        raise ValueError(
            f"State entry has an empty persistent_id: {entry!r}")
    return str(pid)


def dataset_key(dataset: object) -> str:
    """Return the stable key for a dataset (its dataset_id.identifier)."""
    did = getattr(dataset, "dataset_id", None)
    return str(getattr(did, "identifier", "") or "").strip()
