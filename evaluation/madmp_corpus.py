"""
Do real machine-actionable DMPs carry the evidence a policy would check?

Table 4 of the paper (intersection.py) says which record-level indicators of the
RDA FAIR Data Maturity Model an RDA maDMP can carry. This script measures the
other side, for Table 5: how often plans written by others actually carry that
evidence. It harvests maDMPs deposited in Zenodo and counts, for each
indicator, the share of documents in which its evidence is present.

The unit is the document an indicator is about: a dataset, or the plan for the
evidence that version 1.1 of the standard carries only once per plan (people,
I3-01M). Counting per document keeps the plans comparable with the crates of
rocrate_corpus.py, which are counted per crate.

The corpus is not homogeneous, and the analysis reports its three groups:

* course: the plans created in April 2021. Six of the seven belong to the Zenodo
  community of a 2021 course (dast-2021) and one says it follows "the assignment
  specification" (records read on 2026-12-15); their content does not say so.
* argos: plans whose identifier is a UUID, which is how Argos exports them; 12
  of the 19 also name Argos in their content.
* other: anything else.

Run from evaluation/ with the environment of the fair-publish package:

    uv run --project .. python madmp_corpus.py --analyse
    uv run --project .. python madmp_corpus.py --harvest

--harvest searches Zenodo as it is today, which finds other records than the
ones analyzed. fetch_corpus.py downloads those, by identifier.

Outputs: data/madmps/*.json (corpus), results/madmp_corpus.json (summary)
"""

import os
import re
import json
import time
import hashlib
import argparse
from pathlib import Path
from collections import Counter

import requests
from jsonschema.validators import validator_for

HERE = Path(__file__).resolve().parent
CORPUS = HERE / "data" / "madmps"
RESULTS = HERE / "results"
SCHEMAS = {v: HERE / "schemas" / f"maDMP-schema-{v}.json" for v in ("1.1", "1.2", "1.3")}
ZENODO_API = "https://zenodo.org/api/records"
TOKEN = os.environ.get("ZENODO_TOKEN", "").strip()

# Several phrasings, because deposits are titled inconsistently. Union, deduped.
QUERIES = [
    '"machine-actionable" AND ("data management plan" OR maDMP)',
    '"maDMP"',
    '"RDA DMP Common Standard"',
    'argos AND "data management plan"',
    'title:"Machine-Actionable Data Management Plan"',
]

ORCID = re.compile(
    r"^(?:(?:https?://)?(?:www\.)?orcid\.org/)?(\d{4}-\d{4}-\d{4}-\d{3}[\dX])$", re.I)
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
URI = re.compile(r"^https?://", re.I)
#: Licenses identified by a standard URI: Creative Commons, SPDX or OSI. OSI's
#: pages are now at opensource.org/license/<id>, in the singular, and the plural
#: addresses redirect there (checked 2026-12-16); both count.
#: rocrate_corpus.py imports this pattern, so both columns of Table 5 use it.
STANDARD_LICENCE = re.compile(
    r"creativecommons\.org/(licenses|publicdomain)/|spdx\.org/licenses/"
    r"|opensource\.org/licen[sc]es?/", re.I)

#: Indicator rows of Table 5 this corpus measures, with the unit of each.
INDICATORS = {
    "F2-01M": ("dataset", "description and keywords"),
    "A1-01M": ("dataset", "access conditions"),
    "I2-01M": ("dataset", "a keyword identified by a URI"),
    "I3-01M": ("plan", "a person identified by an ORCID"),
    "R1-01M": ("dataset", "description and type"),
    "R1.1-01M": ("dataset", "a licence"),
    "R1.1-02M": ("dataset", "a standard licence (CC, SPDX or OSI URI)"),
    # Only metadata_standard_id identifies a standard; 17 more datasets describe
    # their metadata in free text alone ("Varies", "DataCite Metadata Schema").
    "R1.3-01M": ("dataset", "a metadata standard identified (intent)"),
}


def _list(value) -> list:
    """The standard allows a single object where it means a list (v1.2 onwards)."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def placeholder_orcid(digits: str) -> bool:
    """An ORCID-shaped value whose number is zero: a filler, not a person.

    The plans' technical test writes 0000-0000-0000-0000. A crate also writes
    0000-0000-0000-0001, which is the same zero with its correct check digit
    (ISO 7064 11,2 gives 1 for it), so a checksum test would let it through.
    rocrate_corpus.py imports this rule, so both corpora apply it.
    """
    return int(digits.replace("-", "")[:15]) == 0


def is_orcid(identifier: dict | None) -> bool:
    """A real ORCID iD: bare or as a URL, and not a placeholder."""
    value = str((identifier or {}).get("identifier") or "").strip()
    m = ORCID.match(value)
    return bool(m) and not placeholder_orcid(m.group(1))


def group(dmp: dict) -> str:
    """Which of the corpus's three groups a plan belongs to (see the module notes)."""
    if UUID.match(str((dmp.get("dmp_id") or {}).get("identifier") or "")):
        return "argos"
    if str(dmp.get("created") or "").startswith("2021-04"):
        return "course"
    return "other"


def plan_measures(dmp: dict) -> dict[str, bool]:
    """Evidence that version 1.1 carries once per plan."""
    contact = (dmp.get("contact") or {}).get("contact_id")
    contributors = [(c or {}).get("contributor_id") for c in _list(dmp.get("contributor"))]
    grants = [(f or {}).get("grant_id")
              for p in _list(dmp.get("project")) for f in _list((p or {}).get("funding"))]
    return {
        "contact is an ORCID": is_orcid(contact),
        "I3-01M": any(is_orcid(x) for x in [contact, *contributors]),
        "grant identifier": any((g or {}).get("identifier") for g in grants),
        "funded": bool(grants) or any((p or {}).get("funding") for p in _list(dmp.get("project"))),
    }


def dataset_measures(ds: dict) -> dict[str, bool]:
    """Evidence for each indicator in one dataset of a plan."""
    dist = [x for x in _list(ds.get("distribution")) if isinstance(x, dict)]
    keywords = [str(k) for k in _list(ds.get("keyword"))]
    description = bool(str(ds.get("description") or "").strip())
    licences = [str((lic or {}).get("license_ref") or "")
                for x in dist for lic in _list(x.get("license"))]
    standards = [(sid or {}).get("identifier")
                 for m in _list(ds.get("metadata"))
                 for sid in _list((m or {}).get("metadata_standard_id"))]
    return {
        "description": description,
        "keyword": bool(keywords),
        "distribution": bool(dist),
        "distribution.format": any(x.get("format") for x in dist),
        "F2-01M": description and bool(keywords),
        "A1-01M": any(x.get("data_access") for x in dist),
        "I2-01M": any(URI.match(k) for k in keywords),
        "R1-01M": description and bool(ds.get("type")),
        "R1.1-01M": any(licences),
        "R1.1-02M": any(STANDARD_LICENCE.search(lic) for lic in licences),
        "R1.3-01M": any(standards),
    }


def _record_order(path: Path) -> tuple:
    """Oldest Zenodo record first, so that of two identical files the earlier is kept."""
    rid = path.name.split("_", 1)[0]
    return (int(rid) if rid.isdigit() else float("inf"), path.name)


def _fingerprint(blob) -> str:
    """Identity of a document's content, independent of whitespace and key order."""
    return hashlib.sha256(json.dumps(blob, sort_keys=True).encode()).hexdigest()


def harvest() -> None:
    CORPUS.mkdir(parents=True, exist_ok=True)
    h = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}
    seen, saved = set(), 0
    for q in QUERIES:
        for page in (1, 2):
            r = requests.get(ZENODO_API, params={"q": q, "size": 50, "page": page},
                             headers=h, timeout=40)
            if not r.ok:
                break
            hits = r.json().get("hits", {}).get("hits", [])
            if not hits:
                break
            for hit in hits:
                rid = hit.get("id")
                if rid in seen:
                    continue
                seen.add(rid)
                for f in hit.get("files") or []:
                    key = f.get("key", "")
                    if not key.lower().endswith(".json"):
                        continue
                    url = (f.get("links") or {}).get("self")
                    if not url:
                        continue
                    try:
                        blob = requests.get(url, headers=h, timeout=60).json()
                    except Exception:
                        continue
                    # Keep only things shaped like an RDA maDMP.
                    if not isinstance(blob, dict) or "dmp" not in blob:
                        continue
                    # Keep the .json extension: truncating the whole key drops it
                    # and the analysis glob then silently misses the file.
                    stem = Path(key).stem[:60]
                    out = CORPUS / f"{rid}_{stem}.json"
                    out.write_text(json.dumps(blob, indent=1))
                    saved += 1
                    print(f"  saved {out.name}")
            time.sleep(0.5)
    print(f"\n{saved} maDMP files from {len(seen)} records -> {CORPUS}")


def distinct_documents(folder: Path):
    """(path, blob) for each file whose content has not been seen before.

    The same file is sometimes deposited under more than one Zenodo record.
    Counting it twice inflates every rate it contributes to, so a repeat is
    skipped and reported rather than deleted: the corpus stays as harvested.
    Yields the duplicates as (path, None, first_seen_name).
    """
    seen: dict[str, str] = {}
    for path in sorted(folder.glob("*.json"), key=_record_order):
        try:
            blob = json.loads(path.read_text())
        except Exception:
            continue
        fp = _fingerprint(blob)
        if fp in seen:
            yield path, None, seen[fp]
            continue
        seen[fp] = path.name
        yield path, blob, None


def analyse() -> dict:
    files = sorted(CORPUS.glob("*.json"))
    if not files:
        raise SystemExit(f"No corpus in {CORPUS}. Run with --harvest first.")

    try:
        from madmpy.v1_1 import dmp as M
        from importlib.metadata import version as installed
        madmpy_version = installed("madmpy")
    except ImportError:
        M = madmpy_version = None
        print("! madmpy not importable: run in the environment of the fair-publish package\n")
    validators = {}
    for version, path in SCHEMAS.items():
        schema = json.loads(path.read_text())
        validators[version] = validator_for(schema)(schema)

    duplicates = []
    plans = datasets = loads = 0
    ds_counts = []
    plan_pop, ds_pop, conforms, load_errors = Counter(), Counter(), Counter(), Counter()
    groups: dict[str, Counter] = {}

    for path, blob, same_as in distinct_documents(CORPUS):
        if blob is None:
            duplicates.append({"file": path.name, "same_as": same_as})
            continue
        d = blob.get("dmp") or {}
        plans += 1
        g = groups.setdefault(group(d), Counter())
        g["plans"] += 1
        measures = plan_measures(d)
        for k, v in measures.items():
            plan_pop[k] += v
            g[k] += v
        for version, validator in validators.items():
            if validator.is_valid(blob):
                conforms[version] += 1
                g[f"conforms to {version}"] += 1
        sets = [s for s in _list(d.get("dataset")) if isinstance(s, dict)]
        ds_counts.append(len(sets))
        datasets += len(sets)
        g["datasets"] += len(sets)
        for s in sets:
            for k, v in dataset_measures(s).items():
                ds_pop[k] += v
        if M is None:
            continue
        # Loading into the library's v1.1 model is a second, stricter gate than
        # the schema: record why real plans fail it.
        try:
            M.DMP(**d)
            loads += 1
            g["loads (madmpy v1.1 model)"] += 1
        except Exception as exc:
            for err in getattr(exc, "errors", lambda: [])():
                loc = ".".join(str(p) for p in err.get("loc", ()) if not isinstance(p, int))
                load_errors[f"{loc} [{err.get('type', '?')}]"] += 1

    indicators = {}
    for ind, (unit, evidence) in INDICATORS.items():
        n, total = (plan_pop[ind], plans) if unit == "plan" else (ds_pop[ind], datasets)
        indicators[ind] = {"unit": unit, "evidence": evidence, "n": n, "of": total,
                           "percent": round(100 * n / total, 1) if total else None}

    summary = {
        "corpus_files": len(files), "duplicates_skipped": duplicates,
        "plans": plans, "datasets": datasets, "datasets_per_plan": sorted(ds_counts),
        "conforms_to_schema": dict(conforms), "loads_madmpy_v1_1_model": loads,
        # Which plans load depends on the library's version.
        "madmpy_version": madmpy_version,
        "groups": {k: dict(v) for k, v in sorted(groups.items())},
        "plan_measures": dict(plan_pop), "dataset_measures": dict(ds_pop),
        "indicators": indicators,
        "load_errors": dict(load_errors.most_common(30)),
    }
    _print(summary)
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / "madmp_corpus.json"
    out.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"\nWritten: {out}\n")
    return summary


def _print(s: dict) -> None:
    print(f"\n{'=' * 68}\n  REAL maDMP CORPUS\n{'=' * 68}")
    print(f"\nFiles in corpus            : {s['corpus_files']}")
    for dup in s["duplicates_skipped"]:
        print(f"  duplicate skipped        : {dup['file']} (same content as {dup['same_as']})")
    n, nd = s["plans"], s["datasets"]
    print(f"Plans (distinct content)   : {n}")
    print(f"Datasets described         : {nd}")
    print("Conform to the schema      : "
          + ", ".join(f"v{v} {c}" for v, c in sorted(s["conforms_to_schema"].items())))
    print(f"Load into madmpy v1.1 model: {s['loads_madmpy_v1_1_model']} (madmpy {s['madmpy_version']})")

    print("\n-- Groups --")
    for name, g in s["groups"].items():
        print(f"  {name:<8} " + ", ".join(f"{k} {v}" for k, v in g.items()))

    print(f"\n-- Indicators (Table 5) --")
    for ind, r in s["indicators"].items():
        print(f"  {ind:<9} {r['evidence']:<44} {r['n']:>4}/{r['of']:<4} {r['percent']:5.1f}%"
              f"  per {r['unit']}")

    print(f"\n-- Other elements, per dataset (n={nd}) --")
    for k in ("description", "keyword", "distribution", "distribution.format"):
        v = s["dataset_measures"].get(k, 0)
        print(f"  {k:<30} {v:>4}  {100 * v / nd:5.1f}%")
    print(f"-- Per plan (n={n}) --")
    for k in ("contact is an ORCID", "grant identifier", "funded"):
        v = s["plan_measures"].get(k, 0)
        print(f"  {k:<30} {v:>4}  {100 * v / n:5.1f}%")

    if s["load_errors"]:
        print("\n-- Why real plans fail to load into the v1.1 model --")
        for k, v in list(s["load_errors"].items())[:12]:
            print(f"  {v:>4} x  {k}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--harvest", action="store_true")
    ap.add_argument("--analyse", action="store_true")
    a = ap.parse_args()
    if a.harvest:
        harvest()
    if a.analyse or not a.harvest:
        analyse()
