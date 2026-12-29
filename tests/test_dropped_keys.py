"""
Keys the standard does not define are reported on load.

The standard has no ``dataset.version``, but an author may write one and the
schema allows extra keys, so a rule that reads it depends on a key outside the
standard. This is not part of the madmpy compatibility shim
(test_rda_standard.py).
"""

from __future__ import annotations

import contextlib
import io
import json

import pytest

import madmpy

from fair_publish.rda_standard import SPEC_VERSION, validate_document
from fair_publish.validator import _load_dmp, _report_dropped_keys

EXAMPLE = "example/dmp.json"


@pytest.fixture(scope="module")
def model():
    with contextlib.redirect_stdout(io.StringIO()):
        madmpy.set_version(SPEC_VERSION)
        return madmpy.load()


def test_a_key_the_standard_does_not_define_is_reported(tmp_path, capsys):
    """The standard permits the extra key and defines no element for it, so the
    key is reported whatever the loader does with it."""
    doc = json.loads(open(EXAMPLE).read())
    for ds in doc["dmp"]["dataset"]:
        ds["version"] = "1.2.0"
    validate_document(doc)                       # the standard allows the extra key
    p = tmp_path / "dmp.json"
    p.write_text(json.dumps(doc))

    with contextlib.redirect_stdout(io.StringIO()):
        loaded = _load_dmp(p, skip_schema=True)
    err = capsys.readouterr().err
    assert "dmp.dataset[0].version" in err, "the author is told"
    assert "non-standard extension" in err, "and told what it means"
    assert "version" not in model_fields_of(loaded.dataset[0]), (
        "the standard defines no dataset.version; if it ever does, the rule that "
        "reads one becomes ordinary and this test is the place that says so")


def model_fields_of(obj) -> set:
    return set(getattr(type(obj), "model_fields", {}))


def test_every_dropped_key_is_named(model):
    """A plan can lose several keys at once; a partial report is worse than none."""
    raw = json.loads(open(EXAMPLE).read())["dmp"]
    raw["dataset"][0]["version"] = "1.0.0"
    raw["dataset"][0]["invented_field"] = "x"
    dropped = _report_dropped_keys(raw, model)
    assert any(d.endswith(".version") for d in dropped)
    assert any(d.endswith(".invented_field") for d in dropped)


def test_a_clean_plan_reports_nothing(model):
    """Otherwise the diagnostic becomes noise and stops being read."""
    raw = json.loads(open(EXAMPLE).read())["dmp"]
    assert _report_dropped_keys(raw, model) == []
