"""
The probe plans: reachability and level, observed by running each rule.

The tests rebuild three faulty rules as they were (the version rule, the ORCID
rule of the first version, and an example rule that compared an enum with a
string) and check that the probes report each. They also check what the probes
say about the shipped rules.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from fair_publish import policy as policy_mod
from fair_publish import probes
from fair_publish.rda_standard import validate_document
from fair_publish.rules import (
    ALL_RULES,
    DEFAULT_RULES,
    OrcidPresent,
    TitleLength,
    VersionStringPresent,
    result,
)

EXAMPLE_RULES = Path("example/biomedical_rules.py")


def _example_module():
    spec = importlib.util.spec_from_file_location("biomedical_rules_probe", EXAMPLE_RULES)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# The probes themselves
# ---------------------------------------------------------------------------

def test_the_probe_plans_conform_to_the_standard():
    """Otherwise a finding could be an artifact of a plan no author can write."""
    for name, doc in probes.documents().items():
        validate_document(doc, source=f"probe plan {name!r}")


def test_the_probe_plans_load_as_a_real_plan_does():
    """Through the validator's own loader, so a rule meets the model's types:
    ``personal_data`` arrives as an enum, not as the string 'yes'."""
    loaded = dict(probes._loaded())
    assert set(loaded) == {"bare", "full"}
    for dmp in loaded.values():
        assert len(dmp.dataset) == len(probes.DATASETS)
    bad = loaded["full"].dataset[probes.DATASETS.index("bad")]
    assert type(bad.personal_data) is not str and str(bad.personal_data) != "yes"


def test_the_plans_differ_where_the_level_check_needs_them_to():
    """The level check compares plans, so they must differ in what a plan holds
    (an identified contact, funding) and not only in their datasets."""
    bare, full = (probes.documents()[n]["dmp"] for n in ("bare", "full"))
    assert bare["contact"]["contact_id"]["type"] != "orcid"
    assert full["contact"]["contact_id"]["type"] == "orcid"
    assert "project" not in bare and full["project"][0]["funding"]
    assert bare["dataset"] == full["dataset"]


# ---------------------------------------------------------------------------
# The defects, rebuilt as they were
# ---------------------------------------------------------------------------

# DEFECT-1: unreachable rule (dataset version)
def test_the_version_rule_is_reported_as_unable_to_pass():
    found = probes.findings(VersionStringPresent())
    assert len(found) == 1
    assert "passed on none of the probe plans" in found[0]
    assert "dataset.version" in found[0] and "does not define" in found[0]


class ContactOrcidPresent:
    """'Creator ORCID present' as the first version had it: reported per
    dataset, while it read the plan's contact and contributors."""
    name = "Creator ORCID present, first version"
    severity = "warning"
    indicators = ("I3-01M",)
    level = "dataset"

    def __call__(self, dmp, dataset):
        contact_id = getattr(getattr(dmp, "contact", None), "contact_id", None)
        has_orcid = (str(getattr(contact_id, "type", "")).lower() == "orcid"
                     and bool(getattr(contact_id, "identifier", "")))
        for contributor in getattr(dmp, "contributor", None) or []:
            cid = getattr(contributor, "contributor_id", None)
            if str(getattr(cid, "type", "")).lower() == "orcid":
                has_orcid = True
        return result(self, "dmp.contact.contact_id", has_orcid,
                      "No ORCID for the plan's contact or contributors.")


# DEFECT-2: rule at the wrong level (ORCID)
def test_a_rule_reported_per_dataset_that_reads_the_plan_is_found():
    """Defect 2: one ORCID on the plan's contact passed every dataset."""
    found = probes.findings(ContactOrcidPresent())
    assert len(found) == 1
    assert "declared level 'dataset'" in found[0] and "follows the plan" in found[0]
    assert probes.findings(OrcidPresent()) == [], "the rule as it is now reads each dataset"


def test_the_patient_data_rule_that_could_not_fail_is_found(monkeypatch):
    """The enum defect: ``str(YesNoUnknown.YES)`` is 'YesNoUnknown.YES', so a
    comparison with 'yes' never held and the governance check never ran."""
    module = _example_module()
    assert probes.findings(module.PatientDataStatement()) == [], "as fixed"
    monkeypatch.setattr(module, "_yes_no",
                        lambda value: str(value or "").strip().lower())
    found = probes.findings(module.PatientDataStatement())
    assert len(found) == 1 and "failed on none of the probe plans" in found[0]


def test_a_rule_declared_plan_level_that_reads_each_dataset_is_found():
    """The report would mark it '(plan)', telling the reader one verdict covers
    every dataset, when the verdicts differ."""
    class TitleLengthDeclaredPlanLevel(TitleLength):
        name = "Title length, declared plan-level"
        level = "plan"
    found = probes.findings(TitleLengthDeclaredPlanLevel())
    assert len(found) == 1 and "declared level 'plan'" in found[0]


# ---------------------------------------------------------------------------
# What the probes do with a rule that misbehaves
# ---------------------------------------------------------------------------

class _Base:
    severity = "error"
    indicators = ()
    level = "dataset"


def test_a_rule_that_raises_on_a_conforming_plan_is_reported():
    class FirstKeyword(_Base):
        name = "First keyword is x"
        def __call__(self, dmp, dataset):
            return result(self, "dataset.keyword", dataset.keyword[0] == "x")
    found = probes.findings(FirstKeyword())
    assert len(found) == 1 and "raised TypeError" in found[0]
    assert "dataset 'empty'" in found[0], "it names the probe it failed on"


def test_a_rule_that_returns_no_verdict_is_reported():
    class Silent(_Base):
        name = "Silent"
        def __call__(self, dmp, dataset):
            return None
    found = probes.findings(Silent())
    assert len(found) == 1 and "returned NoneType" in found[0]


def test_a_rule_that_needs_a_value_no_probe_uses_is_reported_as_such():
    """The probes are evidence, not proof: the warning says so, and names what
    the rule read, rather than claiming no plan can pass."""
    class OwnKeyword(_Base):
        name = "Keyword from our own list"
        def __call__(self, dmp, dataset):
            return result(self, "dataset.keyword",
                          "ACME-0001" in (dataset.keyword or []))
    found = probes.findings(OwnKeyword())
    assert len(found) == 1
    assert "needs a value no probe uses" in found[0] and "dataset.keyword" in found[0]


def test_a_rule_that_reads_a_declared_document_is_not_probed():
    """Its verdict depends on the document, which the probes do not have."""
    class NeedsDictionary(_Base):
        name = "Needs dictionary"
        reads = ("dictionary",)
        def __call__(self, dmp, dataset):
            raise AssertionError("must not be called")
    assert probes.findings(NeedsDictionary()) == []


# ---------------------------------------------------------------------------
# The shipped rules
# ---------------------------------------------------------------------------

def test_the_shipped_rules_can_pass_and_fail_at_their_declared_level():
    """Every rule of the default policy, and the example's."""
    example = _example_module()
    rules = list(DEFAULT_RULES) + [example.SnomedCtKeyword(), example.PatientDataStatement()]
    assert {r.name: probes.findings(r) for r in rules if probes.findings(r)} == {}


def test_the_identifier_rule_left_the_default_policy_because_it_cannot_fail():
    """'Dataset identifier present' cannot fail on a plan that loads: the
    standard requires dataset_id.identifier and madmpy refuses an empty one.
    The probes showed it, so it left the default policy. It stays in the
    catalog, and a policy that selects it is told why it adds nothing."""
    rule = next(r for r in ALL_RULES if r.name == "Dataset identifier present")
    assert rule.name not in {r.name for r in DEFAULT_RULES}
    [finding] = probes.findings(rule)
    assert "repeats what loading the plan already enforces" in finding


def test_the_loader_reports_what_the_probes_find_once(tmp_path, capsys):
    """Selecting the version rule warns when the policy is read, not when a
    release fails, and a run over many plans says it once."""
    policy_mod._WARNED_BY_PROBES.clear()
    path = tmp_path / "policy.yml"
    path.write_text("rules:\n  - name: Version string present\n    severity: warning\n")
    policy_mod.load(path)
    policy_mod.load(path)
    err = capsys.readouterr().err
    assert err.count("rule 'Version string present' passed on none") == 1
