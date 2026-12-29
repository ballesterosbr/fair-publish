"""The grants a plan declares, read the same way by the rule and the adapters.

Funding lives on the plan's projects (``dmp.project[].funding``), each with a
funder identifier, a grant identifier once there is one, and a status. Funding
that is only planned, applied for or rejected is not a grant the data were
produced under, so it is left out. The standard gives no funder name, only an
identifier (a Crossref Funder ID or a ROR), which is what an adapter can send.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: Statuses under which a funding is not a grant the data were produced under.
NOT_AWARDED = frozenset({"planned", "applied", "rejected"})


@dataclass(frozen=True)
class Grant:
    #: The funder's identifier, e.g. 'https://doi.org/10.13039/100000002'.
    funder: str
    #: Its type as the plan gives it, e.g. 'fundref' or 'ror'.
    funder_type: str
    #: The grant's identifier, or '' when the plan gives none.
    number: str


def _text(value: Any) -> str:
    raw = getattr(value, "value", value)  # madmpy loads enumerations as Enum members
    return str(raw or "").strip()


def status(funding: Any) -> str:
    """The funding's status, lower-case, or '' when the plan states none."""
    return _text(getattr(funding, "funding_status", None)).lower().split(".")[-1]


def grants(dmp: Any) -> list[Grant]:
    """The plan's awarded grants: every funding not marked planned, applied or rejected."""
    found: list[Grant] = []
    for project in getattr(dmp, "project", None) or []:
        for funding in getattr(project, "funding", None) or []:
            if status(funding) in NOT_AWARDED:
                continue
            funder_id = getattr(funding, "funder_id", None)
            grant_id = getattr(funding, "grant_id", None)
            grant = Grant(funder=_text(getattr(funder_id, "identifier", "")),
                          funder_type=_text(getattr(funder_id, "type", "")).lower(),
                          number=_text(getattr(grant_id, "identifier", "")))
            if grant.funder or grant.number:
                found.append(grant)
    return found
