"""
The structural gate: conformance is decided by the standard's own JSON Schema.

The tests separate what the standard rejects from what the policy rejects. A
plan without a license conforms and fails the license rules, and a tool that
treats it as a parse error enforces its parser, not the standard.
"""

from __future__ import annotations

import json

import pytest

from fair_publish.rda_standard import SchemaError
from fair_publish.validator import check_schema

EXAMPLE = "example/dmp.json"


def _mutated(tmp_path, mutate):
    doc = json.loads(open(EXAMPLE).read())
    mutate(doc["dmp"])
    p = tmp_path / "dmp.json"
    p.write_text(json.dumps(doc))
    return p


def test_the_shipped_example_conforms(tmp_path):
    """The gate must still admit a valid document, or failing closed is trivial."""
    check_schema(_mutated(tmp_path, lambda d: None))


@pytest.mark.parametrize("label,mutate", [
    ("data_access missing", lambda d: [dist.pop("data_access", None)
                                       for ds in d["dataset"]
                                       for dist in ds["distribution"]]),
    ("ethical_issues_exist missing", lambda d: d.pop("ethical_issues_exist", None)),
    ("dataset list missing", lambda d: d.pop("dataset", None)),
])
def test_documents_the_standard_rejects_are_rejected(tmp_path, label, mutate):
    """Each of these omits something the RDA schema marks required."""
    with pytest.raises(SchemaError):
        check_schema(_mutated(tmp_path, mutate))


def test_a_missing_licence_is_not_a_schema_error(tmp_path):
    """The standard does not require ``license``. A plan without one conforms,
    loads and fails the license rules, so the author sees which rule objected."""
    check_schema(_mutated(tmp_path, lambda d: [dist.pop("license", None)
                                               for ds in d["dataset"]
                                               for dist in ds["distribution"]]))


def test_rejection_names_the_offending_element(tmp_path):
    """A gate that only says "invalid" moves the work to the author."""
    p = _mutated(tmp_path, lambda d: [dist.pop("data_access", None)
                                      for ds in d["dataset"]
                                      for dist in ds["distribution"]])
    with pytest.raises(SchemaError) as exc:
        check_schema(p)
    message = str(exc.value)
    assert "data_access" in message
    assert "distribution" in message, "the path, not just the property name"
