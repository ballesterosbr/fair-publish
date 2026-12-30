"""
Zenodo adapter.

Deposits each dataset of a validated maDMP as a Zenodo draft: a new record,
or a new version of the record the state file names (zenodo_state.json maps
each dataset identifier to a deposition id). ``fair-publish publish`` then
publishes each draft that still matches what was deposited.

Field mapping (RDA maDMP v1.3 → Zenodo deposit metadata):
  dataset.creator, else dmp.contact and dmp.contributor → creators
  person.affiliation[].name, else the policy's          → creators[].affiliation
  dataset.title                                         → title
  dataset.description                                   → description
  dataset.keyword, free text                            → keywords
  dataset.keyword, vocabulary terms                     → subjects
  dataset.distribution[].data_access, most restrictive  → access_right
  dataset.distribution[].license, first declared        → license (SPDX id)
  dataset.related_identifier                            → related_identifiers
  dmp.dmp_id.identifier, opt-in                         → related_identifiers
  dmp.project[].funding, awards Zenodo lists            → grants
  release tag, injected                                 → version
  "dataset", injected                                   → upload_type
"""

from __future__ import annotations
import contextlib
import copy
import io
import os
import re
import sys
from typing import Any
from urllib.parse import quote

import requests
from requests.exceptions import RequestException

from . import DraftCheck, PublishError, differences, injected_notes, policy_affiliation
from .. import terms
from ..grants import grants as plan_grants
from ..people import FROM_PLAN, affiliation_names, orcids, record_creators

ZENODO_API = "https://zenodo.org/api"
ZENODO_SANDBOX_API = "https://sandbox.zenodo.org/api"

# Zenodo expects SPDX IDs; CC URLs need remapping
_CC_URL_TO_SPDX = {
    "by/4.0": "CC-BY-4.0",
    "by-sa/4.0": "CC-BY-SA-4.0",
    "by-nc/4.0": "CC-BY-NC-4.0",
    "publicdomain/zero/1.0": "CC0-1.0",
    "zero/1.0": "CC0-1.0",
}
#: ``restricted`` arrived in v1.3 to replace ``shared``, which the standard
#: deprecates but still accepts; both mean Zenodo's restricted access.
_ACCESS_MAP = {"open": "open", "restricted": "restricted", "shared": "restricted",
               "closed": "closed"}

#: Zenodo keeps a license under its SPDX id, but the legacy deposit API, which
#: this adapter uses, returns some of them under an older name: CC0-1.0 comes
#: back as cc-zero and MIT as mit-license. Each older name, with the id it
#: stands for, as Zenodo's rdm_to_legacy produces them (zenodo-rdm,
#: legacy/zenodo_legacy/licenses.py and data/legacy_to_rdm_map.json).
_LEGACY_LICENSE_NAMES = {
    "apache": "apache-1.0", "apache2.0": "apache-2.0", "apgl-v3": "agpl-3.0-only",
    "apl1.0": "apl-1.0", "artistic-license-2.0": "artistic-2.0", "attribution": "aal",
    "bsd-2-clause-netbsd": "bsd-2-clause", "bsd-license": "bsd-1-clause",
    "bsl1.0": "bsl-1.0", "ca-tosl1.1": "catosl-1.1", "canada-crown": "ogl-canada-2.0",
    "cc-by": "cc-by-1.0", "cc-by-sa": "cc-by-sa-1.0", "cc-nc": "cc-by-nc-2.0",
    "cc-zero": "cc0-1.0", "cddl1": "cddl-1.0", "cpal_1.0": "cpal-1.0",
    "cuaoffice": "cua-opl-1.0", "ecl2": "ecl-2.0", "eclipse-1.0": "epl-1.0",
    "eiffel": "efl-1.0", "fal": "lal-1.2", "frameworx": "frameworx-1.0",
    "gfdl": "gfdl-1.1-only", "gpl-2.0": "gpl-2.0-only", "gpl-3.0": "gpl-3.0-only",
    "ibmpl": "ipl-1.0", "intel-osl": "intel", "ipafont": "ipa", "isc-license": "isc",
    "lgpl-2.1": "lgpl-2.1-only", "lgpl-3.0": "lgpl-3.0-only", "lucent1.02": "lpl-1.02",
    "mit-license": "mit", "mozilla": "mpl-1.0", "mozilla1.1": "mpl-1.1",
    "nasa1.3": "nasa-1.3", "nethack": "ngpl", "nosl3.0": "nposl-3.0",
    "ntp-license": "ntp", "oclc2": "oclc-2.0", "odc-by": "odc-by-1.0",
    "odc-odbl": "odbl-1.0", "odc-pddl": "pddl-1.0", "openfont": "ofl-1.0",
    "opengroup": "ogtsl", "php": "php-3.0", "pythonpl": "python-2.0",
    "pythonsoftfoundation": "psf-2.0", "real": "rpsl-1.0", "ricohpl": "rscpl",
    "rpl1.5": "rpl-1.5", "standardml-nj": "smlnj", "sun-issl": "sissl",
    "sunpublic": "spl-1.0", "sybase": "watcom-1.0", "uk-ogl": "ogl-uk-1.0",
    "uoi-ncsa": "ncsa", "ver2_eiffel": "efl-2.0", "vovidapl": "vsl-1.0",
    "zlib-license": "zlib", "zpl": "zpl-1.1",
}


# ---------------------------------------------------------------------------
# Metadata mapping
# ---------------------------------------------------------------------------

def _enum_tail(value: Any) -> str:
    """Normalize madmpy enum strings like 'dataaccess.open' → 'open'."""
    s = str(value or "").lower().strip()
    return s.split(".")[-1] if "." in s else s


def _license_id(license_ref: str) -> str:
    """Map a license_ref (URL or SPDX id) to a Zenodo-recognized SPDX id."""
    ref = license_ref.lower()
    for fragment, spdx in _CC_URL_TO_SPDX.items():
        if fragment in ref:
            return spdx
    # Try extracting the SPDX id from a spdx.org URL or plain string
    m = re.search(r"spdx\.org/licenses/([^/\s]+)", ref, re.I)
    if m:
        return m.group(1).rstrip("/")
    # Last segment of a URL as fallback
    m2 = re.search(r"/([^/\s]+?)/?$", ref)
    return (m2.group(1) if m2 else license_ref).lower()


#: The access right of a distribution that declares none, or one Zenodo does
#: not know. The adapter never widens access because the plan left a field empty.
UNDECLARED_ACCESS = "closed"


#: From most to least restrictive. A record carries one access right, so a
#: dataset whose distributions disagree gets the most restrictive of them.
_RESTRICTIVENESS = ["closed", "restricted", "open"]


def _access_right(distributions: list, dataset_title: str) -> str:
    """The record's access right: the strictest distribution's, closed if undeclared.

    A dataset need not declare any distribution, and a policy may relax
    ``AccessRightsStated`` to a warning, so the adapter itself fails closed.
    Each substitution is reported, so the curator knows the plan did not say it.
    """
    if not distributions:
        print(f"  [access] {dataset_title!r}: no distribution declared; "
              f"depositing as {UNDECLARED_ACCESS!r}.", file=sys.stderr)
        return UNDECLARED_ACCESS

    resolved = []
    for dist in distributions:
        declared = _enum_tail(getattr(dist, "data_access", None) if dist else None)
        mapped = _ACCESS_MAP.get(declared) if declared else None
        if mapped is None:
            reason = "not declared" if not declared else f"unrecognised ({declared!r})"
            print(f"  [access] {dataset_title!r}: data_access {reason} on one "
                  f"distribution; treating it as {UNDECLARED_ACCESS!r}.",
                  file=sys.stderr)
            mapped = UNDECLARED_ACCESS
        resolved.append(mapped)

    strictest = min(resolved, key=_RESTRICTIVENESS.index)
    if len(set(resolved)) > 1:
        print(f"  [access] {dataset_title!r}: distributions declare "
              f"{sorted(set(resolved))}; Zenodo records carry one access right, "
              f"depositing the most restrictive ({strictest!r}).", file=sys.stderr)
    return strictest


def _build_creator(person: Any, organization: dict | None = None) -> dict:
    """A Zenodo creator entry.

    The affiliation comes from the plan, or from the policy's organization for
    a person the plan gives none. Zenodo takes one affiliation string per
    creator, so several are joined, and an organization identifier such as a
    ROR has no field to go to.
    """
    entry: dict = {"name": getattr(person, "name", "Unknown")}
    found = orcids(person)
    if found:
        entry["orcid"] = found[0]
    affiliation = "; ".join(affiliation_names(person)) or policy_affiliation(
        person, organization)
    if affiliation:
        entry["affiliation"] = affiliation
    return entry


def _creators(dmp: Any, dataset: Any, title: str,
              organization: dict | None = None) -> list[dict]:
    """The record's creators: the dataset's own, or else the plan's people.

    Zenodo requires at least one creator. A dataset that names none is credited
    to the plan's contact and contributors, and the substitution is reported,
    since nothing in the plan says they created this dataset.
    """
    people, source = record_creators(dmp, dataset)
    if source == FROM_PLAN and people:
        print(f"  [creators] {title!r}: the dataset names no creator; crediting "
              f"the plan's contact and contributors.", file=sys.stderr)
    return [_build_creator(person, organization) for person in people] \
        or [{"name": "Unknown"}]


#: The subject scheme sent for each vocabulary terms.py recognizes; Zenodo
#: keeps these names as given. Any other web address becomes a subject under
#: the generic "url" scheme.
_SUBJECT_SCHEMES = {
    terms.SNOMED_CT.name: "snomed-ct",
    terms.MESH.name: "mesh",
    terms.OBO.name: "obo",
    terms.EDAM.name: "edam",
}


def _split_keywords(keywords: list[str]) -> tuple[list[str], list[dict]]:
    """Separate free-text keywords from controlled terms.

    Zenodo keeps a keyword as a plain string, and a subject as a term with its
    identifier and scheme. Terms are recognized by terms.py, as the rules
    recognize them, so a code a rule accepts ('SNOMED:73211009') is sent as a
    subject with the concept's URI, and not as a free keyword.
    """
    free: list[str] = []
    subjects: list[dict] = []
    for raw in keywords:
        text = str(raw).strip()
        if not text:
            continue
        found = terms.term(text)
        if found is not None:
            subjects.append({"term": text, "identifier": found.uri,
                             "scheme": _SUBJECT_SCHEMES[found.vocabulary.name]})
        elif terms.is_uri(text):
            subjects.append({"term": text, "identifier": text, "scheme": "url"})
        else:
            free.append(text)
    return free, subjects


def _record_licence(distributions: list, dataset_title: str) -> str:
    """The record's license, the first a distribution declares.

    Zenodo carries a single license per record, so distributions that disagree
    are reported.
    """
    refs = [str(getattr(lic, "license_ref", "") or "")
            for dist in distributions if dist is not None
            for lic in (getattr(dist, "license", None) or [])]
    refs = [r for r in refs if r]
    if not refs:
        return ""
    ids = [_license_id(r) for r in refs]
    if len(set(ids)) > 1:
        print(f"  [licence] {dataset_title!r}: distributions declare different "
              f"licences {sorted(set(ids))}; Zenodo records carry one, depositing "
              f"{ids[0]!r}.", file=sys.stderr)
    return ids[0]


#: Identifier schemes Zenodo accepts for a related identifier; "other" is not one.
_ZENODO_SCHEMES = {"ark", "arxiv", "doi", "handle", "isbn", "issn",
                   "pmid", "purl", "url", "urn", "w3id"}

#: The relation types Zenodo's deposit API accepts, spelled as its documentation
#: spells them ("isOriginalFormof" included). Plans use DataCite's capitalized
#: names ("IsSupplementTo"), so the match ignores case. A DataCite type missing
#: here (HasVersion, IsPublishedIn, ...) is reported and not sent.
_ZENODO_RELATIONS = {relation.lower(): relation for relation in (
    "isCitedBy", "cites", "isSupplementTo", "isSupplementedBy", "isContinuedBy",
    "continues", "isDescribedBy", "describes", "hasMetadata", "isMetadataFor",
    "isNewVersionOf", "isPreviousVersionOf", "isPartOf", "hasPart",
    "isReferencedBy", "references", "isDocumentedBy", "documents",
    "isCompiledBy", "compiles", "isVariantFormOf", "isOriginalFormof",
    "isIdenticalTo", "isAlternateIdentifier", "isReviewedBy", "reviews",
    "isDerivedFrom", "isSourceOf", "requires", "isRequiredBy", "isObsoletedBy",
    "obsoletes")}


def _zenodo_scheme(declared_type: Any, identifier: str) -> str:
    """The plan's identifier type if Zenodo knows it, else one read off the value."""
    scheme = _enum_tail(declared_type)
    if scheme in _ZENODO_SCHEMES:
        return scheme
    if identifier.startswith("http"):
        return "url"
    if identifier.startswith("10."):
        return "doi"
    return ""


def _related_identifiers(dmp: Any, dataset: Any, title: str,
                         link_to_plan: bool) -> list[dict]:
    """The dataset's declared relations, plus the opt-in link back to the plan."""
    related: list[dict] = []
    for item in getattr(dataset, "related_identifier", None) or []:
        identifier = str(getattr(item, "identifier", "") or "").strip()
        declared = str(getattr(item, "relation_type", "") or "").strip()
        relation = _ZENODO_RELATIONS.get(declared.lower())
        scheme = _zenodo_scheme(getattr(item, "type", ""), identifier)
        if identifier and relation and scheme:
            related.append({"identifier": identifier, "relation": relation,
                            "scheme": scheme})
            continue
        reason = ("it is empty" if not identifier else
                  f"Zenodo has no relation type {declared!r}" if not relation else
                  "Zenodo recognises no scheme for it")
        print(f"  [related] {title!r}: related identifier {identifier!r} not "
              f"sent, because {reason}.", file=sys.stderr)

    # Opt-in: sent by default, it would give every record a related identifier
    # with no related work behind it.
    dmp_id = getattr(dmp, "dmp_id", None)
    dmp_identifier = str(getattr(dmp_id, "identifier", "") or "")
    scheme = _zenodo_scheme(getattr(dmp_id, "type", ""), dmp_identifier)
    if link_to_plan and dmp_identifier and scheme:
        related.append({"identifier": dmp_identifier,
                        "relation": "isDocumentedBy", "scheme": scheme})
    return related


#: What a plan may put before a Crossref Funder ID, which Zenodo wants bare.
_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:)", re.I)


def _grant_ids(dmp: Any) -> list[str]:
    """The plan's awarded grants as ``<Crossref Funder ID>::<award number>``.

    That is the only form the deposit API takes, so a grant with another funder
    identifier or with no number is left out. ``unsent_grants`` reports those,
    and asks Zenodo about the rest before each deposit.
    """
    ids: list[str] = []
    for grant in plan_grants(dmp):
        if grant.funder_type == "fundref" and grant.funder and grant.number:
            grant_id = f"{_DOI_PREFIX.sub('', grant.funder)}::{grant.number}"
            if grant_id not in ids:
                ids.append(grant_id)
    return ids


#: Elements this adapter writes only under a condition it checks at deposit.
#: delivery.py reports them when a rule reads one, as it reports the elements
#: no adapter writes: the rule can pass while the record lacks the evidence.
CONDITIONAL_WRITES = {
    "dmp.project[].funding": (
        "only for a grant Zenodo's award vocabulary lists under the number the "
        "plan gives: at deposit, any other grant is left out of the record and "
        "reported"),
}

#: The fields this adapter writes that no element of the plan determines, and
#: where each value comes from. They are printed with each previewed record,
#: and a test checks this list against the mapping (delivery.undetermined).
INJECTED_WRITES = {
    "upload_type": ("every record gets it, since each is one dataset of the plan and "
                    "the plan's dataset.type has no counterpart among Zenodo's "
                    "upload types"),
    "version": ("it is the release tag the deposit is made for, and none is sent "
                "without one, since the standard defines no version for a dataset"),
}


def _dataset_to_zenodo_metadata(dmp: Any, dataset: Any, version_tag: str,
                                *, organization: dict | None = None,
                                link_to_plan: bool = False) -> dict:
    organization = organization or {}
    title = str(getattr(dataset, "title", "Untitled"))
    creators = _creators(dmp, dataset, title, organization)
    distributions = list(getattr(dataset, "distribution", None) or [])
    license_id = _record_licence(distributions, title)
    free_keywords, subjects = _split_keywords(
        [str(k) for k in (getattr(dataset, "keyword", None) or [])])

    meta: dict = {
        "upload_type": "dataset",
        "title": title,
        "description": str(getattr(dataset, "description", "") or ""),
        "creators": creators,
        "keywords": free_keywords,
        "access_right": _access_right(distributions, title),
    }
    if version_tag:
        meta["version"] = version_tag
    if subjects:
        meta["subjects"] = subjects
    if license_id:
        meta["license"] = license_id
    related = _related_identifiers(dmp, dataset, title, link_to_plan)
    if related:
        meta["related_identifiers"] = related
    grant_ids = _grant_ids(dmp)
    if grant_ids:
        meta["grants"] = [{"id": grant_id} for grant_id in grant_ids]

    return meta


def _normalised(metadata: dict) -> dict:
    """Metadata in the form Zenodo stores it, so a stored draft compares equal.

    Zenodo lower-cases the license id (CC-BY-4.0 becomes cc-by-4.0), returns
    some licenses under an older name (CC0-1.0 as cc-zero), and drops the
    resolver of a DOI related identifier (https://doi.org/10.1371/x becomes
    10.1371/x).
    """
    m = copy.deepcopy(metadata)
    if "license" in m:
        lic = m["license"]
        lic = str(lic.get("id", "") if isinstance(lic, dict) else lic).lower()
        m["license"] = _LEGACY_LICENSE_NAMES.get(lic, lic)
    for rel in m.get("related_identifiers") or []:
        if str(rel.get("scheme", "")).lower() == "doi":
            rel["identifier"] = _DOI_PREFIX.sub("", str(rel.get("identifier", "")))
    return m


def _is_published(deposition: dict) -> bool:
    """Whether a deposition is public. Only a published one takes a new version."""
    return bool(deposition.get("submitted")) or deposition.get("state") == "done"


def _as_drafted(deposition: dict) -> dict:
    """A draft's metadata without the fields Zenodo fills in itself.

    The reserved DOI is always dropped. The publisher and the publication date
    are dropped only while they hold Zenodo's defaults ("Zenodo" and the day the
    draft was created), so a hand edit to either is still reported.
    """
    found = copy.deepcopy(deposition.get("metadata") or {})
    found.pop("prereserve_doi", None)
    if found.get("imprint_publisher") == "Zenodo":
        found.pop("imprint_publisher")
    if found.get("publication_date") == str(deposition.get("created", ""))[:10]:
        found.pop("publication_date")
    return _normalised(found)


def preview_dmp(dmp: Any, version_tag: str,
                *, organization: dict | None = None,
                link_to_plan: bool = False,
                only_datasets: set[str] | None = None) -> list[dict]:
    """What a deposit would send, without sending it or needing a token.

    This lets the mapping be reviewed, in a pull request for instance, before
    any record exists.
    """
    from ..state import dataset_key

    out: list[dict] = []
    for dataset in getattr(dmp, "dataset", None) or []:
        key = dataset_key(dataset)
        if not key or (only_datasets is not None and key not in only_datasets):
            continue
        record = {
            "target": "zenodo",
            "dataset_id": key,
            "metadata": _dataset_to_zenodo_metadata(
                dmp, dataset, version_tag,
                organization=organization, link_to_plan=link_to_plan),
        }
        notes = injected_notes(record["metadata"], INJECTED_WRITES)
        # Asking the award vocabulary takes a request, and previewing takes none.
        if record["metadata"].get("grants"):
            notes.append(
                "Zenodo takes a grant only if its award vocabulary lists it under "
                "this number. At deposit each one is looked up, and one it does "
                "not list is left out and reported.")
        if notes:
            record["notes"] = notes
        out.append(record)
    return out


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------

class ZenodoAdapter:
    def __init__(self, token: str | None = None, sandbox: bool = False,
                 session: Any = None):
        """``session`` sends the requests, ``requests`` by default. The tests pass
        a fake one, for instance to fail a request part-way through a plan."""
        self.token = token or os.environ.get("ZENODO_TOKEN", "")
        self.base = ZENODO_SANDBOX_API if sandbox else ZENODO_API
        self.session = session if session is not None else requests
        if not self.token:
            raise ValueError("ZENODO_TOKEN environment variable is not set.")

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json"}

    def _upload_placeholder(self, dep_id: int) -> None:
        """Upload a minimal placeholder file so Zenodo can publish."""
        content = (
            "This record was deposited by the fair-publish pipeline.\n"
            "It contains metadata only — actual data files are managed separately.\n"
        ).encode()
        headers = {"Authorization": f"Bearer {self.token}"}
        resp = self.session.post(
            f"{self.base}/deposit/depositions/{dep_id}/files",
            headers=headers,
            data={"name": "README.txt"},
            files={"file": ("README.txt", content, "text/plain")},
            timeout=30,
        )
        resp.raise_for_status()

    def _create_draft(self, metadata: dict) -> dict:
        """Create a new Zenodo draft deposition without publishing it."""
        resp = self.session.post(f"{self.base}/deposit/depositions",
                             json={}, headers=self._headers(), timeout=30)
        resp.raise_for_status()
        dep = resp.json()
        dep_id = dep["id"]

        resp = self.session.put(f"{self.base}/deposit/depositions/{dep_id}",
                            json={"metadata": metadata},
                            headers=self._headers(), timeout=30)
        resp.raise_for_status()
        dep = resp.json()

        self._upload_placeholder(dep_id)

        prereserved_doi = (dep.get("metadata", {})
                           .get("prereserve_doi", {})
                           .get("doi", ""))
        return {"id": str(dep_id), "doi": prereserved_doi}

    def _deposition(self, record: str) -> dict:
        """A deposition as Zenodo holds it now, draft or published."""
        resp = self.session.get(f"{self.base}/deposit/depositions/{record}",
                                headers=self._headers(), timeout=30)
        resp.raise_for_status()
        return resp.json()

    def _update_draft(self, record: str, metadata: dict) -> dict:
        """Replace the metadata of a draft that is not public yet."""
        resp = self.session.put(f"{self.base}/deposit/depositions/{record}",
                                json={"metadata": metadata},
                                headers=self._headers(), timeout=30)
        resp.raise_for_status()
        dep = resp.json()
        prereserved_doi = (dep.get("metadata", {})
                           .get("prereserve_doi", {})
                           .get("doi", ""))
        return {"id": str(record), "doi": prereserved_doi}

    def _new_version_draft(self, record_id: str, metadata: dict) -> dict:
        """Add a new draft version to an existing published record.

        record_id must be the Zenodo deposition ID of a *published* record;
        deposit_dmp checks that first, and updates a draft in place instead.
        """
        resp = self.session.post(
            f"{self.base}/deposit/depositions/{record_id}/actions/newversion",
            headers=self._headers(), timeout=30)
        resp.raise_for_status()
        latest_draft = resp.json().get("links", {}).get("latest_draft", "")
        if not latest_draft:
            raise PublishError(
                f"Zenodo did not return latest_draft link for record {record_id}",
                {},
            )
        new_id = latest_draft.rstrip("/").split("/")[-1]

        resp = self.session.put(f"{self.base}/deposit/depositions/{new_id}",
                            json={"metadata": metadata},
                            headers=self._headers(), timeout=30)
        resp.raise_for_status()
        dep = resp.json()

        prereserved_doi = (dep.get("metadata", {})
                           .get("prereserve_doi", {})
                           .get("doi", ""))
        return {"id": str(new_id), "doi": prereserved_doi}

    def _award_listed(self, grant_id: str) -> tuple[bool, list[str]]:
        """Whether Zenodo's award vocabulary lists the grant, and what it lists
        under the same number with a suffix, such as an NIH project by year."""
        doi, number = grant_id.split("::", 1)
        resp = self.session.get(f"{self.base}/funders",
                                params={"q": f'identifiers.identifier:"{doi}"', "size": 1},
                                timeout=30)
        resp.raise_for_status()
        hits = (resp.json().get("hits") or {}).get("hits") or []
        if not hits:
            return False, []
        funder = hits[0]["id"]
        resp = self.session.get(f"{self.base}/awards/{quote(f'{funder}::{number}', safe=':')}",
                                timeout=30)
        if resp.status_code == 200:
            return True, []
        if resp.status_code != 404:
            resp.raise_for_status()
        escaped = re.sub(r'([+\-!(){}\[\]^"~*?:\\/\s&|])', r"\\\1", number)
        resp = self.session.get(f"{self.base}/awards",
                                params={"q": f"number:{escaped}*", "size": 20}, timeout=30)
        if resp.status_code != 200:
            return False, []
        similar = [hit.get("number", "") for hit in (resp.json().get("hits") or {}).get("hits") or []
                   if (hit.get("funder") or {}).get("id") == funder]
        return False, sorted(n for n in similar if n)

    def unsent_grants(self, dmp: Any) -> dict[str, str]:
        """The plan's awarded grants this deposit leaves out, each with the reason.

        Zenodo rejects a whole deposit that names an award its vocabulary does
        not list, so each grant is looked up first. One it does not list is left
        out, not rewritten to a similar number the vocabulary has (an NIH project
        by budget year, such as 5R01AI133749-05), since the plan does not say it.
        """
        unsent: dict[str, str] = {}
        mapped = _grant_ids(dmp)
        for grant in plan_grants(dmp):
            if not (grant.funder_type == "fundref" and grant.funder and grant.number):
                label = " ".join(x for x in (grant.funder, grant.number) if x)
                unsent[label] = ("Zenodo's deposit API takes a grant only as a Crossref "
                                 "Funder ID with an award number")
        for grant_id in mapped:
            try:
                listed, similar = self._award_listed(grant_id)
            except (RequestException, ValueError, KeyError) as exc:
                unsent[grant_id] = (f"Zenodo's award vocabulary could not be asked "
                                    f"({exc}), and a deposit naming an award it does "
                                    f"not list is rejected whole")
                continue
            if not listed:
                unsent[grant_id] = (
                    "Zenodo's award vocabulary does not list it"
                    + (f"; under this number it lists {', '.join(similar)}" if similar else ""))
        return unsent

    def _metadata(self, dmp: Any, dataset: Any, version_tag: str, *,
                  organization: dict | None, link_to_plan: bool,
                  unsent: dict[str, str]) -> dict:
        """What a deposit sends for one dataset: the mapping, less the grants
        Zenodo's vocabulary does not list (``unsent_grants``)."""
        metadata = _dataset_to_zenodo_metadata(
            dmp, dataset, version_tag,
            organization=organization, link_to_plan=link_to_plan)
        sent_grants = [g for g in metadata.pop("grants", []) if g["id"] not in unsent]
        if sent_grants:
            metadata["grants"] = sent_grants
        return metadata

    def check_drafts(self, dmp: Any, state: dict[str, dict], version_tag: str,
                     *, organization: dict | None = None,
                     link_to_plan: bool = False,
                     only_datasets: set[str] | None = None) -> list[DraftCheck]:
        """Compare each draft this release deposited with what the deposit sent.

        What was sent is recomputed from the plan. Anyone with access to a draft
        can edit it before it is published, and such an edit has not passed the
        policy. A dataset whose state entry comes from another release has no
        draft from this one.
        """
        from ..state import dataset_key, record_id as get_record_id

        unsent = self.unsent_grants(dmp)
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
                record = get_record_id(entry)
                deposition = self._deposition(record)
            except (RequestException, ValueError) as exc:
                checks.append(DraftCheck(key, str(entry.get("record_id", "")),
                                         "unreadable", [str(exc)]))
                continue
            if _is_published(deposition):
                checks.append(DraftCheck(key, record, "published"))
                continue
            with contextlib.redirect_stderr(io.StringIO()):  # the deposit reported it
                sent = self._metadata(dmp, dataset, version_tag,
                                      organization=organization,
                                      link_to_plan=link_to_plan, unsent=unsent)
            found = differences(_normalised(sent), _as_drafted(deposition))
            checks.append(DraftCheck(key, record, "differs" if found else "matches", found))
        return checks

    def publish_draft(self, record: str) -> str:
        """Publish one draft and return its DOI. This cannot be undone."""
        try:
            resp = self.session.post(
                f"{self.base}/deposit/depositions/{record}/actions/publish",
                headers=self._headers(), timeout=60)
            resp.raise_for_status()
            body = resp.json()
        except (RequestException, ValueError) as exc:
            raise PublishError(f"Zenodo did not publish draft {record}: {exc}", {}) from exc
        return str(body.get("doi") or (body.get("metadata") or {}).get("doi") or record)

    def refusals(self, dmp: Any, *, only_datasets: set[str] | None = None) -> dict[str, str]:
        """The datasets Zenodo could only receive degraded; none is known.

        Part of the adapter interface (see the Dataverse adapter): the CLI asks
        every target before it deposits anything.
        """
        return {}

    def deposit_dmp(self, dmp: Any, state: dict[str, dict],
                    version_tag: str,
                    policy_version: str = "unversioned",
                    *, organization: dict | None = None,
                    link_to_plan: bool = False,
                    only_datasets: set[str] | None = None) -> dict[str, dict]:
        """Deposit each admitted dataset of the plan as a Zenodo draft.

        A dataset already in ``state`` gets a new version of its record, or an
        update while that record is still a draft. Returns the new state, whose
        entries record the deposition id with the plan and policy versions.
        """
        from ..state import dataset_key, record_id as get_record_id

        updated_state = dict(state)
        # The grants are the plan's, so they are looked up once for all its datasets.
        unsent = self.unsent_grants(dmp)
        for grant, why in unsent.items():
            print(f"  [grant not sent] {grant}: {why}. No record of this plan will "
                  f"name it.", file=sys.stderr)

        for dataset in getattr(dmp, "dataset", None) or []:
            key = dataset_key(dataset)
            if not key:
                print("  [skip] dataset has no dataset_id.identifier — skipping to "
                      "avoid state key collision.", file=sys.stderr)
                continue
            # The admitted subset under per-dataset admission; None under atomic
            # admission, where the release passed as a whole.
            if only_datasets is not None and key not in only_datasets:
                print(f"  [held] {key} did not pass policy; not deposited.",
                      file=sys.stderr)
                continue

            metadata = self._metadata(dmp, dataset, version_tag,
                                      organization=organization,
                                      link_to_plan=link_to_plan, unsent=unsent)

            try:
                if key in state:
                    # Zenodo versions only a published record. A draft of the
                    # previous release, unpublished or held by `publish`, is
                    # updated in place, which is how a held draft is corrected.
                    record = get_record_id(state[key])
                    if _is_published(self._deposition(record)):
                        result = self._new_version_draft(record, metadata)
                        action = "new draft version"
                    else:
                        result = self._update_draft(record, metadata)
                        action = "draft updated"
                else:
                    result = self._create_draft(metadata)
                    action = "draft created"
            except PublishError as exc:
                # An error raised further down carries an empty partial state,
                # and the caller writes it over the state file, so the record
                # ids already known are added here.
                raise PublishError(
                    str(exc), {**updated_state, **(exc.partial_state or {})}) from exc
            except RequestException as exc:
                raise PublishError(
                    f"Network error depositing '{metadata['title']}': {exc}",
                    updated_state,
                ) from exc

            dep_id = result["id"]
            doi = result.get("doi", "(reserved after publish)")
            # A record comes from a plan release judged by a policy version.
            updated_state[key] = {"record_id": dep_id,
                                  "policy_version": policy_version,
                                  "plan_version": version_tag}
            print(f"  [{action}] {metadata['title']} → id={dep_id} doi={doi} "
                  f"policy={policy_version}",
                  file=sys.stderr)

        return updated_state
