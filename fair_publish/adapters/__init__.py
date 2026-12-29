"""Deposit adapters and the types they share.

Every adapter offers the same methods, so the CLI can serve any target the
policy lists:

    adapter.refusals(dmp, only_datasets=...) -> dict[str, str]
    adapter.deposit_dmp(dmp, state, version_tag, policy_version) -> dict[str, dict]
    adapter.check_drafts(dmp, state, version_tag, ...) -> list[DraftCheck]
    adapter.publish_draft(record) -> str

``refusals`` names the datasets the target could only receive degraded,
``deposit_dmp`` leaves every record a draft, ``check_drafts`` compares each
draft with what was deposited, and ``publish_draft`` makes one public.
"""

from __future__ import annotations
import sys

from dataclasses import dataclass, field
from typing import Any


@dataclass
class DraftCheck:
    """A target's draft of one dataset, read back and compared with the deposit.

    ``status`` is one of:

    * ``matches``: the draft says what the deposit sent, and can be published;
    * ``differs``: it does not, and ``differences`` says where;
    * ``published``: the record is already public, so there is nothing to check;
    * ``missing``: no draft was deposited from this release;
    * ``unreadable``: the draft could not be read, so it cannot be vouched for.
    """
    key: str
    record: str
    status: str
    differences: list[str] = field(default_factory=list)


def _shown(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 80 else text[:77] + "..."


def differences(sent: Any, found: Any, path: str = "") -> list[str]:
    """Where a draft read back disagrees with what was deposited, as sentences.

    A field added to the draft counts too, since it would reach the public
    record without passing the check.
    """
    where = path or "metadata"
    if isinstance(sent, dict) and isinstance(found, dict):
        out: list[str] = []
        for key in sorted(set(sent) | set(found), key=str):
            sub = f"{path}.{key}" if path else str(key)
            if key not in found:
                out.append(f"{sub}: deposited {_shown(sent[key])}, the draft has none")
            elif key not in sent:
                out.append(f"{sub}: not deposited, the draft has {_shown(found[key])}")
            else:
                out.extend(differences(sent[key], found[key], sub))
        return out
    if (isinstance(sent, list) and isinstance(found, list) and len(sent) == len(found)
            and any(isinstance(x, (dict, list)) for x in sent)):
        return [d for i, (a, b) in enumerate(zip(sent, found))
                for d in differences(a, b, f"{where}[{i}]")]
    if sent != found:
        return [f"{where}: deposited {_shown(sent)}, the draft has {_shown(found)}"]
    return []


class PublishError(Exception):
    """Raised when one or more datasets fail to deposit or publish.

    Carries the partial state accumulated before the failure so the caller can
    persist progress and resume idempotently on the next run.
    """

    def __init__(self, message: str, partial_state: dict[str, dict]) -> None:
        super().__init__(message)
        self.partial_state = partial_state


# Known deployment targets (used to validate policy.targets early).
KNOWN_TARGETS = ("zenodo", "dataverse")


def build_adapter(target: str, *, sandbox: bool = False):
    """Return a deployment adapter for a target name (case-insensitive)."""
    t = target.strip().lower()
    if t == "zenodo":
        from .zenodo import ZenodoAdapter
        return ZenodoAdapter(sandbox=sandbox)
    if t == "dataverse":
        if sandbox:
            # Dataverse has no sandbox host. Ignoring the flag could deposit to
            # production while the operator believed otherwise.
            raise ValueError(
                "Target 'dataverse' cannot honour --sandbox: unlike Zenodo it has "
                "no separate sandbox host, and deposits to whatever DATAVERSE_URL "
                "names. There is no way for this tool to tell a test server from a "
                "production one. Point DATAVERSE_URL at a test installation and "
                "run without --sandbox -- https://demo.dataverse.org is the "
                "project's own, and issues test DOIs under the 10.5072 authority "
                "-- or drop dataverse from policy.targets for this run.")
        from .dataverse import DataverseAdapter
        return DataverseAdapter()
    raise ValueError(
        f"Unknown deployment target '{target}'. Known targets: {', '.join(KNOWN_TARGETS)}."
    )


def build_mapper(target: str, version_tag: str = "v1.0.0"):
    """A target's mapping of one dataset, ``mapper(dmp, dataset) -> dict``.

    What the adapter would send, computed with no token and no request.
    """
    t = target.strip().lower()
    if t == "zenodo":
        from .zenodo import _dataset_to_zenodo_metadata
        return lambda dmp, dataset: _dataset_to_zenodo_metadata(dmp, dataset, version_tag)
    if t == "dataverse":
        from .dataverse import _dataset_to_dataverse_metadata
        return lambda dmp, dataset: _dataset_to_dataverse_metadata(dmp, dataset, version_tag)
    raise ValueError(
        f"Unknown deployment target '{target}'. Known targets: {', '.join(KNOWN_TARGETS)}."
    )


def conditional_writes(target: str) -> dict[str, str]:
    """Elements a target writes only under a condition checked at deposit.

    The offline mapping cannot see such a condition. Zenodo, for one, sends a
    grant only when its award vocabulary lists it.
    """
    t = target.strip().lower()
    if t == "zenodo":
        from .zenodo import CONDITIONAL_WRITES
        return dict(CONDITIONAL_WRITES)
    if t == "dataverse":
        return {}
    raise ValueError(
        f"Unknown deployment target '{target}'. Known targets: {', '.join(KNOWN_TARGETS)}."
    )


def injected_writes(target: str) -> dict[str, str]:
    """Record fields a target writes that no element of the plan determines.

    Each comes with where its value comes from. The dry-run prints them beside
    each record, and a test checks them against ``delivery.undetermined``.
    """
    t = target.strip().lower()
    if t == "zenodo":
        from .zenodo import INJECTED_WRITES
        return dict(INJECTED_WRITES)
    if t == "dataverse":
        from .dataverse import INJECTED_WRITES
        return dict(INJECTED_WRITES)
    raise ValueError(
        f"Unknown deployment target '{target}'. Known targets: {', '.join(KNOWN_TARGETS)}."
    )


def record_fields(target: str, metadata: dict) -> dict[str, Any]:
    """A target's record as fields by name, the names ``injected_writes`` uses."""
    t = target.strip().lower()
    if t == "zenodo":
        return dict(metadata)
    if t == "dataverse":
        from .dataverse import record_fields as dataverse_fields
        return dataverse_fields(metadata)
    raise ValueError(
        f"Unknown deployment target '{target}'. Known targets: {', '.join(KNOWN_TARGETS)}."
    )


def injected_notes(fields: dict[str, Any], declared: dict[str, str]) -> list[str]:
    """The declaration of each injected field a record carries, as sentences."""
    return [f"{name} {fields[name]!r} does not come from the plan, and no rule "
            f"checks it: {why}."
            for name, why in declared.items() if name in fields]


def policy_affiliation(person: Any, organization: dict | None) -> str:
    """The policy's affiliation, for a person the plan gives none.

    It does not come from the plan and no rule checks it, so it is reported.
    """
    value = str((organization or {}).get("affiliation", "") or "")
    if value:
        print(f"  [affiliation] {getattr(person, 'name', '?')!r}: the plan gives no "
              f"affiliation; the policy's organization.affiliation {value!r} is "
              f"written instead.", file=sys.stderr)
    return value


def build_previewer(target: str):
    """The dry-run mapper for a target. Unlike an adapter, it needs no token."""
    t = target.strip().lower()
    if t == "zenodo":
        from .zenodo import preview_dmp
        return preview_dmp
    if t == "dataverse":
        from .dataverse import preview_dmp
        return preview_dmp
    raise ValueError(
        f"Unknown deployment target '{target}'. Known targets: {', '.join(KNOWN_TARGETS)}."
    )
