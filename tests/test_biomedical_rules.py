"""
The example biomedical rules (``extra_rules``), run on plans loaded through madmpy.

Attribute bags (conftest.py) hide the types the model produces: madmpy gives
``personal_data`` as the enum ``YesNoUnknown.YES``, whose ``str()`` is
``"yesnounknown.yes"``, so a rule comparing it with ``"yes"`` could never fail
on a real plan. These tests load a real plan for that reason.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from fair_publish.validator import _load_dmp

from conftest import dataset, dmp

EXAMPLE = Path("example/dmp.json")
RULES = Path("example/biomedical_rules.py")

GOVERNED = ("Pseudonymised survey responses, collected under informed consent and "
            "approved by the institutional ethics committee.")
UNGOVERNED = "Survey responses from a social contact study across five countries."


@pytest.fixture(scope="module")
def biomedical():
    spec = importlib.util.spec_from_file_location("biomedical_rules", RULES)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def loaded(tmp_path, **fields):
    """The example plan with its first dataset's ``fields`` replaced, loaded by madmpy."""
    doc = json.loads(EXAMPLE.read_text())
    doc["dmp"]["dataset"][0].update(fields)
    path = tmp_path / "dmp.json"
    path.write_text(json.dumps(doc))
    plan = _load_dmp(path)
    return plan, plan.dataset[0]


@pytest.mark.parametrize("personal, sensitive, description, passes", [
    # The case the enum comparison let through: personal data, no framework named.
    ("yes", "no", UNGOVERNED, False),
    ("no", "yes", UNGOVERNED, False),
    ("yes", "no", GOVERNED, True),
    ("no", "no", UNGOVERNED, True),
])
def test_patient_data_statement_on_a_loaded_plan(tmp_path, biomedical, personal,
                                                 sensitive, description, passes):
    plan, ds = loaded(tmp_path, personal_data=personal, sensitive_data=sensitive,
                      description=description)
    result = biomedical.PatientDataStatement()(plan, ds)
    assert result.passed is passes, result.message


def test_patient_data_statement_still_reads_plain_strings(biomedical):
    """Rules also receive plain values, e.g. from the bags the rest of the suite uses."""
    ds = dataset(description=UNGOVERNED)
    ds.personal_data, ds.sensitive_data = "yes", "no"
    assert biomedical.PatientDataStatement()(dmp(), ds).passed is False
