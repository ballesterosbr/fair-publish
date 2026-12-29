"""
The state file, the only record of which deposits exist.

It cannot be rebuilt: if it is lost or truncated, the next release creates a
second set of records instead of updating the first, and a published record
cannot be withdrawn. Hence the tests past the happy path.
"""

from __future__ import annotations

import json

import pytest

from fair_publish.state import (dataset_key, load, record_id, save,
                                state_filename)


class Bag:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def test_missing_file_is_an_empty_state_not_an_error(tmp_path):
    """A first run has no state, and that is the normal case rather than a fault."""
    assert load(tmp_path) == {}


def test_round_trip(tmp_path):
    state = {"doi:10.5281/zenodo.1": {"record_id": "1", "policy_version": "1.0",
                                      "plan_version": "v1.0.0"}}
    save(tmp_path, state)
    assert load(tmp_path) == state


def test_legacy_string_entries_are_migrated(tmp_path):
    """Older files stored a bare record id. They must keep working."""
    (tmp_path / "zenodo_state.json").write_text(json.dumps({"a": "12345"}))
    entry = load(tmp_path)["a"]
    assert entry["record_id"] == "12345"
    assert entry["policy_version"] == "unknown"
    assert entry["plan_version"] == "unknown", (
        "a missing key and an unknown value read very differently to a caller")


def test_entries_written_before_plan_version_existed_gain_the_key(tmp_path):
    """Records deposited by an earlier release have policy but not plan version."""
    (tmp_path / "zenodo_state.json").write_text(
        json.dumps({"a": {"record_id": "1", "policy_version": "2.0"}}))
    entry = load(tmp_path)["a"]
    assert entry["policy_version"] == "2.0", "an existing value is not overwritten"
    assert entry["plan_version"] == "unknown"


@pytest.mark.parametrize("content,reason", [
    ("{not json", "malformed JSON"),
    ('["a", "b"]', "a list where an object was expected"),
    ('{"a": 42}', "an entry that is neither a string nor an object"),
])
def test_a_damaged_state_file_stops_the_run(tmp_path, content, reason):
    """Refusing beats guessing: a wrong reading here duplicates permanent records."""
    (tmp_path / "zenodo_state.json").write_text(content)
    with pytest.raises(ValueError):
        load(tmp_path)


def test_save_leaves_no_temporary_file_behind(tmp_path):
    save(tmp_path, {"a": {"record_id": "1"}})
    assert [p.name for p in tmp_path.iterdir()] == ["zenodo_state.json"]


def test_save_replaces_rather_than_appends(tmp_path):
    save(tmp_path, {"a": {"record_id": "1"}})
    save(tmp_path, {"b": {"record_id": "2"}})
    assert set(load(tmp_path)) == {"b"}


def test_record_id_explains_itself_when_the_entry_is_unusable():
    """The alternative is a bare KeyError from inside an adapter mid-deposit."""
    with pytest.raises(ValueError) as exc:
        record_id({"policy_version": "1.0"})
    assert "record_id" in str(exc.value)


def test_each_target_gets_its_own_state_file():
    assert state_filename("Zenodo") == "zenodo_state.json"
    assert state_filename(" dataverse ") == "dataverse_state.json"


def test_dataset_key_is_the_identifier_and_is_stripped():
    ds = Bag(dataset_id=Bag(identifier="  doi:10.5281/zenodo.9  "))
    assert dataset_key(ds) == "doi:10.5281/zenodo.9"


def test_dataset_without_an_identifier_has_no_key():
    """Adapters use the empty key to skip rather than collide in the state map."""
    assert dataset_key(Bag()) == ""
    assert dataset_key(Bag(dataset_id=Bag(identifier=None))) == ""
