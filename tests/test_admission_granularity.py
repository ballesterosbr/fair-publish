"""
Admission decided by omission (defect 4).

Atomic admission, where one failing dataset holds back every other, is a
defensible choice, but it was never declared. The policy now declares
``admission``, and the report carries the mode that produced it.
"""

from __future__ import annotations

import pytest

from fair_publish.rules import RuleResult
from fair_publish.validator import DatasetReport, ValidationReport


def _failing(rule: str = "Access rights stated") -> RuleResult:
    return RuleResult(passed=False, rule=rule, severity="error",
                      field="dataset.distribution[].data_access",
                      message="data_access not stated", indicators=("A1-01M",))


def _passing(rule: str = "Access rights stated") -> RuleResult:
    return RuleResult(passed=True, rule=rule, severity="error",
                      field="dataset.distribution[].data_access",
                      message="OK", indicators=("A1-01M",))


def _report_with_one_failure() -> ValidationReport:
    return ValidationReport(dmp_title="Three datasets, one bad", datasets=[
        DatasetReport("First", "doi:10.5281/zenodo.1", [_passing()]),
        DatasetReport("Second", "doi:10.5281/zenodo.2", [_failing()]),
        DatasetReport("Third", "doi:10.5281/zenodo.3", [_passing()]),
    ])


# DEFECT-4: admission decided by omission
def test_one_failing_dataset_withholds_the_whole_plan():
    """Atomic admission, the default, pinned so a change to it is deliberate."""
    report = _report_with_one_failure()
    assert report.passed is False
    assert [d.passed for d in report.datasets] == [True, False, True]


# DEFECT-4: admission decided by omission
def test_policy_can_choose_per_dataset_admission():
    """Under per-dataset admission the two passing datasets can be deposited
    while the failing one is held."""
    report = _report_with_one_failure()
    publishable = report.publishable_datasets(admission="per-dataset")
    assert [d.dataset_title for d in publishable] == ["First", "Third"]


# DEFECT-4: admission decided by omission
def test_report_states_which_admission_mode_produced_it():
    """A consumer of the report should not have to read the source to learn that
    a passing dataset was withheld because of a sibling."""
    report = _report_with_one_failure()
    assert report.admission in {"atomic", "per-dataset"}
