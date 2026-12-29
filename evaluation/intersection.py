"""
What a check before deposit can enforce, measured against the RDA FAIR Data
Maturity Model.

A check before deposit can enforce a requirement only if it is (Table 2 of the
paper)

  1. checkable: a property of one record's metadata, not of the repository or
     of the data files;
  2. expressible: the plan (the maDMP) has an element for the evidence;
  3. accepted: the target repository's deposit API has a field for it.

The requirements are the 41 indicators of the RDA FAIR Data Maturity Model
(FDMM, v1.00, 2020, doi:10.15497/rda00050), with the identifier, wording and
priority it gives each one. The first condition sorts them into three scopes:
platform (what the repository provides alike for every record), data (the
content of the files) and record (what one record's metadata says). Only the
record indicators go on to the other two conditions.

maDMP paths are resolved against the normative JSON Schema of each version of
the standard (schemas/), never against a library that implements it. resolve()
follows $ref, oneOf and arrays, and records whether each step is required.
RO-Crate, Zenodo's legacy deposit API and Dataverse's metadata blocks are
encoded by hand from their specifications, with a note per indicator. That
Zenodo's legacy API stores subjects and typed related identifiers was confirmed
in its sandbox (probes/zenodo_subjects/2026-12-15/).

A maDMP cell takes one of these values:

  ok          the element exists per dataset, and a rule over it can fail;
  plan-level  the element exists only once per plan, so a rule over it gives
              every dataset in the plan the same verdict;
  intent      the element names what will be done (a standard the metadata
              will follow) rather than holding evidence a check can verify;
  guaranteed  the standard requires the element at every step from the dataset
              down, and closes its set of values, so a presence rule over it
              cannot fail;
  absent      that version of the standard has none of the candidate elements.

Usage: uv run --project .. python intersection.py [--format md|csv|tex]
"""

from __future__ import annotations

import argparse
import csv
import functools
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
SCHEMAS = {v: HERE / "schemas" / f"maDMP-schema-{v}.json" for v in ("1.1", "1.2", "1.3")}
VERSIONS = tuple(SCHEMAS)
# Table 4 shows the current version and v1.1, the version of the corpus and of
# the tool's first version. v1.2 is computed too, and agrees with v1.3 on every
# record indicator (see test_intersection.py).
TABLE_VERSIONS = ("1.1", "1.3")
ARTEFACTS = VERSIONS + ("rocrate",)
TARGETS = ("zenodo", "dataverse")

PLATFORM, DATA, RECORD = "platform", "data", "record"
OK, PLAN, INTENT, GUARANTEED, ABSENT = "ok", "plan-level", "intent", "guaranteed", "absent"
ESSENTIAL, IMPORTANT, USEFUL = "Essential", "Important", "Useful"


# ── walking the normative schema ─────────────────────────────────────────────

@functools.cache
def load_schema(version: str) -> dict:
    return json.loads(SCHEMAS[version].read_text())


def _deref(node: dict, root: dict) -> dict:
    """Replace a local $ref by its target, keeping any keywords beside it."""
    seen: set[str] = set()
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if not ref.startswith("#/") or ref in seen:
            raise ValueError(f"unsupported or circular $ref: {ref}")
        seen.add(ref)
        target = root
        for part in ref[2:].split("/"):
            target = target[part]
        node = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
    return node


def _alternatives(node: dict, root: dict) -> list[tuple[dict, bool]]:
    """The schemas a value may match, each with whether it may be an empty list.

    Since v1.2 some identifiers are one object or a list of them (oneOf), and
    every version nests lists of objects. Both are flattened here, so that a
    path is walked the same way in every version.
    """
    node = _deref(node, root)
    branches = node.get("oneOf") or node.get("anyOf")
    if branches:
        return [alt for branch in branches for alt in _alternatives(branch, root)]
    if node.get("type") == "array" or "items" in node:
        may_be_empty = node.get("minItems", 0) < 1
        return [(schema, may_be_empty or empty)
                for schema, empty in _alternatives(node.get("items", {}), root)]
    return [(node, False)]


@dataclass(frozen=True)
class Resolved:
    """Where an element sits, and how far the standard constrains it."""
    level: str                      # "dataset" or "plan"
    required: tuple[bool, ...]      # per step, from inside the dataset (or the plan) down
    may_be_empty: tuple[bool, ...]  # per step: a list that may have no members
    closed: bool                    # the values of the last element form a closed set

    @property
    def guaranteed(self) -> bool:
        """Would a presence rule over this element pass for every conforming plan?

        Only if every step is required, no list on the way may be empty, and the
        value is restricted to a closed set. Requiring the last element alone is
        not enough: a required element inside an optional one can be missing, and
        a required string can be empty.
        """
        return all(self.required) and not any(self.may_be_empty) and self.closed


def resolve(path: str, version: str) -> Resolved | None:
    """Walk a dotted maDMP path through the normative schema of one version.

    Returns None when that version has no such element. A path beginning with
    `dataset` is walked from inside one dataset, since rules are evaluated per
    dataset; any other path starts at the plan.
    """
    root = load_schema(version)
    parts = path.split(".")
    level = "dataset" if parts[0] == "dataset" else "plan"
    current = _alternatives(root["properties"]["dmp"], root)
    required: list[bool] = []
    may_be_empty: list[bool] = []
    for step, part in enumerate(parts):
        holders = [schema for schema, _ in current if part in schema.get("properties", {})]
        if not holders:
            return None
        children = [alt for schema in holders
                    for alt in _alternatives(schema["properties"][part], root)]
        if not (level == "dataset" and step == 0):
            required.append(all(part in schema.get("required", []) for schema in holders))
            may_be_empty.append(any(empty for _, empty in children))
        current = children
    closed = all("enum" in schema or schema.get("type") == "boolean" for schema, _ in current)
    return Resolved(level, tuple(required), tuple(may_be_empty), closed)


# ── the FDMM indicators and their encoding ───────────────────────────────────

@dataclass(frozen=True)
class Indicator:
    id: str                  # FDMM identifier without the "RDA-" prefix
    principle: str           # FAIR sub-principle
    text: str                # the indicator as the FDMM words it
    priority: str            # Essential, Important or Useful
    scope: str               # platform, data or record
    why: str = ""            # platform and data: why a check on the record cannot reach it
    evidence: str = ""       # record: what a check on one record needs
    madmp: tuple[str, ...] = ()  # record: candidate maDMP paths
    intent: bool = False     # record: the maDMP element only names what will be done
    rocrate: str = ""        # record: where each format holds it; "" if nowhere
    zenodo: str = ""
    dataverse: str = ""
    note: str = ""


def _platform(id: str, principle: str, text: str, priority: str, why: str) -> Indicator:
    return Indicator(id, principle, text, priority, PLATFORM, why=why)


def _data(id: str, principle: str, text: str, priority: str, why: str) -> Indicator:
    return Indicator(id, principle, text, priority, DATA, why=why)


def _record(id: str, principle: str, text: str, priority: str, **encoding) -> Indicator:
    return Indicator(id, principle, text, priority, RECORD, **encoding)


_LICENCE = dict(madmp=("dataset.distribution.license.license_ref",),
                rocrate="license", zenodo="license", dataverse="license")

FDMM: tuple[Indicator, ...] = (
    # ── Findable ────────────────────────────────────────────────────────────
    _platform("F1-01M", "F1", "Metadata is identified by a persistent identifier", ESSENTIAL,
              "The repository identifies each record it publishes."),
    _platform("F1-01D", "F1", "Data is identified by a persistent identifier", ESSENTIAL,
              "The repository mints the DOI when it publishes the record; an "
              "identifier in the plan is at most a planned one."),
    _platform("F1-02M", "F1", "Metadata is identified by a globally unique identifier",
              ESSENTIAL, "As F1-01M."),
    _platform("F1-02D", "F1", "Data is identified by a globally unique identifier",
              ESSENTIAL, "As F1-01D."),
    _record("F2-01M", "F2", "Rich metadata is provided to allow discovery", ESSENTIAL,
            evidence="Description and keywords",
            madmp=("dataset.description", "dataset.keyword"),
            rocrate="description, keywords", zenodo="description, keywords",
            dataverse="dsDescription, keyword",
            note="The FDMM looks at the presence and the amount of metadata; a rule "
                 "can test both."),
    _platform("F3-01M", "F3", "Metadata includes the identifier for the data", ESSENTIAL,
              "The repository writes the identifier it mints into the record. A rule "
              "can still require the plan to name one, to link plan and record."),
    _platform("F4-01M", "F4",
              "Metadata is offered in such a way that it can be harvested and indexed",
              ESSENTIAL, "The repository exposes its records to harvesters and indexes."),
    # ── Accessible ──────────────────────────────────────────────────────────
    _record("A1-01M", "A1",
            "Metadata contains information to enable the user to get access to the data",
            IMPORTANT,
            evidence="Access conditions (open, restricted or closed)",
            madmp=("dataset.distribution.data_access",),
            rocrate="conditionsOfAccess", zenodo="access_right, access_conditions",
            dataverse="termsOfAccess",
            note="data_access is required inside a distribution, but a dataset need not "
                 "have a distribution, so a rule over it can fail. v1.3 adds 'restricted' "
                 "to its values. Dataverse restricts access per file; a deposit without "
                 "data files records the condition in the terms."),
    _platform("A1-02M", "A1", "Metadata can be accessed manually (i.e. with human intervention)",
              ESSENTIAL, "The repository's landing page."),
    _platform("A1-02D", "A1", "Data can be accessed manually (i.e. with human intervention)",
              ESSENTIAL, "The repository's landing page."),
    _platform("A1-03M", "A1", "Metadata identifier resolves to a metadata record", ESSENTIAL,
              "The identifier resolves through the repository."),
    _platform("A1-03D", "A1", "Data identifier resolves to a digital object", ESSENTIAL,
              "The identifier resolves through the repository."),
    _platform("A1-04M", "A1", "Metadata is accessed through standardised protocol", ESSENTIAL,
              "The repository serves over HTTPS."),
    _platform("A1-04D", "A1", "Data is accessible through standardised protocol", ESSENTIAL,
              "The repository serves over HTTPS."),
    _platform("A1-05D", "A1", "Data can be accessed automatically (i.e. by a computer program)",
              IMPORTANT, "The repository's API."),
    _platform("A1.1-01M", "A1.1", "Metadata is accessible through a free access protocol",
              ESSENTIAL, "HTTPS is free and open."),
    _platform("A1.1-01D", "A1.1", "Data is accessible through a free access protocol",
              IMPORTANT, "HTTPS is free and open."),
    _platform("A1.2-01D", "A1.2",
              "Data is accessible through an access protocol that supports authentication "
              "and authorisation", USEFUL,
              "Access control is the repository's."),
    _platform("A2-01M", "A2",
              "Metadata is guaranteed to remain available after data is no longer available",
              ESSENTIAL,
              "The repository's preservation policy; a plan can only state the intention."),
    # ── Interoperable ───────────────────────────────────────────────────────
    _platform("I1-01M", "I1",
              "Metadata uses knowledge representation expressed in standardised format",
              IMPORTANT,
              "The repository decides how records are serialised (DataCite, JSON-LD). "
              "The FDMM's example of controlled vocabularies for subjects is counted "
              "under I2-01M."),
    _data("I1-01D", "I1",
          "Data uses knowledge representation expressed in standardised format", IMPORTANT,
          "The format of the data files. Zenodo takes it from the files uploaded; a "
          "plan's distribution.format states an intended format, as "
          "metadata_standard_id names an intended standard."),
    _platform("I1-02M", "I1", "Metadata uses machine-understandable knowledge representation",
              IMPORTANT, "As I1-01M."),
    _data("I1-02D", "I1", "Data uses machine-understandable knowledge representation",
          IMPORTANT, "As I1-01D."),
    _record("I2-01M", "I2", "Metadata uses FAIR-compliant vocabularies", IMPORTANT,
            evidence="Keywords from a vocabulary with persistent identifiers "
                     "(e.g. MeSH or SNOMED CT URIs)",
            madmp=("dataset.keyword",),
            rocrate="keywords as DefinedTerm", zenodo="subjects",
            dataverse="keyword with keywordVocabularyURI",
            note="The rule reads the URI of each keyword; no version of the plan has "
                 "an element naming the vocabulary of a keyword. Zenodo's legacy API "
                 "stores subjects with term, identifier and scheme (sandbox, "
                 "2026-12-15)."),
    _data("I2-01D", "I2", "Data uses FAIR-compliant vocabularies", USEFUL,
          "Vocabularies used inside the data."),
    _record("I3-01M", "I3", "Metadata includes references to other metadata", IMPORTANT,
            evidence="Identifiers for people, organizations and projects "
                     "(creator ORCID, affiliation ROR, grant)",
            madmp=("dataset.creator.creator_id",
                   "dataset.creator.affiliation.affiliation_id",
                   "contact.contact_id", "contributor.contributor_id",
                   "project.funding.funder_id", "project.funding.grant_id"),
            rocrate="author, affiliation, funder by identifier",
            zenodo="creators[].orcid, grants", dataverse="authorIdentifier, grantNumber",
            note="The FDMM's own example is ORCID for people. Up to v1.1 the plan "
                 "identifies only its contact, contributors and funding, once per plan; "
                 "v1.2 adds a creator per dataset. Funding stays per plan in every "
                 "version. Zenodo's deposit API takes an affiliation by name only."),
    _data("I3-01D", "I3", "Data includes references to other data", USEFUL,
          "References inside the data."),
    _record("I3-02M", "I3", "Metadata includes references to other data", USEFUL,
            evidence="Identifiers of related data or publications",
            madmp=("dataset.related_identifier", "related_identifier"),
            rocrate="citation, isBasedOn, mentions", zenodo="related_identifiers",
            dataverse="publication, relatedDatasets",
            note="v1.1 has no related-identifier element; v1.2 adds one per dataset "
                 "and one per plan. The FDMM leaves out the link to the data the record "
                 "describes, which is F3-01M."),
    _data("I3-02D", "I3", "Data includes qualified references to other data", USEFUL,
          "References inside the data."),
    _record("I3-03M", "I3", "Metadata includes qualified references to other metadata",
            IMPORTANT,
            evidence="Creators identified and related to the dataset (person Y is the "
                     "author of dataset X)",
            madmp=("dataset.creator.creator_id", "contributor.contributor_id"),
            rocrate="author, creator", zenodo="creators, contributors[].type",
            dataverse="author, contributor with contributorType",
            note="The FDMM's own example. In v1.1 the only qualified references to "
                 "people are the plan's contributors, each with a role, once per plan."),
    _record("I3-04M", "I3", "Metadata includes qualified references to other data", USEFUL,
            evidence="Related identifiers with a relation type (e.g. IsDerivedFrom)",
            madmp=("dataset.related_identifier.relation_type",
                   "related_identifier.relation_type"),
            rocrate="isBasedOn", zenodo="related_identifiers[].relation", dataverse="",
            note="Dataverse's citation block types only links to publications "
                 "(publicationRelationType); relatedDatasets is free text. Zenodo stores "
                 "the relation as sent (sandbox, 2026-12-15)."),
    # ── Reusable ────────────────────────────────────────────────────────────
    _record("R1-01M", "R1",
            "Plurality of accurate and relevant attributes are provided to allow reuse",
            ESSENTIAL,
            evidence="Description and resource type",
            madmp=("dataset.description", "dataset.type"),
            rocrate="description, additionalType", zenodo="description, upload_type",
            dataverse="dsDescription, kindOfData",
            note="The FDMM looks at quantity and quality, against reporting guidelines; "
                 "a rule on one record can test which attributes are present, not "
                 "whether they are accurate."),
    _record("R1.1-01M", "R1.1",
            "Metadata includes information about the licence under which the data can be "
            "reused", ESSENTIAL,
            evidence="License stated", **_LICENCE,
            note="Optional in the standard (a distribution need not declare one), so a "
                 "rule over it can fail."),
    _record("R1.1-02M", "R1.1", "Metadata refers to a standard reuse licence", IMPORTANT,
            evidence="Standard license (e.g. a Creative Commons URI)", **_LICENCE,
            note="A rule compares the licence reference with a list of standard "
                 "licences. Zenodo and Dataverse take licences from lists of their own."),
    _record("R1.1-03M", "R1.1", "Metadata refers to a machine-understandable reuse licence",
            IMPORTANT,
            evidence="Machine-readable license (e.g. Creative Commons RDF)", **_LICENCE,
            note="The FDMM follows the licence link; a rule can check the reference "
                 "against licences known to publish one."),
    _record("R1.2-01M", "R1.2",
            "Metadata includes provenance information according to community-specific "
            "standards", IMPORTANT,
            evidence="Provenance in a community provenance standard",
            rocrate="Provenance Run Crate profile",
            note="No version of the plan has a provenance element; a related identifier "
                 "typed IsDerivedFrom is a fragment of it, counted under I3-04M. "
                 "Zenodo's 'method' is free text."),
    _record("R1.2-02M", "R1.2",
            "Metadata includes provenance information according to a cross-community "
            "language", USEFUL,
            evidence="Provenance in a cross-community language (e.g. PROV-O)",
            rocrate="CreateAction, mapped to PROV-O", dataverse="PROV-JSON per file",
            note="Dataverse takes W3C PROV-JSON for each file where the installation "
                 "enables provenance collection."),
    _record("R1.3-01M", "R1.3", "Metadata complies with a community standard", ESSENTIAL,
            evidence="Compliance with a community metadata standard or profile",
            madmp=("dataset.metadata.metadata_standard_id",), intent=True,
            rocrate="conformsTo a profile", dataverse="domain metadata blocks",
            note="In a plan, metadata_standard_id names the standard the dataset's "
                 "metadata will follow, and the plan is not that metadata. A crate's "
                 "conformsTo is a claim about the crate itself, which can be checked "
                 "against the profile. Zenodo has no element for conformance to a "
                 "domain standard; that it serialises every record as DataCite is a "
                 "property of the platform."),
    _data("R1.3-01D", "R1.3", "Data complies with a community standard", ESSENTIAL,
          "The data files' compliance."),
    _record("R1.3-02M", "R1.3",
            "Metadata is expressed in compliance with a machine-understandable community "
            "standard", ESSENTIAL,
            evidence="Compliance with a machine-readable community standard",
            madmp=("dataset.metadata.metadata_standard_id",), intent=True,
            rocrate="conformsTo a profile", dataverse="domain metadata blocks",
            note="As R1.3-01M."),
    _data("R1.3-02D", "R1.3",
          "Data is expressed in compliance with a machine-understandable community "
          "standard", IMPORTANT, "The data files' compliance."),
)


def record_indicators() -> list[Indicator]:
    return [i for i in FDMM if i.scope == RECORD]


# ── the three conditions ─────────────────────────────────────────────────────

def madmp_status(ind: Indicator, version: str) -> str:
    """Classify the maDMP cell of a record indicator for one version (see the header)."""
    found = [r for path in ind.madmp if (r := resolve(path, version)) is not None]
    if not found:
        return ABSENT
    if ind.intent:
        return INTENT
    per_dataset = [r for r in found if r.level == "dataset"]
    if any(not r.guaranteed for r in per_dataset):
        return OK
    return GUARANTEED if per_dataset else PLAN


def artefact_status(ind: Indicator, artefact: str) -> str:
    if artefact == "rocrate":
        return OK if ind.rocrate else ABSENT
    return madmp_status(ind, artefact)


def target_status(ind: Indicator, target: str) -> str:
    return OK if getattr(ind, target) else ABSENT


def count(artefact: str, target: str) -> tuple[int, int]:
    """Record indicators enforceable per dataset, and those the target accepts but
    the artifact carries only once per plan."""
    per_dataset = plan_only = 0
    for ind in record_indicators():
        if target_status(ind, target) != OK:
            continue
        status = artefact_status(ind, artefact)
        per_dataset += status == OK
        plan_only += status == PLAN
    return per_dataset, plan_only


def funnel(artefact: str, target: str) -> dict:
    """The numbers of Figure 4: what each condition removes, in order."""
    record = record_indicators()
    status = {ind.id: artefact_status(ind, artefact) for ind in record}
    carried = [ind for ind in record if status[ind.id] == OK]
    accepted = [ind for ind in carried if target_status(ind, target) == OK]
    return {
        "indicators": len(FDMM),
        "lost_scope": Counter(ind.scope for ind in FDMM if ind.scope != RECORD),
        "record": len(record),
        "lost_artefact": Counter(s for s in status.values() if s != OK),
        "carried": len(carried),
        "lost_target": len(carried) - len(accepted),
        "enforceable": accepted,
    }


# ── output ───────────────────────────────────────────────────────────────────

ARTEFACT_NAME = {"1.1": "maDMP v1.1", "1.2": "maDMP v1.2", "1.3": "maDMP v1.3",
                 "rocrate": "RO-Crate"}
TARGET_NAME = {"zenodo": "Zenodo", "dataverse": "Dataverse"}
MD_CELL = {OK: "✓", PLAN: "plan-level", INTENT: "intent", GUARANTEED: "guaranteed",
           ABSENT: "—"}
TEX_CELL = {OK: r"\checkmark", PLAN: "plan only", INTENT: "intent",
            GUARANTEED: "guaranteed", ABSENT: "---"}
LOSS = {PLATFORM: "properties of the repository", DATA: "properties of the data files",
        ABSENT: "no element in the artefact", INTENT: "the artefact only names it",
        PLAN: "only once per plan, not per dataset",
        GUARANTEED: "guaranteed by the standard, so a rule cannot fail"}


def _print_md() -> None:
    columns = [f"v{v}" for v in VERSIONS] + ["RO-Crate", "Zenodo", "Dataverse"]
    print("\n| Indicator | Priority | Evidence a check on one record needs | "
          + " | ".join(columns) + " |")
    print("|---|---|---|" + "---|" * len(columns))
    for ind in record_indicators():
        cells = [MD_CELL[madmp_status(ind, v)] for v in VERSIONS]
        cells += [MD_CELL[artefact_status(ind, "rocrate")]]
        cells += [MD_CELL[target_status(ind, t)] for t in TARGETS]
        print(f"| {ind.id} | {ind.priority} | {ind.evidence} | " + " | ".join(cells) + " |")

    scopes = Counter(ind.scope for ind in FDMM)
    print(f"\n{'=' * 72}")
    print(f"  FDMM indicators: {len(FDMM)}  "
          f"(platform {scopes[PLATFORM]}, data {scopes[DATA]}, record {scopes[RECORD]})")
    for scope in (PLATFORM, DATA):
        ids = ", ".join(ind.id for ind in FDMM if ind.scope == scope)
        print(f"    {scope:<9} {ids}")

    n = scopes[RECORD]
    print(f"\n  Record indicators enforceable before deposit, of {n}:")
    for artefact in ARTEFACTS:
        for target in TARGETS:
            per_dataset, plan_only = count(artefact, target)
            extra = f"   (+{plan_only} only once per plan)" if plan_only else ""
            print(f"    {ARTEFACT_NAME[artefact]:<11} -> {TARGET_NAME[target]:<10}"
                  f"{per_dataset:>3}{extra}")

    same = all(madmp_status(i, "1.2") == madmp_status(i, "1.3") for i in record_indicators())
    print(f"\n  v1.2 and v1.3 agree on every record indicator: {'yes' if same else 'NO'}")

    for artefact in ("1.3", "1.1", "rocrate"):
        f = funnel(artefact, "zenodo")
        print(f"\n  Figure 4, {ARTEFACT_NAME[artefact]} -> Zenodo")
        print(f"    {f['indicators']:>4}  FDMM indicators")
        for scope, lost in f["lost_scope"].items():
            print(f"    {-lost:>4}  {LOSS[scope]}")
        print(f"    {f['record']:>4}  properties of one record's metadata")
        for status, lost in sorted(f["lost_artefact"].items()):
            print(f"    {-lost:>4}  {LOSS[status]}")
        print(f"    {f['carried']:>4}  carried by the artefact")
        print(f"    {-f['lost_target']:>4}  not accepted by the deposit API")
        k = len(f["enforceable"])
        print(f"    {k:>4}  enforceable ({100 * k / f['indicators']:.0f}% of "
              f"{f['indicators']}, {100 * k / f['record']:.0f}% of {f['record']})")
        by_priority = Counter(ind.priority for ind in f["enforceable"])
        of_priority = Counter(ind.priority for ind in record_indicators())
        print("          by priority: " + ", ".join(
            f"{p} {by_priority[p]}/{of_priority[p]}" for p in (ESSENTIAL, IMPORTANT, USEFUL)))
    print(f"{'=' * 72}\n")


def _write_csv() -> Path:
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / "intersection.csv"
    with out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["indicator", "principle", "priority", "scope", "indicator_text",
                    "evidence", "madmp_paths"]
                   + [f"madmp_v{v}" for v in VERSIONS]
                   + ["rocrate", "zenodo", "dataverse"]
                   + [f"enforceable_{a}_{t}" for a in ARTEFACTS for t in TARGETS]
                   + ["why_or_note"])
        for ind in FDMM:
            if ind.scope != RECORD:
                w.writerow([f"RDA-{ind.id}", ind.principle, ind.priority, ind.scope,
                            ind.text, "", ""] + [""] * len(VERSIONS) + ["", "", ""]
                           + [""] * (len(ARTEFACTS) * len(TARGETS)) + [ind.why])
                continue
            w.writerow([f"RDA-{ind.id}", ind.principle, ind.priority, ind.scope, ind.text,
                        ind.evidence, " | ".join(ind.madmp)]
                       + [madmp_status(ind, v) for v in VERSIONS]
                       + [ind.rocrate, ind.zenodo, ind.dataverse]
                       + [artefact_status(ind, a) == OK and target_status(ind, t) == OK
                          for a in ARTEFACTS for t in TARGETS]
                       + [ind.note])
    return out


def _tex(text: str) -> str:
    for char in ("&", "%", "#", "_", "$"):
        text = text.replace(char, "\\" + char)
    # The paper gives examples with "such as", not with an abbreviation.
    return text.replace("e.g. ", "such as ")


def _print_tex() -> None:
    print("% Table 4 body, generated by evaluation/intersection.py --format tex")
    print("% Indicator & Pri. & Evidence & maDMP " + " & maDMP ".join(
        f"v{v}" for v in TABLE_VERSIONS) + " & RO-Crate & Zenodo & Dataverse")
    for ind in record_indicators():
        cells = [TEX_CELL[madmp_status(ind, v)] for v in TABLE_VERSIONS]
        cells += [TEX_CELL[artefact_status(ind, "rocrate")]]
        cells += [TEX_CELL[target_status(ind, t)] for t in TARGETS]
        print(f"{ind.id:<9}& {ind.priority[0]} & {_tex(ind.evidence)} & "
              + " & ".join(cells) + r" \\")
    for scope in (PLATFORM, DATA):
        ids = [ind.id for ind in FDMM if ind.scope == scope]
        print(f"% Below the table, {scope} ({len(ids)}): " + ", ".join(ids))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    ap.add_argument("--format", choices=["md", "csv", "tex"], default="md")
    args = ap.parse_args()
    if args.format == "csv":
        print(f"written {_write_csv()}")
    elif args.format == "tex":
        _print_tex()
    else:
        _print_md()


if __name__ == "__main__":
    main()
