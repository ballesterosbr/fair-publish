"""
Dataverse adapter.

Deposits each dataset of a validated maDMP as a draft in a Dataverse
collection, through the Native API, with the fields of the Citation Metadata
block. ``fair-publish publish`` then publishes each draft that still matches
what was deposited.

Environment: DATAVERSE_TOKEN and DATAVERSE_URL (such as
https://demo.dataverse.org) are required. DATAVERSE_ALIAS names the
collection, "root" by default.
"""

from __future__ import annotations
import contextlib
import io
import os
import re
import sys
import time
from typing import Any

import requests
from requests.exceptions import RequestException

from . import DraftCheck, PublishError, differences, injected_notes, policy_affiliation
from .. import terms
from ..grants import grants
from ..people import FROM_PLAN, affiliation_names, orcids, record_creators

_API_VERSION = "v1"


# ---------------------------------------------------------------------------
# Metadata mapping helpers
# ---------------------------------------------------------------------------

def _primitive(type_name: str, value: str) -> dict:
    return {"typeName": type_name, "multiple": False,
            "typeClass": "primitive", "value": value}


def _as_date(value: Any) -> str:
    """Dataverse date fields accept yyyy or yyyy-MM-dd; anything else is refused."""
    text = str(value or "").strip()
    if not text:
        return ""
    candidate = text[:10]
    if re.fullmatch(r"\d{4}(-\d{2}-\d{2})?", candidate):
        return candidate
    return text[:4] if re.fullmatch(r"\d{4}", text[:4]) else ""


def _controlled(type_name: str, value: str) -> dict:
    """A value drawn from a Dataverse controlled vocabulary.

    Sent as a primitive, it is rejected by the server with "incorrect typeClass
    for field ...", which nothing local can catch.
    """
    return {"typeName": type_name, "multiple": False,
            "typeClass": "controlledVocabulary", "value": value}


def _controlled_list(type_name: str, values: list[str]) -> dict:
    """A repeatable controlled-vocabulary field, such as ``subject``."""
    return {"typeName": type_name, "multiple": True,
            "typeClass": "controlledVocabulary", "value": values}


def _keyword_entry(keyword: str) -> dict:
    """A keyword, with its vocabulary when it is a term of one (terms.py).

    Recent Dataverse versions also define ``keywordTermURI``, for the concept
    itself. It is not sent until a live deposit shows it is accepted, since an
    installation can refuse a deposit with a field it does not define.
    """
    entry = {"keywordValue": _primitive("keywordValue", keyword)}
    found = terms.term(keyword)
    if found is not None:
        entry["keywordVocabulary"] = _primitive("keywordVocabulary", found.vocabulary.name)
        entry["keywordVocabularyURI"] = _primitive("keywordVocabularyURI",
                                                   found.vocabulary.uri)
    return entry


def _grant_entries(dmp: Any) -> list[dict]:
    """The plan's grants as the citation block's ``grantNumber`` entries.

    The standard gives a funder identifier and no funder name, so the agency is
    that identifier. Grants are read through grants.py, as the 'Funding/grant
    present' rule reads them, so the record carries the grants the rule accepted.
    """
    entries = []
    for grant in grants(dmp):
        entry = {}
        if grant.funder:
            entry["grantNumberAgency"] = _primitive("grantNumberAgency", grant.funder)
        if grant.number:
            entry["grantNumberValue"] = _primitive("grantNumberValue", grant.number)
        entries.append(entry)
    return entries


def _compound_list(type_name: str, items: list[dict]) -> dict:
    return {"typeName": type_name, "multiple": True,
            "typeClass": "compound", "value": items}


def _author_entry(person: Any, organization: dict | None = None) -> dict:
    """A Dataverse author entry.

    As in the Zenodo adapter, the affiliation comes from the plan, or from the
    policy's organization for a person the plan gives none.
    ``authorAffiliation`` is a single string, so several are joined.
    """
    entry: dict = {
        "authorName": _primitive("authorName", getattr(person, "name", "Unknown")),
    }
    affiliation = "; ".join(affiliation_names(person)) or policy_affiliation(
        person, organization)
    if affiliation:
        entry["authorAffiliation"] = _primitive("authorAffiliation", affiliation)
    found = orcids(person)
    if found:
        entry["authorIdentifierScheme"] = _controlled("authorIdentifierScheme", "ORCID")
        entry["authorIdentifier"] = _primitive("authorIdentifier", found[0])
    return entry


# ---------------------------------------------------------------------------
# License and access terms
#
# Beside metadataBlocks, a dataset version takes ``license`` ({"uri": ...} is
# enough), ``termsOfAccess`` (free text) and ``fileAccessRequest`` (boolean),
# as checked on demo.dataverse.org, since the guides do not show the shape.
# The license URI must match the installation's list exactly:
# "http://creativecommons.org/licenses/by/4.0" is accepted, and
# "https://creativecommons.org/licenses/by/4.0/", the form plans carry, is
# rejected. Each installation configures its own list.
# ---------------------------------------------------------------------------

#: Licenses every stock Dataverse installation ships with, the fallback when the
#: installation's list cannot be read. Keys are normalized URIs, values what to send.
_STOCK_LICENCES = {
    "creativecommons.org/publicdomain/zero/1.0": "http://creativecommons.org/publicdomain/zero/1.0",
    "creativecommons.org/licenses/by/4.0": "http://creativecommons.org/licenses/by/4.0",
    "creativecommons.org/licenses/by-nc/4.0": "http://creativecommons.org/licenses/by-nc/4.0",
    "creativecommons.org/licenses/by-nc-nd/4.0": "http://creativecommons.org/licenses/by-nc-nd/4.0",
    "creativecommons.org/licenses/by-nc-sa/4.0": "http://creativecommons.org/licenses/by-nc-sa/4.0",
    "creativecommons.org/licenses/by-nd/4.0": "http://creativecommons.org/licenses/by-nd/4.0",
    "creativecommons.org/licenses/by-sa/4.0": "http://creativecommons.org/licenses/by-sa/4.0",
    "opendatacommons.org/licenses/pddl": "https://opendatacommons.org/licenses/pddl",
    "opendatacommons.org/licenses/by/1-0": "https://opendatacommons.org/licenses/by/1-0",
    "opendatacommons.org/licenses/odbl/1-0": "https://opendatacommons.org/licenses/odbl/1-0",
}


def _normalise_licence_uri(ref: str) -> str:
    """Strip the differences Dataverse will not forgive: scheme and trailing slash."""
    u = str(ref or "").strip().lower()
    for prefix in ("https://", "http://"):
        if u.startswith(prefix):
            u = u[len(prefix):]
            break
    return u.rstrip("/")


def _resolve_licence(refs: list[str], catalogue: dict[str, str] | None = None):
    """Map a plan's license references onto one the installation accepts.

    Returns ``(payload, unmatched)``. A license the installation does not list
    is not sent, since Dataverse rejects the whole document for it.
    """
    known = catalogue if catalogue is not None else _STOCK_LICENCES
    for ref in refs:
        uri = _normalise_licence_uri(ref)
        if uri in known:
            return {"uri": known[uri]}, []
    return None, [r for r in refs if r]


def unlisted_licence(dataset: Any, catalogue: dict[str, str] | None = None) -> str | None:
    """The license a dataset declares that the installation does not list, or None.

    Such a dataset cannot be deposited: Dataverse rejects an unknown license,
    and sending none would drop the license the policy checked.
    """
    refs = [str(getattr(lic, "license_ref", "") or "")
            for dist in (getattr(dataset, "distribution", None) or []) if dist is not None
            for lic in (getattr(dist, "license", None) or [])]
    licence, unmatched = _resolve_licence([r for r in refs if r], catalogue)
    return unmatched[0] if licence is None and unmatched else None


def fetch_licence_catalogue(session, server: str) -> dict[str, str]:
    """Read the licenses an installation accepts (public endpoint, no token)."""
    resp = session.get(f"{server}/api/licenses", timeout=30)
    resp.raise_for_status()
    return {_normalise_licence_uri(item.get("uri", "")): item.get("uri", "")
            for item in resp.json().get("data", []) if item.get("uri")}


#: Dataverse enforces access per file, and a metadata-only deposit has no files,
#: so the plan's access can only be stated in the terms of access. The adapter
#: reports that it is not imposed.
_ACCESS_TERMS = {
    "restricted": ("Access is restricted. The data management plan declares "
                   "restricted access; request access through this repository.", True),
    # v1.3 deprecates "shared" for "restricted", and still accepts it.
    "shared": ("Access is restricted. The data management plan declares shared "
               "access; request access through this repository.", True),
    "closed": ("Access is closed. The data management plan declares closed "
               "access for this dataset.", False),
}


def _access_terms(distributions: list) -> tuple[str, bool] | None:
    """Most restrictive declared access across a dataset's distributions."""
    declared = [str(getattr(d, "data_access", "") or "").lower().split(".")[-1]
                for d in distributions if d is not None]
    for level in ("closed", "restricted", "shared"):
        if level in declared:
            return _ACCESS_TERMS[level]
    return None


def _dataset_to_dataverse_metadata(dmp: Any, dataset: Any, version_tag: str,
                                   organization: dict | None = None,
                                   licences: dict[str, str] | None = None) -> dict:
    title = str(getattr(dataset, "title", "Untitled"))
    description = str(getattr(dataset, "description", "") or "")
    keywords = [str(k) for k in (getattr(dataset, "keyword", None) or [])]

    # Authors: the dataset's creators, or else the plan's people, as for Zenodo.
    people, source = record_creators(dmp, dataset)
    if source == FROM_PLAN and people:
        print(f"  [creators] {title!r}: the dataset names no creator; crediting "
              f"the plan's contact and contributors.", file=sys.stderr)
    authors = [_author_entry(person, organization) for person in people] \
        or [{"authorName": _primitive("authorName", "Unknown")}]

    # The citation block has no typed relation for a related work, so related
    # identifiers are reported, not sent.
    related = list(getattr(dataset, "related_identifier", None) or [])
    if related:
        print(f"  [related] {title!r}: {len(related)} related identifier(s) "
              f"declared in the plan are not sent; this adapter has no mapping "
              f"for them yet.", file=sys.stderr)

    # Dataset contact (required by Dataverse)
    contact = getattr(dmp, "contact", None)
    contacts = []
    if contact:
        contacts = [{
            "datasetContactName": _primitive(
                "datasetContactName", getattr(contact, "name", "")),
            "datasetContactEmail": _primitive(
                "datasetContactEmail", getattr(contact, "mbox", "")),
        }]

    fields = [
        _primitive("title", title),
        _compound_list("author", authors),
        _compound_list("dsDescription",
                       [{"dsDescriptionValue": _primitive("dsDescriptionValue", description)}]),
        _compound_list("datasetContact", contacts) if contacts else None,
        # Dataverse requires a subject from its own list, sent as a list. No
        # element of the plan maps onto it, so the catch-all is sent and
        # declared as injected (INJECTED_WRITES).
        _controlled_list("subject", ["Other"]),
    ]

    # productionDate is the plan's issued date, when it gives one. Dataverse
    # versions records itself, so the release tag is not sent.
    issued = _as_date(getattr(dataset, "issued", None))
    if issued:
        fields.append(_primitive("productionDate", issued))
    if keywords:
        fields.append(_compound_list("keyword", [_keyword_entry(kw) for kw in keywords]))
    awarded = _grant_entries(dmp)
    if awarded:
        fields.append(_compound_list("grantNumber", awarded))

    version: dict = {
        "metadataBlocks": {
            "citation": {
                "displayName": "Citation Metadata",
                "fields": [f for f in fields if f is not None],
            }
        }
    }

    distributions = list(getattr(dataset, "distribution", None) or [])
    refs = [str(getattr(lic, "license_ref", "") or "")
            for dist in distributions if dist is not None
            for lic in (getattr(dist, "license", None) or [])]
    licence, unmatched = _resolve_licence([r for r in refs if r], licences)
    if licence:
        version["license"] = licence
    elif unmatched:
        print(f"  [licence] {title!r}: the target installation does not list "
              f"{unmatched[0]!r}. A deposit refuses this dataset rather than send "
              f"it without its licence or with one the server would reject.",
              file=sys.stderr)

    access_terms = _access_terms(distributions)
    if access_terms:
        version["termsOfAccess"], version["fileAccessRequest"] = access_terms
        print(f"  [access] {title!r}: access terms recorded, but Dataverse "
              f"enforces access per file and this deposit carries no files, so "
              f"the declaration is stated rather than imposed.", file=sys.stderr)

    return {"datasetVersion": version}


def _field_value(field: dict) -> Any:
    """A citation field's value without the bookkeeping keys around it."""
    value = field.get("value")
    if isinstance(value, list):
        return [{sub: _field_value(f) for sub, f in item.items()}
                if isinstance(item, dict) else item for item in value]
    if isinstance(value, dict):
        return {sub: _field_value(f) for sub, f in value.items()}
    return value


#: The access settings the server gives a draft the deposit sent none for, as
#: read back from demo.dataverse.org (Dataverse 6.12.1). Any other value was
#: set by somebody and counts as a change.
_SERVER_DEFAULTS = {"fileAccessRequest": True, "termsOfAccess": None}


def _comparable(version: dict, sent: dict | None = None) -> dict:
    """A dataset version as ``{field: value}``, the form both sides compare in.

    Citation fields are keyed by name. The license is compared by URI alone,
    since the server fills in its name and icon. Access terms the deposit did
    not send count only when they are not the server's defaults. Any other
    field the server added shows as a change and holds the draft back.
    """
    out: dict = {}
    for block in (version.get("metadataBlocks") or {}).values():
        for field in block.get("fields") or []:
            out[field["typeName"]] = _field_value(field)
    licence = version.get("license")
    if isinstance(licence, dict) and licence:
        out["license"] = _normalise_licence_uri(licence.get("uri", ""))
    for key, default in _SERVER_DEFAULTS.items():
        if key not in version:
            continue
        if (sent is not None and key in sent) or version[key] not in (default, None, ""):
            out[key] = version[key]
    return out


#: The fields this adapter writes that no element of the plan determines, and
#: where each value comes from, as in the Zenodo adapter.
INJECTED_WRITES = {
    "subject": ("every record gets it, since Dataverse requires a subject from its "
                "own list and the plan has no element that maps onto it"),
}


def record_fields(metadata: dict) -> dict[str, Any]:
    """The record's fields by name: each citation field under its typeName, and
    the dataset version's other keys (license, terms of access) as they are.
    These are the names INJECTED_WRITES and ``delivery.undetermined`` use."""
    version = metadata.get("datasetVersion", {})
    out = {k: v for k, v in version.items() if k != "metadataBlocks"}
    for block in (version.get("metadataBlocks") or {}).values():
        for f in block.get("fields", []):
            out[f["typeName"]] = f.get("value")
    return out


def preview_dmp(dmp: Any, version_tag: str,
                *, organization: dict | None = None,
                link_to_plan: bool = False,
                only_datasets: set[str] | None = None) -> list[dict]:
    """What a deposit would send, without sending it or needing a token."""
    from ..state import dataset_key

    out: list[dict] = []
    for dataset in getattr(dmp, "dataset", None) or []:
        key = dataset_key(dataset)
        if not key or (only_datasets is not None and key not in only_datasets):
            continue
        metadata = _dataset_to_dataverse_metadata(
            dmp, dataset, version_tag, organization=organization)
        record = {"target": "dataverse", "dataset_id": key, "metadata": metadata}
        notes = injected_notes(record_fields(metadata), INJECTED_WRITES)
        if notes:
            record["notes"] = notes
        out.append(record)
    return out


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------

class DataverseAdapter:
    def __init__(self, token: str | None = None,
                 server_url: str | None = None,
                 dataverse_alias: str | None = None,
                 session: Any = None):
        """``session`` sends the requests, ``requests`` by default. The tests pass
        a fake one."""
        self.token = token or os.environ.get("DATAVERSE_TOKEN", "")
        self.server = (server_url or os.environ.get("DATAVERSE_URL", "")).rstrip("/")
        self.alias = dataverse_alias or os.environ.get("DATAVERSE_ALIAS", "root")
        self.session = session if session is not None else requests
        if not self.token:
            raise ValueError("DATAVERSE_TOKEN environment variable is not set.")
        if not self.server:
            raise ValueError("DATAVERSE_URL environment variable is not set.")

    def _headers(self) -> dict:
        return {"X-Dataverse-key": self.token, "Content-Type": "application/json"}

    def _url(self, path: str) -> str:
        return f"{self.server}/api/{_API_VERSION}{path}"

    def _create_dataset(self, metadata: dict) -> str:
        """Create a new draft dataset; returns the persistent identifier."""
        resp = self.session.post(
            self._url(f"/dataverses/{self.alias}/datasets"),
            json=metadata, headers=self._headers(), timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["data"]["persistentId"]

    def _update_dataset(self, persistent_id: str, metadata: dict) -> None:
        """Update the :draft version of an existing dataset."""
        resp = self.session.put(
            self._url("/datasets/:persistentId/versions/:draft"),
            params={"persistentId": persistent_id},
            json=metadata, headers=self._headers(), timeout=30,
        )
        resp.raise_for_status()

    def _licences(self) -> dict[str, str] | None:
        """The installation's license list, read once per adapter.

        When the list cannot be read, the stock one is used. Only request and
        response errors fall back; any other error is a bug, and is raised.
        """
        if not hasattr(self, "_catalogue"):
            try:
                self._catalogue = fetch_licence_catalogue(self.session, self.server)
            except (RequestException, ValueError, KeyError) as exc:
                print(f"  [licence] could not read {self.server}/api/licenses ({exc}); "
                      f"falling back to the licences a stock installation ships with.",
                      file=sys.stderr)
                self._catalogue = None
        return self._catalogue

    def check_drafts(self, dmp: Any, state: dict[str, dict], version_tag: str,
                     *, organization: dict | None = None,
                     link_to_plan: bool = False,
                     only_datasets: set[str] | None = None) -> list[DraftCheck]:
        """Compare each draft this release deposited with what the deposit sent.

        As in the Zenodo adapter. ``link_to_plan`` is accepted for a uniform
        interface; this adapter has no mapping for it.
        """
        from ..state import dataset_key, persistent_id as get_persistent_id

        licences = self._licences()
        checks: list[DraftCheck] = []
        for dataset in getattr(dmp, "dataset", None) or []:
            key = dataset_key(dataset)
            if not key or (only_datasets is not None and key not in only_datasets):
                continue
            entry = state.get(key)
            if not entry or entry.get("plan_version") != version_tag:
                checks.append(DraftCheck(key, "", "missing", [
                    f"no draft was deposited from release {version_tag}"]))
                continue
            try:
                pid = get_persistent_id(entry)
                resp = self.session.get(
                    self._url("/datasets/:persistentId/versions/:latest"),
                    params={"persistentId": pid}, headers=self._headers(), timeout=30)
                resp.raise_for_status()
                version = resp.json()["data"]
            except (RequestException, ValueError, KeyError, TypeError) as exc:
                checks.append(DraftCheck(key, str(entry.get("persistent_id", "")),
                                         "unreadable", [str(exc)]))
                continue
            if version.get("versionState") != "DRAFT":
                checks.append(DraftCheck(key, pid, "published"))
                continue
            with contextlib.redirect_stderr(io.StringIO()):  # the deposit reported it
                sent = _dataset_to_dataverse_metadata(
                    dmp, dataset, version_tag, organization=organization,
                    licences=licences)["datasetVersion"]
            found = differences(_comparable(sent, sent), _comparable(version, sent))
            checks.append(DraftCheck(key, pid, "differs" if found else "matches", found))
        return checks

    #: How many times, and how many seconds apart, publish_draft reads a dataset
    #: whose publication Dataverse finishes in the background: two minutes.
    publish_reads = 60
    publish_poll = 2.0

    def publish_draft(self, record: str) -> str:
        """Publish one draft as a major version and return its persistent id.

        This cannot be undone. A dataset in a collection that is itself
        unpublished cannot be published, and the server says so.

        An installation that runs a workflow before publishing answers 202 and
        finishes in the background, as demo.dataverse.org (6.13.1) does. The
        dataset then counts as published only once its latest version reads as
        released.
        """
        try:
            resp = self.session.post(
                self._url("/datasets/:persistentId/actions/:publish"),
                params={"persistentId": record, "type": "major"},
                headers=self._headers(), timeout=60)
            resp.raise_for_status()
        except RequestException as exc:
            raise PublishError(f"Dataverse did not publish draft {record}: {exc}", {}) from exc
        if resp.status_code == 202:
            self._wait_until_released(record)
        return record

    def _wait_until_released(self, record: str) -> None:
        seen = ""
        for attempt in range(self.publish_reads):
            if attempt:
                time.sleep(self.publish_poll)
            try:
                resp = self.session.get(
                    self._url("/datasets/:persistentId/versions/:latest"),
                    params={"persistentId": record}, headers=self._headers(), timeout=30)
                resp.raise_for_status()
                state = resp.json()["data"]["versionState"]
            except (RequestException, ValueError, KeyError, TypeError) as exc:
                seen = f"it could not be read ({exc})"
                continue
            if state == "RELEASED":
                return
            seen = f"its latest version is still {state}"
        waited = self.publish_reads * self.publish_poll
        raise PublishError(
            f"Dataverse accepted the publication of {record} and finishes it in the "
            f"background, but after {waited:.0f} s {seen}. Run publish again later: "
            f"a dataset published by then is reported as already public.", {})

    def refusals(self, dmp: Any, *, only_datasets: set[str] | None = None) -> dict[str, str]:
        """The datasets this installation could receive only degraded, with the reason.

        The CLI asks before depositing anything, so that the policy's admission
        mode decides what happens to them, not the deposit loop part-way through.
        """
        from ..state import dataset_key
        out: dict[str, str] = {}
        for dataset in getattr(dmp, "dataset", None) or []:
            key = dataset_key(dataset)
            if not key or (only_datasets is not None and key not in only_datasets):
                continue
            ref = unlisted_licence(dataset, self._licences())
            if ref:
                out[key] = (f"the installation does not list its licence {ref!r}, so "
                            f"the record could not carry it")
        return out

    def deposit_dmp(self, dmp: Any, state: dict[str, dict],
                    version_tag: str,
                    policy_version: str = "unversioned",
                    *, organization: dict | None = None,
                    link_to_plan: bool = False,
                    only_datasets: set[str] | None = None) -> dict[str, dict]:
        """Deposit each admitted dataset of the plan as a Dataverse draft.

        A dataset already in ``state`` gets its draft version updated, and any
        other is created. Returns the new state, whose entries record the
        persistent id with the plan and policy versions.
        """
        from ..state import dataset_key, persistent_id as get_persistent_id

        updated_state = dict(state)
        licences = self._licences()

        for dataset in getattr(dmp, "dataset", None) or []:
            key = dataset_key(dataset)
            if not key:
                print("  [skip] dataset has no dataset_id.identifier — skipping to "
                      "avoid state key collision.", file=sys.stderr)
                continue
            if only_datasets is not None and key not in only_datasets:
                print(f"  [held] {key} did not pass policy; not deposited.",
                      file=sys.stderr)
                continue
            # The CLI has already held such a dataset back (see refusals). Any
            # other caller is refused here.
            ref = unlisted_licence(dataset, licences)
            if ref:
                raise PublishError(
                    f"Dataset {key!r} declares the licence {ref!r}, which "
                    f"{self.server} does not list; it was not deposited.",
                    updated_state)
            metadata = _dataset_to_dataverse_metadata(dmp, dataset, version_tag,
                                                      organization=organization,
                                                      licences=licences)
            title = metadata["datasetVersion"]["metadataBlocks"]["citation"]["fields"][0]["value"]

            # As for Zenodo, the state file decides update or create, and an
            # entry without a persistent id raises instead of creating a second
            # dataset.
            try:
                if key in state:
                    pid = get_persistent_id(state[key])
                    self._update_dataset(pid, metadata)
                    action = "draft updated"
                else:
                    pid = self._create_dataset(metadata)
                    action = "draft created"
            except PublishError as exc:
                raise PublishError(
                    str(exc), {**updated_state, **(exc.partial_state or {})}) from exc
            except RequestException as exc:
                raise PublishError(
                    f"Network error depositing '{title}' to Dataverse: {exc}",
                    updated_state,
                ) from exc

            updated_state[key] = {
                "persistent_id": pid,
                "policy_version": policy_version,
                "plan_version": version_tag,
            }
            print(f"  [{action}] {title} → pid={pid} policy={policy_version}",
                  file=sys.stderr)

        return updated_state
