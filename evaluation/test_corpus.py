"""Tests for madmp_corpus.py, rocrate_corpus.py and corpus_table.py, the measures
behind Table 5, and for fetch_corpus.py, which downloads the corpus.

The synthetic tests run anywhere, without the network. The last ones recount
the harvested corpus, when data/ is present, and check it is the one
data/SHA256SUMS fingerprints.

Run from evaluation/: uv run --project .. pytest test_corpus.py
"""

import io
import re
import json
import types
import hashlib
import zipfile
from pathlib import Path
from collections import Counter

import pytest

import madmp_corpus as mc
import rocrate_corpus as rc
import corpus_table as ct
import fetch_corpus as fc

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"


# ── maDMP: people ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value, expected", [
    ("0000-0002-1825-0097", True),
    ("https://orcid.org/0000-0002-1825-0097", True),
    ("orcid.org/0000-0002-1825-009X", True),
    # The all-zero placeholder of the technical test is not an ORCID, nor is the
    # same zero with its correct check digit, which a crate writes.
    ("0000-0000-0000-0000", False),
    ("https://orcid.org/0000-0000-0000-0001", False),
    # What Argos puts in contact_id: its own account identifier, typed "other".
    ("4fa85f64-5717-4562-b3fc-2c963f66afa6", False),
    ("", False),
])
def test_is_orcid(value, expected):
    assert mc.is_orcid({"identifier": value, "type": "orcid"}) is expected


def test_is_orcid_without_identifier():
    assert mc.is_orcid(None) is False
    assert mc.is_orcid({}) is False


def test_the_required_contact_identifier_is_not_the_evidence():
    # The standard requires a contact identifier, so its presence says nothing.
    # An Argos export fills it with a UUID and carries its ORCIDs in the
    # optional contributors.
    dmp = {"contact": {"contact_id": {"identifier": "4fa85f64-5717-4562-b3fc-2c963f66afa6",
                                      "type": "other"}},
           "contributor": [{"contributor_id": {"identifier": "https://orcid.org/0000-0002-1825-0097",
                                               "type": "orcid"}, "role": ["Data Steward"]}]}
    m = mc.plan_measures(dmp)
    assert m["contact is an ORCID"] is False
    assert m["I3-01M"] is True


def test_a_single_contributor_object_counts_as_a_list():
    dmp = {"contact": {}, "contributor": {"contributor_id": {"identifier": "0000-0002-1825-0097"}}}
    assert mc.plan_measures(dmp)["I3-01M"] is True


# ── maDMP: groups ────────────────────────────────────────────────────────────

def test_groups():
    assert mc.group({"dmp_id": {"identifier": "4fa85f64-5717-4562-b3fc-2c963f66afa6"},
                     "created": "2021-04-20"}) == "argos"   # the identifier decides first
    assert mc.group({"dmp_id": {"identifier": "https://doi.org/10.5281/zenodo.1"},
                     "created": "2021-04-20T10:00:00"}) == "course"
    assert mc.group({"dmp_id": {"identifier": "https://example.org/dmp"},
                     "created": "2026-01-01"}) == "other"
    assert mc.group({}) == "other"


# ── maDMP: datasets ──────────────────────────────────────────────────────────

def test_dataset_measures():
    ds = {"description": "Survey answers", "type": "tabular", "keyword": ["survey"],
          "distribution": [{"data_access": "open", "format": ["text/csv"],
                            "license": [{"license_ref":
                                         "https://creativecommons.org/licenses/by/4.0/"}]}],
          "metadata": [{"description": "DataCite",
                        "metadata_standard_id": {"identifier": "http://www.dcc.ac.uk/resources/metadata-standards/datacite-metadata-schema",
                                                 "type": "url"}}]}
    m = mc.dataset_measures(ds)
    for ind in ("F2-01M", "A1-01M", "R1-01M", "R1.1-01M", "R1.1-02M", "R1.3-01M"):
        assert m[ind], ind
    assert not m["I2-01M"]                     # a keyword as text is not a vocabulary term


def test_a_licence_by_name_is_not_a_standard_licence():
    ds = {"distribution": [{"license": [{"license_ref": "CC-BY 4.0"}]}]}
    m = mc.dataset_measures(ds)
    assert m["R1.1-01M"] and not m["R1.1-02M"]


@pytest.mark.parametrize("ref", [
    "https://opensource.org/licenses/Apache-2.0",
    # OSI's current address, in the singular; the plural one redirects to it.
    "https://opensource.org/license/apache-2-0/",
])
def test_an_osi_address_is_a_standard_licence_in_either_form(ref):
    ds = {"distribution": [{"license": [{"license_ref": ref}]}]}
    assert mc.dataset_measures(ds)["R1.1-02M"]
    assert rc.crate_measures(crate({"license": {"@id": ref}}))["R1.1-02M"]


def test_metadata_described_in_free_text_does_not_identify_a_standard():
    # 17 datasets of the corpus describe their metadata only in words ("Varies").
    ds = {"metadata": [{"description": "Varies", "language": "eng"}]}
    assert mc.dataset_measures(ds)["R1.3-01M"] is False


def test_no_distribution_means_no_access_conditions():
    assert mc.dataset_measures({"title": "x"})["A1-01M"] is False


# ── duplicates ───────────────────────────────────────────────────────────────

def test_a_file_deposited_twice_is_counted_once(tmp_path):
    # The same plan under two Zenodo records. Whitespace and key order do not
    # make it a different document, and the older record is the one kept.
    blob = {"dmp": {"title": "IAM", "dataset": [{"title": "a"}]}}
    (tmp_path / "200_plan.json").write_text(json.dumps(blob))
    (tmp_path / "100_plan.json").write_text(json.dumps(blob, indent=4, sort_keys=True))
    (tmp_path / "300_other.json").write_text(json.dumps({"dmp": {"title": "other"}}))
    got = list(mc.distinct_documents(tmp_path))
    kept = [p.name for p, b, _ in got if b is not None]
    skipped = [(p.name, same) for p, b, same in got if b is None]
    assert kept == ["100_plan.json", "300_other.json"]
    assert skipped == [("200_plan.json", "100_plan.json")]


def test_records_are_read_oldest_first():
    names = ["8127644_a.json", "17805483_b.json", "notanid.json"]
    ordered = sorted((Path(n) for n in names), key=rc._record_order)
    assert [p.name for p in ordered] == names


# ── RO-Crate ─────────────────────────────────────────────────────────────────

def crate(root: dict, *entities: dict, descriptor: dict | None = None) -> dict:
    desc = {"@id": "ro-crate-metadata.json", "@type": "CreativeWork",
            "about": {"@id": "./"}, "conformsTo": {"@id": "https://w3id.org/ro/crate/1.1"}}
    desc.update(descriptor or {})
    return {"@context": "https://w3id.org/ro/crate/1.1/context",
            "@graph": [desc, {"@id": "./", "@type": "Dataset", **root}, *entities]}


def test_the_orcid_of_a_person_is_its_id():
    # RO-Crate puts the ORCID in @id. The `identifier` property is in only 2 of
    # the 398 people of the corpus.
    by_id = crate({}, {"@id": "https://orcid.org/0000-0002-1825-0097", "@type": "Person"})
    by_property = crate({}, {"@id": "#alice", "@type": "Person",
                             "identifier": "https://orcid.org/0000-0002-1825-0097"})
    assert rc.crate_measures(by_id)["I3-01M"] is True
    assert rc.crate_measures(by_property)["I3-01M"] is False


@pytest.mark.parametrize("orcid", ["0000-0000-0000-0000", "0000-0000-0000-0001"])
def test_a_placeholder_orcid_identifies_no_one_in_a_crate_either(orcid):
    # As in the plans. Two crates of the corpus carry such placeholders, and
    # neither has any other ORCID.
    c = crate({"author": {"@id": f"https://orcid.org/{orcid}"}},
              {"@id": f"https://orcid.org/{orcid}", "@type": "Person"})
    m = rc.crate_measures(c)
    assert not m["I3-01M"] and not m["root author with ORCID"]
    assert m["names a person"]


def test_a_reference_counts_only_when_it_leaves_the_crate():
    # `mentions` usually points at a run recorded in the same crate.
    inside = crate({"mentions": {"@id": "#run-1"}}, {"@id": "#run-1", "@type": "CreateAction"})
    outside = crate({"isBasedOn": [{"@id": "https://doi.org/10.5281/zenodo.1"}]})
    m_in, m_out = rc.crate_measures(inside), rc.crate_measures(outside)
    assert m_in["any typed reference"] and not m_in["I3-02M"]
    assert m_in["R1.2-01M"]                    # the run itself is provenance
    assert m_out["I3-02M"] and not m_out["R1.2-01M"]


def test_a_profile_counts_on_the_root_or_on_the_descriptor():
    # Workflow RO-Crate 1.0 (WorkflowHub) declares itself on the descriptor;
    # RO-Crate 1.2 and the Workflow Run Crate profiles, on the root.
    wfh = "https://w3id.org/workflowhub/workflow-ro-crate/1.0"
    on_root = crate({"conformsTo": {"@id": "https://w3id.org/ro/wfrun/process/0.5"}})
    on_descriptor = crate({}, descriptor={"conformsTo": [
        {"@id": "https://w3id.org/ro/crate/1.1"}, {"@id": wfh}]})
    plain = crate({})
    assert rc.crate_measures(on_root)["R1.3-01M"]
    assert rc.crate_measures(on_descriptor)["R1.3-01M"]
    assert rc.profiles(on_descriptor) == {wfh}
    # The RO-Crate specification every crate declares is not a community profile.
    assert not rc.crate_measures(plain)["R1.3-01M"]


def test_crate_licence_and_keywords():
    c = crate({"description": "d", "keywords": ["a", "b"],
               "license": {"@id": "https://spdx.org/licenses/CC-BY-4.0"}})
    m = rc.crate_measures(c)
    assert m["F2-01M"] and m["R1-01M"] and m["R1.1-01M"] and m["R1.1-02M"]
    assert not m["I2-01M"]
    m = rc.crate_measures(crate({"license": "MIT"}))
    assert m["R1.1-01M"] and not m["R1.1-02M"]


def test_a_licence_entity_identified_by_its_spdx_uri_is_standard():
    # Two crates name Apache 2.0 by its own page and put the SPDX URI on
    # the license's entity. The page alone is not a CC, SPDX or OSI address.
    page = "https://www.apache.org/licenses/LICENSE-2.0"
    described = crate({"license": {"@id": page}},
                      {"@id": page, "@type": "CreativeWork", "name": "Apache 2.0",
                       "identifier": "http://spdx.org/licenses/Apache-2.0"})
    bare = crate({"license": {"@id": page}},
                 {"@id": page, "@type": "CreativeWork", "name": "Apache 2.0"})
    assert rc.crate_measures(described)["R1.1-02M"]
    assert rc.crate_measures(bare)["R1.1-01M"] and not rc.crate_measures(bare)["R1.1-02M"]


def test_a_keyword_entity_is_a_vocabulary_term():
    c = crate({"keywords": [{"@id": "http://purl.obolibrary.org/obo/EDAM_0001"}]})
    assert rc.crate_measures(c)["I2-01M"]


def test_root_found_through_the_descriptor():
    c = {"@graph": [{"@id": "ro-crate-metadata.json", "about": {"@id": "#root"}},
                    {"@id": "#root", "@type": "Dataset", "description": "here"},
                    {"@id": "./", "@type": "Dataset"}]}
    assert rc._root(c)["description"] == "here"


@pytest.mark.parametrize("member, fixture", [
    # What the harvest read from the archives of RO-Crate software.
    ("ResearchObject-ro-crate-py-4def32b/test/test-data/crate-1.1/ro-crate-metadata.json", True),
    ("Cratey-Validator-1.1/tests/data/ro-crate-metadata.json", True),
    # A package's own crate, at the root of its archive, is a crate.
    ("kit-data-manager-ro-crate-java-69ca0a6/ro-crate-metadata.json", False),
    # So is an example a specification publishes as such.
    ("process_run_crate/example1/ro-crate-metadata.json", False),
    ("ro-crate-metadata.json", False),
    ("", False),                          # a manifest deposited on its own
    ("latest/ro-crate-metadata.json", False),
])
def test_a_manifest_from_a_test_folder_is_a_fixture(member, fixture):
    assert rc.in_test_folder(member) is fixture


def test_a_fixture_is_left_out_and_reported(tmp_path, monkeypatch):
    corpus = tmp_path / "rocrates"
    corpus.mkdir()
    (corpus / "1_release.json").write_text(json.dumps(crate({"license": "MIT"})))
    (corpus / "2_library.json").write_text(json.dumps(crate({})))
    records = tmp_path / "corpus_records.tsv"
    records.write_text("path\trecord\tkey\tmember\tmd5\n"
                       "rocrates/1_release.json\t1\trelease.zip\trelease/ro-crate-metadata.json\t\n"
                       "rocrates/2_library.json\t2\tlib.zip\tlib-1.0/test/data/ro-crate-metadata.json\t\n")
    monkeypatch.setattr(rc, "CORPUS", corpus)
    monkeypatch.setattr(rc, "RECORDS", records)
    monkeypatch.setattr(rc, "RESULTS", tmp_path)
    s = rc.analyse()
    assert (s["corpus_files"], s["crates"]) == (2, 1)
    assert s["test_fixtures_skipped"] == [
        {"file": "2_library.json", "member": "lib-1.0/test/data/ro-crate-metadata.json"}]
    assert s["indicators"]["R1.1-01M"]["n"] == 1


# ── Table 5 ──────────────────────────────────────────────────────────────────

def test_table_rows_follow_table_4_and_name_real_keys():
    # Every row's keys exist in the scripts that produce them, in Table 4's order.
    import intersection as ix
    order = [ind.id for ind in ix.record_indicators()]
    firsts = [ids.split(",")[0] for ids, *_ in ct.ROWS]
    assert firsts == sorted(firsts, key=order.index)
    for ids, _, mkey, rkey in ct.ROWS:
        assert mkey is None or mkey in mc.INDICATORS
        assert rkey in rc.INDICATORS


def test_table_marks():
    assert ct.marks({"unit": "plan", "evidence": "a person"}) == "a"
    assert ct.marks({"unit": "dataset", "evidence": "a standard (intent)"}) == "b"
    assert ct.marks({"unit": "dataset", "evidence": "a licence"}) == ""


# ── fetching the corpus by identifier (no network) ───────────────────────────

def test_the_records_name_every_fingerprinted_file_as_the_harvest_did():
    # read_records() also checks that the list and SHA256SUMS name the same files.
    rows = fc.read_records()
    assert Counter(r["path"].split("/")[0] for r in rows) == {"madmps": 28, "rocrates": 59}
    for r in rows:
        corpus, name = r["path"].split("/")
        cut = 60 if corpus == "madmps" else 50          # as each harvest() truncates
        assert name == f"{r['record']}_{Path(r['key']).stem[:cut]}.json", r["path"]
        # A zip archive, and only an archive, says which member was read.
        assert bool(r["member"]) == r["key"].lower().endswith(".zip"), r["path"]
        assert re.fullmatch(r"[0-9a-f]{32}", r["md5"]), r["path"]


def test_a_file_is_written_as_the_harvest_wrote_it():
    crate = {"@context": "https://w3id.org/ro/crate/1.1/context",
             "@graph": [{"@id": "./", "name": "Ñandú"}]}
    deposited = json.dumps(crate).encode("utf-8")
    written = fc.as_analyzed(deposited)
    assert written == json.dumps(crate, indent=1).encode()
    assert b"\\u00d1and\\u00fa" in written                # escaped, as json.dumps did
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("repo-1a2b3c/test/data/ro-crate-metadata.json", b"{}")
        z.writestr("repo-1a2b3c/ro-crate-metadata.json", deposited)
    assert fc.as_analyzed(archive.getvalue(), "repo-1a2b3c/ro-crate-metadata.json") == written


class _FakeZenodo:
    """Answers every download from a dict of link -> bytes, and records the links asked."""

    def __init__(self, files):
        self.files, self.asked, self.headers = files, [], {}

    def get(self, link, timeout):
        self.asked.append(link)
        return types.SimpleNamespace(status_code=200, content=self.files[link], headers={},
                                     raise_for_status=lambda: None)


def _row(path, content, **change):
    row = {"path": path, "record": "1", "key": Path(path).name, "member": "",
           "md5": hashlib.md5(content).hexdigest(),
           "sha256": hashlib.sha256(fc.as_analyzed(content)).hexdigest()}
    return row | change


def test_only_a_file_that_passes_both_checksums_is_written(tmp_path):
    plan = json.dumps({"dmp": {"title": "A plan"}}).encode()
    ok = _row("madmps/1_ok.json", plan)
    replaced = _row("madmps/1_replaced.json", plan, md5="0" * 32)     # Zenodo has another file
    unlisted = _row("madmps/1_unlisted.json", plan, sha256="0" * 64)  # not the analyzed bytes
    present = _row("madmps/1_present.json", plan)
    (tmp_path / "madmps").mkdir()
    (tmp_path / present["path"]).write_bytes(fc.as_analyzed(plan))
    zenodo = _FakeZenodo({fc.url(r): plan for r in (ok, replaced, unlisted, present)})

    counts, failures = fc.fetch([ok, replaced, unlisted, present], tmp_path, zenodo, pause=0)

    assert counts == {"downloaded": 1, "already present": 1}
    assert [path for path, _ in failures] == [replaced["path"], unlisted["path"]]
    assert (tmp_path / ok["path"]).read_bytes() == fc.as_analyzed(plan)
    assert not (tmp_path / replaced["path"]).exists()
    assert not (tmp_path / unlisted["path"]).exists()
    assert fc.url(present) not in zenodo.asked


def test_a_slash_in_a_file_name_stays_in_the_link():
    assert fc.url({"record": "21290575", "key": "ResearchObject/ro-crate-py-0.15.1.zip"}) == (
        "https://zenodo.org/api/records/21290575/files/ResearchObject/ro-crate-py-0.15.1.zip/content")
    assert fc.url({"record": "5075530", "key": "DMPOpenAIRE NEXUS0.json"}).endswith(
        "/files/DMPOpenAIRE%20NEXUS0.json/content")


# ── the harvested corpus (skipped without data/) ─────────────────────────────

needs_corpus = pytest.mark.skipif(
    not (DATA / "madmps").is_dir() or not (DATA / "rocrates").is_dir(),
    reason="the harvested corpus is not in data/")


@needs_corpus
def test_the_corpus_is_the_fingerprinted_one():
    for line in (DATA / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        assert hashlib.sha256((DATA / name).read_bytes()).hexdigest() == digest, name
    listed = {line.split(maxsplit=1)[1] for line in (DATA / "SHA256SUMS").read_text().splitlines()}
    present = {str(p.relative_to(DATA)) for d in ("madmps", "rocrates")
               for p in (DATA / d).glob("*.json")}
    assert present == listed


@needs_corpus
def test_published_madmp_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(mc, "RESULTS", tmp_path)
    s = mc.analyse()
    assert (s["corpus_files"], s["plans"], s["datasets"]) == (28, 27, 131)
    assert s["conforms_to_schema"] == {"1.1": 7, "1.2": 3, "1.3": 3}
    assert s["loads_madmpy_v1_1_model"] == 6
    assert s["plan_measures"]["contact is an ORCID"] == 7
    g = s["groups"]
    assert (g["course"]["plans"], g["argos"]["plans"], g["other"]["plans"]) == (7, 19, 1)
    assert g["course"]["contact is an ORCID"] == 7 and g["course"]["conforms to 1.1"] == 7
    got = {k: (v["n"], v["of"]) for k, v in s["indicators"].items()}
    assert got == {"F2-01M": (34, 131), "A1-01M": (61, 131), "I2-01M": (0, 131),
                   "I3-01M": (21, 27), "R1-01M": (103, 131), "R1.1-01M": (17, 131),
                   "R1.1-02M": (12, 131), "R1.3-01M": (15, 131)}


@needs_corpus
def test_published_rocrate_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(rc, "RESULTS", tmp_path)
    s = rc.analyse()
    # Five files are test fixtures of RO-Crate software, two of them the same
    # file, which was the one repeat in the corpus. 59 files, 54 crates.
    assert (s["corpus_files"], s["crates"]) == (59, 54)
    assert sorted(f["file"].split("_")[0] for f in s["test_fixtures_skipped"]) == [
        "17805483", "18960736", "20847216", "21290575", "8127644"]
    assert s["duplicates_skipped"] == []
    # Three placeholder ORCIDs do not count, and three standard licenses do.
    assert s["person_properties"] == {"Person": 396, "@id is an ORCID": 382,
                                      "identifier property": 2, "affiliation": 205}
    got = {k: v["n"] for k, v in s["indicators"].items()}
    assert got == {"F2-01M": 29, "A1-01M": 5, "I2-01M": 0, "I3-01M": 39, "I3-02M": 22,
                   "R1-01M": 47, "R1.1-01M": 51, "R1.1-02M": 45, "R1.2-01M": 33,
                   "R1.3-01M": 34}
    # The corpus size and the File entities are counted under different keys.
    assert s["file_properties"]["File"] == 1212
