"""
The delivery check: which elements each rule reads and each adapter writes.

The tests pin what the check observes, so that a change to an adapter's mapping
that drops or adds evidence shows up here and in the warnings, not in a deposit.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from fair_publish import delivery
from fair_publish.adapters import KNOWN_TARGETS, injected_writes
from fair_publish.rda_standard import validate_document
from fair_publish.rules import DEFAULT_RULES

EXAMPLE = Path("example")


def _example(module: str, cls: str):
    spec = importlib.util.spec_from_file_location(f"{module}_delivery",
                                                  EXAMPLE / f"{module}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return getattr(mod, cls)()


@pytest.mark.parametrize("variation", delivery.VARIATIONS, ids=lambda v: v.change)
def test_every_variant_conforms_to_the_standard_and_differs_from_the_base(variation):
    """A variant the standard rejects would measure nothing a plan can say."""
    doc = delivery.variant_document(variation)
    validate_document(doc, source=variation.change)
    assert doc != delivery.base_document()


def test_what_each_adapter_writes():
    """The fourth condition, per element. Pinned so a mapping change is seen."""
    common = {"dataset.title", "dataset.description", "dataset.keyword",
              "dataset.creator", "dataset.distribution",
              "dataset.distribution[].data_access", "dataset.distribution[].license"}
    assert delivery.writes("zenodo") == common | {"dataset.related_identifier",
                                                  "dmp.project[].funding"}
    assert delivery.writes("dataverse") == common | {"dataset.issued", "dmp.contact",
                                                     "dmp.project[].funding"}


@pytest.mark.parametrize("target", KNOWN_TARGETS)
def test_every_field_the_plan_does_not_determine_is_declared(target):
    """A field no element of the plan determines has to be declared as injected.
    The set is derived from the adapter's own mapping, so a field added without
    a declaration fails here."""
    assert delivery.undetermined(target) == set(injected_writes(target))


def test_the_fields_each_adapter_injects():
    """Pinned, like what each adapter writes: the upload type and the release tag
    as version on Zenodo, and the catch-all subject on Dataverse."""
    assert delivery.undetermined("zenodo") == {"upload_type", "version"}
    assert delivery.undetermined("dataverse") == {"subject"}


@pytest.mark.parametrize("element", [
    "dataset.dataset_id", "dataset.distribution[].format",
    "dataset.personal_data", "dataset.sensitive_data",
])
def test_evidence_no_adapter_writes(element):
    """Elements a rule can check that no adapter delivers, observed and not listed."""
    assert element not in delivery.writes("zenodo")
    assert element not in delivery.writes("dataverse")


def test_funding_reaches_dataverse_always_and_zenodo_on_a_condition():
    """Dataverse takes a grant as grantNumber. Zenodo takes one only if its award
    vocabulary lists it under the plan's number, which the adapter asks at
    deposit and the offline mapping cannot see, so the adapter declares it and
    the loader reports it."""
    rule = next(r for r in DEFAULT_RULES if r.name == "Funding/grant present")
    assert "dmp.project[].funding" in delivery.writes("dataverse")
    assert "dmp.project[].funding" in delivery.writes("zenodo")
    assert delivery.findings(rule, ["dataverse"]) == []
    [found] = delivery.findings(rule, ["zenodo"])
    assert "writes only for a grant Zenodo's award vocabulary lists" in found


def test_what_the_default_rules_read():
    observed = {r.name: delivery.reads(r) for r in DEFAULT_RULES}
    assert observed == {
        "Creator ORCID present": {"dataset.creator"},
        "ORCID format valid": {"dataset.creator"},
        "Title length": {"dataset.title"},
        "Description length": {"dataset.description"},
        "At least one subject keyword": {"dataset.keyword"},
        "License present": {"dataset.distribution", "dataset.distribution[].license"},
        "License recognized (SPDX)": {"dataset.distribution",
                                      "dataset.distribution[].license"},
        "Access rights stated": {"dataset.distribution"},
        "Distribution present": {"dataset.distribution"},
        "Non-proprietary file formats": {"dataset.distribution[].format"},
        "Funding/grant present": {"dmp.project[].funding"},
        "Open access has license": {"dataset.distribution[].license"},
    }


@pytest.mark.parametrize("target, expected", [
    ("zenodo", {"Non-proprietary file formats", "Funding/grant present"}),
    ("dataverse", {"Non-proprietary file formats"}),
])
def test_what_the_default_policy_checks_and_a_target_does_not_receive(target, expected):
    flagged = {r.name for r in DEFAULT_RULES if delivery.findings(r, [target])}
    assert flagged == expected


def test_the_patient_data_rule_is_flagged_at_both_targets():
    """personal_data never leaves the plan, whatever FAIR letters the rule names."""
    found = delivery.findings(_example("biomedical_rules", "PatientDataStatement"),
                              ["zenodo", "dataverse"])
    assert len(found) == 2
    assert all("zenodo and dataverse adapters do not write" in f for f in found)
    assert any("dataset.personal_data" in f for f in found)


def test_the_snomed_rule_is_delivered_to_zenodo():
    """Zenodo receives a recognized term as a subject, so the rule is delivered."""
    rule = _example("biomedical_rules", "SnomedCtKeyword")
    assert delivery.reads(rule) == {"dataset.keyword"}
    assert delivery.findings(rule, ["zenodo", "dataverse"]) == []


def test_a_rule_that_reads_a_document_besides_the_plan_is_flagged():
    found = delivery.findings(_example("dictionary_rules", "VariableUnitsDeclared"),
                              ["zenodo"])
    assert len(found) == 1 and "'dictionary'" in found[0]
    assert "no adapter deposits it" in found[0]
