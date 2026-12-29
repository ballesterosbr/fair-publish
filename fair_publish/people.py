"""Who a dataset's record credits, read the same way by rules and adapters.

A record credits the dataset's creators (``dataset.creator``). A dataset that
names none falls back to the plan's contact and contributors, because Zenodo and
Dataverse both require a creator, and the adapters report the fallback. A
person's identifier may be one object or a list, and madmpy writes some
identifier types as enum strings such as ``pidscheme.orcid``. The helpers accept
every form.
"""

from __future__ import annotations

import re
from typing import Any

#: The standard's own examples write an ORCID as a URL. Zenodo's ``orcid`` and
#: Dataverse's ``authorIdentifier`` take the bare identifier, and the format
#: rule checks that form, so the prefix is removed on reading.
_ORCID_URL_PREFIX = re.compile(r"^(?:https?://)?(?:www\.)?orcid\.org/", re.IGNORECASE)

#: Where the people a record credits come from.
FROM_DATASET = "dataset"   # dataset.creator
FROM_PLAN = "plan"         # dmp.contact and dmp.contributor


def _tail(value: Any) -> str:
    """Normalize a madmpy enum string such as 'pidscheme.orcid' to 'orcid'."""
    text = str(value or "").lower().strip()
    return text.split(".")[-1] if "." in text else text


def identifiers(person: Any) -> list:
    """Every identifier a person carries, whichever role the person has."""
    for attr in ("creator_id", "contact_id", "contributor_id"):
        raw = getattr(person, attr, None)
        if raw:
            return list(raw) if isinstance(raw, (list, tuple)) else [raw]
    return []


def orcids(person: Any) -> list[str]:
    """The person's ORCID identifiers, without any orcid.org URL prefix.

    Returned well-formed or not: judging the format is the rule's job.
    """
    found = []
    for ident in identifiers(person):
        value = str(getattr(ident, "identifier", "") or "").strip()
        if value and _tail(getattr(ident, "type", "")) == "orcid":
            found.append(_ORCID_URL_PREFIX.sub("", value))
    return found


def affiliation_names(person: Any) -> list[str]:
    """The names of the organizations the plan gives for this person, in order."""
    names: list[str] = []
    for affiliation in getattr(person, "affiliation", None) or []:
        name = str(getattr(affiliation, "name", "") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def record_creators(dmp: Any, dataset: Any) -> tuple[list, str]:
    """The people a dataset's record credits, and where they come from.

    The dataset's own creators when it names any (``FROM_DATASET``), otherwise
    the plan's contact and contributors (``FROM_PLAN``).
    """
    declared = list(getattr(dataset, "creator", None) or [])
    if declared:
        return declared, FROM_DATASET
    people = []
    contact = getattr(dmp, "contact", None)
    if contact is not None:
        people.append(contact)
    people += list(getattr(dmp, "contributor", None) or [])
    return people, FROM_PLAN
