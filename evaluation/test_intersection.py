"""Tests for intersection.py: the schema walk and the FDMM encoding behind Table 4
and Figure 4.

Run from evaluation/: uv run --project .. pytest test_intersection.py
"""

from collections import Counter

import intersection as ix


# ── the schema walk ──────────────────────────────────────────────────────────

def test_access_is_not_guaranteed_because_a_dataset_need_not_have_a_distribution():
    # data_access is required and closed inside a distribution, but a dataset
    # need not have a distribution, so a conforming plan can state no access.
    for version in ix.VERSIONS:
        got = ix.resolve("dataset.distribution.data_access", version)
        assert got is not None and got.closed
        assert got.required == (False, True)
        assert not got.guaranteed


def test_the_walk_follows_ref_and_oneof():
    # v1.2 and v1.3 define the creator through $ref, and creator_id as one
    # object or a list of them (oneOf). v1.1 has no creator.
    assert ix.resolve("dataset.creator.creator_id", "1.1") is None
    for version in ("1.2", "1.3"):
        got = ix.resolve("dataset.creator.creator_id.identifier", version)
        assert got is not None and got.level == "dataset"
    for version in ix.VERSIONS:
        assert ix.resolve("contact.contact_id.identifier", version).level == "plan"


def test_no_version_defines_a_dataset_version():
    assert all(ix.resolve("dataset.version", v) is None for v in ix.VERSIONS)


SYNTHETIC = {"properties": {"dmp": {"type": "object", "properties": {"dataset": {
    "type": "array", "items": {
        "type": "object", "required": ["a", "d"], "properties": {
            "a": {"type": "array", "minItems": 1, "items": {
                "type": "object", "required": ["b"],
                "properties": {"b": {"enum": ["x", "y"]}, "c": {"type": "string"}}}},
            "d": {"type": "array", "items": {
                "type": "object", "required": ["b"],
                "properties": {"b": {"enum": ["x"]}}}},
        }}}}}}}


def test_guaranteed_needs_every_step_required_non_empty_and_closed(monkeypatch):
    monkeypatch.setattr(ix, "load_schema", lambda version: SYNTHETIC)
    assert ix.resolve("dataset.a.b", "any").guaranteed
    assert not ix.resolve("dataset.a.c", "any").guaranteed  # optional, and free text
    assert not ix.resolve("dataset.d.b", "any").guaranteed  # d may be an empty list


# ── the FDMM list and its encoding ───────────────────────────────────────────

def test_the_fdmm_list_is_complete():
    # FDMM v1.00, Table 1: 41 indicators, 26 on metadata and 15 on data;
    # 20 essential, 14 important and 7 useful.
    ids = [ind.id for ind in ix.FDMM]
    assert len(ids) == len(set(ids)) == 41
    assert Counter(i[-1] for i in ids) == {"M": 26, "D": 15}
    assert Counter(ind.priority for ind in ix.FDMM) == {
        ix.ESSENTIAL: 20, ix.IMPORTANT: 14, ix.USEFUL: 7}
    assert all(ind.id.startswith(ind.principle + "-") for ind in ix.FDMM)
    assert Counter(ind.scope for ind in ix.FDMM) == {
        ix.PLATFORM: 19, ix.DATA: 7, ix.RECORD: 15}


def test_each_scope_carries_what_it_needs():
    for ind in ix.FDMM:
        if ind.scope == ix.RECORD:
            assert ind.evidence and ind.note, ind.id
        else:
            assert ind.why, ind.id
            assert not (ind.madmp or ind.rocrate or ind.zenodo or ind.dataverse), ind.id
        if ind.scope == ix.DATA:
            assert ind.id.endswith("D"), ind.id


def test_every_madmp_path_exists_in_some_version():
    # A misspelt path would silently read as "absent".
    for ind in ix.FDMM:
        for path in ind.madmp:
            assert any(ix.resolve(path, v) for v in ix.VERSIONS), (ind.id, path)


# ── the figures the paper quotes ─────────────────────────────────────────────

def test_no_record_indicator_is_guaranteed_by_the_standard():
    assert not [(ind.id, v) for ind in ix.record_indicators() for v in ix.VERSIONS
                if ix.madmp_status(ind, v) == ix.GUARANTEED]


def test_v12_and_v13_agree_on_every_record_indicator():
    for ind in ix.record_indicators():
        assert ix.madmp_status(ind, "1.2") == ix.madmp_status(ind, "1.3"), ind.id


def test_the_published_counts():
    # Table 4 and Figure 4 quote these. If one changes, regenerate both and the
    # text that cites them.
    assert ix.count("1.3", "zenodo") == (11, 0)
    assert ix.count("1.1", "zenodo") == (7, 2)
    assert ix.count("rocrate", "zenodo") == (11, 0)
    f = ix.funnel("1.3", "zenodo")
    assert (f["indicators"], f["record"], f["carried"], len(f["enforceable"])) == (41, 15, 11, 11)
