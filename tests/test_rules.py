"""
The rules' logic, and two properties of the whole catalog: each rule declares
its level (the plan or each dataset), and the probes show whether it can fail.
Both are asserted over every rule, so a new rule has to meet them too.
"""

from __future__ import annotations

from collections import Counter

import pytest

from fair_publish import probes
from fair_publish.policy import check_declaration
from fair_publish.rules import (
    ALL_RULES,
    DEFAULT_RULES,
    FDMM_INDICATORS,
    AccessRightsStated,
    FundingPresent,
    LicensePresent,
    OpenAccessHasLicense,
    OrcidFormatValid,
    OrcidPresent,
    TitleLength,
    VersionStringPresent,
)
from fair_publish.validator import DatasetReport, ValidationReport

from conftest import Bag, creator, dataset, distribution, dmp, licence, orcid

# Rules whose verdict is a property of the plan, not of the dataset they are
# handed, read off which object each rule dereferences. Funding is held only on
# the plan's project.
PLAN_LEVEL = {"Funding/grant present"}


# ---------------------------------------------------------------------------
# The version rule (defect 1)
# ---------------------------------------------------------------------------

# DEFECT-1: unreachable rule (dataset version)
def test_version_rule_is_excluded_from_the_defaults():
    """The version rule cannot pass on a plan that keeps to the standard, so the
    default policy leaves it out. The record's version is the release tag,
    declared as injected."""
    assert not any(isinstance(r, VersionStringPresent) for r in DEFAULT_RULES)
    assert probes.defined_by_standard("dataset.version") is False, (
        'the standard defines no dataset.version, in 1.1, 1.2 or 1.3')


# DEFECT-1: unreachable rule (dataset version)
def test_version_rule_logic_is_correct_when_the_field_exists():
    """The rule's logic is right. What keeps it out of the defaults is the
    element: RDA defines no ``dataset.version``."""
    ds_with_version = dataset(version="1.2.0")
    result = VersionStringPresent()(dmp(), ds_with_version)
    assert result.passed, "rule logic is correct when the field is actually present"

    # What a real loaded plan looks like: the attribute is gone.
    ds_as_loaded = dataset()
    assert not VersionStringPresent()(dmp(), ds_as_loaded).passed, (
        "a plan that declares no version fails, which is the correct verdict"
    )


# ---------------------------------------------------------------------------
# Rules at the wrong level (defects 2 and 3)
# ---------------------------------------------------------------------------

# DEFECT-3: rule at the wrong level (funding)
def test_a_plan_level_rule_gives_every_dataset_the_same_verdict():
    """One grant satisfies FundingPresent for every dataset in the plan.

    Not a bug in itself: the standard holds funding on the plan's project, in
    v1.3 as in v1.1. But it means a per-dataset measurement of the same
    attribute is not comparable with the rule's verdict.
    """
    plan = dmp(datasets=[dataset(title="First dataset, long enough title"),
                         dataset(title="Second dataset, long enough title")])
    verdicts = {FundingPresent()(plan, ds).passed for ds in plan.dataset}
    assert len(verdicts) == 1, "verdict varies per dataset; the level is no longer plan-wide"


# DEFECT-2: rule at the wrong level (ORCID)
def test_a_contact_orcid_no_longer_passes_datasets_whose_creators_nobody_identified():
    """The rule reads each dataset's own creators (``dataset.creator``, since
    v1.2), so a dataset that names none fails even though the plan's contact
    has an ORCID."""
    identified = dataset(title="First dataset, long enough title", creators=[creator()])
    unidentified = dataset(title="Second dataset, long enough title")
    plan = dmp(datasets=[identified, unidentified])
    assert plan.contact.contact_id.type.endswith("orcid"), "the contact has one"
    assert OrcidPresent()(plan, identified).passed
    result = OrcidPresent()(plan, unidentified)
    assert not result.passed
    assert "names no creator" in result.message


def test_a_creator_identified_only_locally_does_not_count():
    ds = dataset(creators=[creator(orcid_id=None)])
    assert not OrcidPresent()(dmp(), ds).passed


def test_the_orcid_format_rule_reads_the_people_the_record_will_credit():
    """The format rule checks the ORCIDs the adapters will write, no others.

    Those are the dataset's creators when it names any, and the plan's contact
    and contributors when it does not, because the adapters then credit them.
    """
    malformed_contact = dmp(contact=Bag(name="A Researcher",
                                        contact_id=orcid("not-an-orcid")))
    named = dataset(creators=[creator()])
    assert OrcidFormatValid()(malformed_contact, named).passed, (
        "the contact is not on this record, so its ORCID is not checked here")
    assert not OrcidFormatValid()(malformed_contact, dataset()).passed, (
        "with no creators the record credits the contact, so its ORCID is checked")
    bad_creator = dataset(creators=[creator(orcid_id="0000-0002-1825")])
    assert not OrcidFormatValid()(dmp(), bad_creator).passed


def test_an_orcid_written_as_a_url_is_well_formed():
    """The standard's own examples write ORCIDs as https://orcid.org/ URLs."""
    ds = dataset(creators=[creator(orcid_id="https://orcid.org/0000-0002-1825-0097")])
    assert OrcidPresent()(dmp(), ds).passed
    assert OrcidFormatValid()(dmp(), ds).passed


def test_a_creator_id_may_be_a_list():
    """Since v1.2 a person's identifier may be a list; the ORCID can be any entry."""
    person = Bag(name="Carberry, Josiah",
                 creator_id=[Bag(identifier="staff-0042", type="other"),
                             Bag(identifier="0000-0002-1825-0097", type="orcid")])
    assert OrcidPresent()(dmp(), dataset(creators=[person])).passed


@pytest.mark.parametrize("declared", ["open", "restricted", "shared", "closed"])
def test_every_access_value_the_standard_admits_is_accepted(declared):
    """v1.3 added ``restricted`` and deprecated ``shared``, which it still accepts."""
    ds = dataset(distributions=[distribution(data_access=declared)])
    assert AccessRightsStated()(dmp(), ds).passed


# DEFECT-2: rule at the wrong level (ORCID)
def test_every_rule_declares_its_level_and_the_indicators_it_checks():
    """The level must be declared, not inferred. Checked by the function the
    loader applies to an organization's own rules, over the whole catalog."""
    for rule in ALL_RULES:
        check_declaration(rule, rule.name)


def test_the_indicator_vocabulary_is_the_maturity_model():
    """The 41 indicators of the FAIR Data Maturity Model v1.00, by principle."""
    assert len(FDMM_INDICATORS) == 41
    assert Counter(i[0] for i in FDMM_INDICATORS) == {"F": 7, "A": 12, "I": 12, "R": 10}


def test_the_report_shows_each_verdicts_indicators_and_level():
    """A consumer of the report can tell whether 'Funding/grant present' failing
    means *this dataset* lacks funding or *the plan* does."""
    plan = dmp(datasets=[dataset()])
    ds = plan.dataset[0]
    report = ValidationReport(dmp_title="A plan", datasets=[DatasetReport(
        "A dataset", "doi:10.1234/x",
        [FundingPresent()(plan, ds), VersionStringPresent()(plan, ds),
         TitleLength()(plan, ds)])])
    text = report.summary()
    assert "[I3-01M] Funding/grant present (plan)" in text
    assert "[—] Version string present" in text, "a requirement no indicator asks for"
    assert "[F2-01M] Title length\n" in text + "\n", "dataset level carries no suffix"
    as_json = report.to_dict()["datasets"][0]["results"][0]
    assert as_json["indicators"] == ["I3-01M"]
    assert as_json["level"] == "plan"


# DEFECT-3: rule at the wrong level (funding)
def test_declared_levels_match_what_the_rules_actually_read():
    mismatched = [r.name for r in DEFAULT_RULES
                  if (getattr(r, "level", None) == "plan") != (r.name in PLAN_LEVEL)]
    assert not mismatched, f"declared level disagrees with the object read: {mismatched}"


# ---------------------------------------------------------------------------
# License rules — falsifiable
# ---------------------------------------------------------------------------

def test_licence_rules_are_falsifiable_on_documents_the_standard_accepts():
    """Both license rules fail on ``license: []``, which the RDA schema accepts,
    so they can fail and carry information."""
    empty = dataset(distributions=[distribution(licenses=[])])
    assert not LicensePresent()(dmp(), empty).passed
    assert not OpenAccessHasLicense()(dmp(), empty).passed


# DEFECT-1: unreachable rule (dataset version)
def test_reachability_is_observed_rather_than_declared():
    """Whether a rule can fail is observed on the probe plans, not declared by
    hand (test_probes.py). A rule that cannot fail reports a pass that carries
    no information and inflates the apparent coverage of a policy."""
    assert not any(hasattr(r, "reachable") for r in ALL_RULES)
    assert all(probes.observe(r).passes_somewhere for r in DEFAULT_RULES)
