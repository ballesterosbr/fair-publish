"""
Do real RO-Crates carry the evidence a policy would check?

The counterpart of madmp_corpus.py: for each record indicator of the RDA FAIR
Data Maturity Model, the share of crates whose metadata carries its evidence
(Table 5). The unit is the crate.

Four readings matter, all checked against the RO-Crate specification:

* People. RO-Crate recommends identifying a Person by using its ORCID as the
  entity's @id ("that URI SHOULD be used as identifier", 1.2; a recommendation
  in 1.1). The `identifier` property appears only in examples, and 2 of 398
  people use it, so it is not counted. An ORCID whose number is zero is a
  placeholder and does not count, as in the plans.
* Licenses. A license is standard when a Creative Commons, SPDX or OSI URI
  identifies it: the reference itself, or the identifier, url or sameAs of the
  entity it points to.
* References to other data. `citation`, `isBasedOn`, `mentions` and `sameAs` on
  the root are typed relations, but `mentions` usually points at a run recorded
  inside the same crate (a CreateAction), which is provenance. A reference to
  other data is one whose target is a resource outside the crate: an absolute URI.
* Profiles. RO-Crate 1.2 and the Workflow Run Crate profiles declare a profile
  with `conformsTo` on the root, but WorkflowHub's Workflow RO-Crate 1.0 puts it
  on the metadata descriptor, next to the RO-Crate version. Both places count;
  the RO-Crate version itself does not.

Most crates on Zenodo ship inside a .zip rather than as a bare
`ro-crate-metadata.json`, so the harvest reads the manifest out of the archive
without extracting the payload, and caps download size (recording, not hiding,
what it skips).

When an archive holds several manifests, the harvest read the first. In five
archives, all source releases of RO-Crate software, that first manifest lies in
a `test` or `tests` folder: a fixture the package ships for its own tests, not
a published crate. The analysis leaves out and reports every file whose member,
as data/corpus_records.tsv records it, lies in such a folder. The corpus stays
as harvested, and fetch_corpus.py still downloads all of it.

Run from evaluation/ with the environment of the fair-publish package:

    uv run --project .. python rocrate_corpus.py --analyse
    uv run --project .. python rocrate_corpus.py --harvest

--harvest searches Zenodo as it is today, which finds other records than the
ones analyzed. fetch_corpus.py downloads those, by identifier.

Outputs: data/rocrates/*.json (corpus), results/rocrate_corpus.json (summary)
"""

import os
import io
import re
import csv
import json
import time
import hashlib
import zipfile
import argparse
from pathlib import Path
from collections import Counter

import requests

# What both columns of Table 5 must read alike: what counts as an ORCID and as a
# standard license. Defined once, in the plans' script.
from madmp_corpus import STANDARD_LICENCE, placeholder_orcid

HERE = Path(__file__).resolve().parent
CORPUS = HERE / "data" / "rocrates"
RESULTS = HERE / "results"
#: Where each corpus file came from, including the member read out of a zip.
RECORDS = HERE / "data" / "corpus_records.tsv"
TEST_FOLDERS = {"test", "tests"}
ZENODO_API = "https://zenodo.org/api/records"
TOKEN = os.environ.get("ZENODO_TOKEN", "").strip()
MAX_BYTES = 120 * 1024 ** 2       # skip archives above this; skips are reported
MANIFEST = "ro-crate-metadata.json"

QUERIES = [
    '"ro-crate-metadata.json"',
    '"RO-Crate"',
    '"Workflow Run Crate" OR "Workflow Run RO-Crate"',
    'workflowhub AND "RO-Crate"',
    '"RO-Crate" AND resource_type.type:workflow',
]

ORCID = re.compile(r"^(?:https?://)?(?:www\.)?orcid\.org/(\d{4}-\d{4}-\d{4}-\d{3}[\dX])$", re.I)
URI = re.compile(r"^https?://", re.I)
#: The RO-Crate specification itself, which every crate declares on its descriptor.
RO_CRATE_SPEC = re.compile(r"^https?://w3id\.org/ro/crate/", re.I)
REFERENCES = ("citation", "isBasedOn", "mentions", "sameAs")

#: Indicator rows of Table 5 this corpus measures (all per crate).
INDICATORS = {
    "F2-01M": "description and keywords",
    "A1-01M": "access conditions (conditionsOfAccess)",
    "I2-01M": "a keyword identified by a URI",
    "I3-01M": "a person identified by an ORCID",
    "I3-02M": "a typed reference to a resource outside the crate",
    "R1-01M": "description and type (the type is always Dataset)",
    "R1.1-01M": "a licence",
    "R1.1-02M": "a standard licence (CC, SPDX or OSI URI)",
    "R1.2-01M": "a recorded run (CreateAction)",
    "R1.3-01M": "a profile declared (conformsTo)",
}


def _graph(blob):
    return blob.get("@graph") or []


def _descriptor(blob):
    """The metadata descriptor: the entity that describes ro-crate-metadata.json."""
    return next((e for e in _graph(blob) if e.get("@id") in (MANIFEST, "./" + MANIFEST)), {})


def _root(blob):
    """The crate's root data entity, per the RO-Crate 1.1 resolution rules."""
    g = _graph(blob)
    about = _descriptor(blob).get("about") or {}
    rid = about.get("@id") if isinstance(about, dict) else about
    if rid:
        for e in g:
            if e.get("@id") == rid:
                return e
    for e in g:                       # fallback: the conventional "./"
        if e.get("@id") == "./":
            return e
    return {}


def _types(entity):
    t = entity.get("@type") or []
    return set(t) if isinstance(t, list) else {t}


def _ids(value):
    """The @id of each value of a property, whether given as {"@id": ...} or a string."""
    for x in (value if isinstance(value, list) else [value] if value else []):
        ref = x.get("@id") if isinstance(x, dict) else x
        if ref:
            yield str(ref)


def is_orcid_id(value) -> bool:
    """An @id that is a real ORCID iD: an orcid.org URI, not a placeholder."""
    m = ORCID.match(str(value or ""))
    return bool(m) and not placeholder_orcid(m.group(1))


def licence_refs(blob: dict) -> list[str]:
    """What identifies the root's license: each reference, and the identifier,
    url and sameAs of the entity it points to when the crate describes it."""
    entities = {e.get("@id"): e for e in _graph(blob)}
    refs = list(_ids(_root(blob).get("license")))
    for ref in list(refs):
        entity = entities.get(ref) or {}
        for prop in ("identifier", "url", "sameAs"):
            refs += _ids(entity.get(prop))
    return refs


def profiles(blob: dict) -> set[str]:
    """Profiles the crate declares, on its root or on its descriptor."""
    declared = set(_ids(_root(blob).get("conformsTo")))
    declared |= set(_ids(_descriptor(blob).get("conformsTo")))
    return {p for p in declared if not RO_CRATE_SPEC.match(p)}


def crate_measures(blob: dict) -> dict[str, bool]:
    """Evidence for each indicator in one crate."""
    g = _graph(blob)
    root = _root(blob)
    description = bool(str(root.get("description") or "").strip())
    keywords = root.get("keywords")
    keyword_list = keywords if isinstance(keywords, list) else [keywords] if keywords else []
    persons = [e for e in g if "Person" in _types(e)]
    licences = list(_ids(root.get("license")))
    refs = [r for p in REFERENCES for r in _ids(root.get(p))]
    declared = profiles(blob)
    main = set(_ids(root.get("mainEntity")))
    return {
        "F2-01M": description and bool(keywords),
        "A1-01M": bool(root.get("conditionsOfAccess")),
        "I2-01M": any(isinstance(k, dict) or URI.match(str(k)) for k in keyword_list),
        "I3-01M": any(is_orcid_id(p.get("@id")) for p in persons),
        "I3-02M": any(URI.match(r) for r in refs),
        "R1-01M": description,
        "R1.1-01M": bool(licences),
        "R1.1-02M": any(STANDARD_LICENCE.search(lic) for lic in licence_refs(blob)),
        "R1.2-01M": any("CreateAction" in _types(e) for e in g),
        "R1.3-01M": bool(declared),
        "any typed reference": bool(refs),
        "names a person": bool(persons),
        "root has author or creator": bool(root.get("author") or root.get("creator")),
        "root author with ORCID": any(
            is_orcid_id(a) for p in ("author", "creator") for a in _ids(root.get(p))),
        "version": bool(root.get("version")),
        # Why the corpus leans to workflows: three of the five searches ask for them.
        "workflow (profile, run or main workflow)": (
            any("workflowhub" in p or "/wfrun/" in p for p in declared)
            or any("CreateAction" in _types(e) for e in g)
            or any("ComputationalWorkflow" in _types(e) for e in g if e.get("@id") in main)),
    }


def _record_order(path: Path) -> tuple:
    """Oldest Zenodo record first, so that of two identical files the earlier is kept."""
    rid = path.name.split("_", 1)[0]
    return (int(rid) if rid.isdigit() else float("inf"), path.name)


def _fingerprint(blob) -> str:
    """Identity of a document's content, independent of whitespace and key order."""
    return hashlib.sha256(json.dumps(blob, sort_keys=True).encode()).hexdigest()


def members() -> dict[str, str]:
    """Corpus file name -> the zip member it was read from ('' for a bare manifest)."""
    if not RECORDS.exists():
        return {}
    with RECORDS.open(newline="") as fh:
        return {Path(r["path"]).name: r["member"]
                for r in csv.DictReader(fh, delimiter="\t") if r["path"].startswith("rocrates/")}


def in_test_folder(member: str) -> bool:
    """Whether a manifest was read from a test folder of an archive: a fixture a
    software package ships, not a crate anyone published."""
    return bool(TEST_FOLDERS & set(member.split("/")[:-1]))


def harvest() -> None:
    CORPUS.mkdir(parents=True, exist_ok=True)
    h = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}
    seen, saved, skipped = set(), 0, Counter()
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
                    low = key.lower()
                    url = (f.get("links") or {}).get("self")
                    size = int(f.get("size") or 0)
                    if not url:
                        continue
                    blob = None
                    if low.endswith(".json") and "ro-crate" in low:
                        try:
                            blob = requests.get(url, headers=h, timeout=60).json()
                        except Exception:
                            skipped["json unreadable"] += 1
                    elif low.endswith(".zip"):
                        if size > MAX_BYTES:
                            skipped[f"zip >{MAX_BYTES//1024**2}MB"] += 1
                            continue
                        try:
                            raw = requests.get(url, headers=h, timeout=180).content
                            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                                names = [n for n in z.namelist()
                                         if n.rsplit("/", 1)[-1] == MANIFEST]
                                if not names:
                                    skipped["zip without manifest"] += 1
                                    continue
                                # The first may be a test fixture of a software
                                # package; the analysis leaves those out.
                                blob = json.loads(z.read(names[0]))
                        except Exception:
                            skipped["zip unreadable"] += 1
                    if not isinstance(blob, dict) or "@graph" not in blob:
                        continue
                    out = CORPUS / f"{rid}_{Path(key).stem[:50]}.json"
                    out.write_text(json.dumps(blob, indent=1))
                    saved += 1
                    print(f"  saved {out.name}")
            time.sleep(0.5)
    print(f"\n{saved} crates from {len(seen)} records -> {CORPUS}")
    for k, v in skipped.most_common():
        print(f"  skipped: {k} x{v}")


def analyse() -> dict:
    files = sorted(CORPUS.glob("*.json"), key=_record_order)
    if not files:
        raise SystemExit(f"No corpus in {CORPUS}. Run with --harvest first.")

    n = 0
    member_of = members()
    fixtures: list[dict] = []
    seen_content: dict[str, str] = {}
    duplicates: list[dict] = []
    crate_pop = Counter()
    person_pop = Counter()
    file_pop = Counter()
    declared = Counter()
    entities = []
    persons_per_crate = []

    for path in files:
        # A test fixture of a software package is not a crate. Skipped and
        # reported, not deleted.
        member = member_of.get(path.name, "")
        if in_test_folder(member):
            fixtures.append({"file": path.name, "member": member})
            continue
        try:
            blob = json.loads(path.read_text())
        except Exception:
            continue
        # Same rule as madmp_corpus.py: one manifest deposited under two records is
        # one crate. Skipped and reported, not deleted.
        fp = _fingerprint(blob)
        if fp in seen_content:
            duplicates.append({"file": path.name, "same_as": seen_content[fp]})
            continue
        seen_content[fp] = path.name
        n += 1
        for k, v in crate_measures(blob).items():
            crate_pop[k] += v
        for p in profiles(blob):
            declared[p] += 1
        g = _graph(blob)
        entities.append(len(g))
        people = 0
        for e in g:
            etypes = _types(e)
            if "Person" in etypes:
                people += 1
                person_pop["Person"] += 1
                person_pop["@id is an ORCID"] += is_orcid_id(e.get("@id"))
                person_pop["identifier property"] += bool(e.get("identifier"))
                person_pop["affiliation"] += bool(e.get("affiliation"))
            if "File" in etypes:
                file_pop["File"] += 1
                for prop in ("encodingFormat", "contentSize"):
                    file_pop[prop] += bool(e.get(prop))
        persons_per_crate.append(people)

    indicators = {ind: {"unit": "crate", "evidence": ev, "n": crate_pop[ind], "of": n,
                        "percent": round(100 * crate_pop[ind] / n, 1) if n else None}
                  for ind, ev in INDICATORS.items()}
    summary = {
        "corpus_files": len(files), "test_fixtures_skipped": fixtures,
        "duplicates_skipped": duplicates, "crates": n,
        "entities_per_crate": sorted(entities),
        "persons_per_crate": sorted(persons_per_crate, reverse=True),
        "crate_measures": dict(crate_pop), "indicators": indicators,
        "person_properties": dict(person_pop), "file_properties": dict(file_pop),
        "profiles": dict(declared.most_common(30)),
    }
    _print(summary)
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / "rocrate_corpus.json"
    out.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"\nWritten: {out}\n")
    return summary


def _print(s: dict) -> None:
    n = s["crates"]
    print(f"\n{'=' * 68}\n  REAL RO-CRATE CORPUS\n{'=' * 68}")
    print(f"\nFiles in corpus       : {s['corpus_files']}")
    for fix in s["test_fixtures_skipped"]:
        print(f"  test fixture skipped: {fix['file']} ({fix['member']})")
    for dup in s["duplicates_skipped"]:
        print(f"  duplicate skipped   : {dup['file']} (same content as {dup['same_as']})")
    print(f"Crates (distinct)     : {n}")
    ent = s["entities_per_crate"]
    print(f"Entities per crate    : median {ent[len(ent) // 2] if ent else 0}, max {max(ent) if ent else 0}")
    pp = s["persons_per_crate"]
    print(f"Person entities       : {sum(pp)} (the two largest crates hold {sum(pp[:2])})")

    print(f"\n-- Indicators (Table 5), per crate (n={n}) --")
    for ind, r in s["indicators"].items():
        print(f"  {ind:<9} {r['evidence']:<52} {r['n']:>3}  {r['percent']:5.1f}%")
    print(f"\n-- Other root measures (n={n}) --")
    for k in ("any typed reference", "names a person", "root has author or creator",
              "root author with ORCID", "version", "workflow (profile, run or main workflow)"):
        v = s["crate_measures"].get(k, 0)
        print(f"  {k:<52} {v:>3}  {100 * v / n:5.1f}%")

    persons = s["person_properties"].get("Person", 0)
    if persons:
        print(f"\n-- Person entities (n={persons}) --")
        for k in ("@id is an ORCID", "identifier property", "affiliation"):
            v = s["person_properties"].get(k, 0)
            print(f"  {k:<22} {v:>5} {100 * v / persons:6.1f}%")
    files = s["file_properties"].get("File", 0)
    if files:
        print(f"\n-- File entities (n={files}) --")
        for k in ("encodingFormat", "contentSize"):
            v = s["file_properties"].get(k, 0)
            print(f"  {k:<22} {v:>5} {100 * v / files:6.1f}%")
    if s["profiles"]:
        print("\n-- Declared profiles (conformsTo, root or descriptor) --")
        for k, v in s["profiles"].items():
            print(f"  {v:>4}  {k[:70]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--harvest", action="store_true")
    ap.add_argument("--analyse", action="store_true")
    a = ap.parse_args()
    if a.harvest:
        harvest()
    if a.analyse or not a.harvest:
        analyse()
