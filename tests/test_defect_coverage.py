"""
Every defect found in the first version of the tool has a regression test.

The ten defects are listed below by the kind the paper puts them in. Each test
that covers one carries a ``# DEFECT-n`` tag on the line above it, and the tests
here check that every defect has a test and every tag a defect. Run
``grep -rn '^# DEFECT-' tests/`` to see the mapping.
"""

from __future__ import annotations

import pathlib
import re

TESTS = pathlib.Path(__file__).parent

#: The four kinds of defect, named as the paper names them.
UNREACHABLE = "An unreachable rule"
WRONG_LEVEL = "Rules at the wrong level"
VALIDATOR_ADAPTER = "Differences between validator and adapter"
TWO_MODELS = "Two metadata models in Zenodo"

#: The ten defects found in the first version, by kind.
DEFECTS = {
    1:  (UNREACHABLE,       "'Version string present' reads dataset.version, "
                            "which the standard does not define"),
    2:  (WRONG_LEVEL,       "OrcidPresent reads the plan while the quantity "
                            "it controls is per-dataset"),
    3:  (WRONG_LEVEL,       "FundingPresent reads the plan for the same reason"),
    4:  (WRONG_LEVEL,       "admission granularity was decided by omission, "
                            "not declared"),
    5:  (VALIDATOR_ADAPTER, "absent data_access yielded access_right='open'"),
    6:  (VALIDATOR_ADAPTER, "the adapter read person.affiliation, which the "
                            "model does not define"),
    7:  (VALIDATOR_ADAPTER, "the rule checks dataset.version, the adapter "
                            "writes the release tag"),
    8:  (VALIDATOR_ADAPTER, "related_identifiers was a single self-reference "
                            "to the plan"),
    9:  (VALIDATOR_ADAPTER, "only the first distribution of each dataset was "
                            "mapped"),
    10: (TWO_MODELS,        "Zenodo's legacy and InvenioRDM views name and "
                            "take evidence differently, so what a policy can "
                            "enforce depends on the view the adapter targets"),
}

TAG = re.compile(r"^# DEFECT-(\d+):", re.M)


def tagged_defects() -> dict[int, list[str]]:
    """Every DEFECT-n tag in the suite, mapped to the files carrying it."""
    found: dict[int, list[str]] = {}
    for path in sorted(TESTS.glob("test_*.py")):
        if path.name == pathlib.Path(__file__).name:
            continue
        for n in (int(m) for m in TAG.findall(path.read_text())):
            found.setdefault(n, []).append(path.name)
    return found


def test_every_defect_has_a_regression_test():
    """The paper's claim, as an assertion: no defect is left without a test."""
    missing = sorted(set(DEFECTS) - set(tagged_defects()))
    assert not missing, (
        "no regression test tagged for defect(s) "
        + ", ".join(f"{n} ({DEFECTS[n][1]})" for n in missing))


def test_no_tag_points_at_a_defect_that_does_not_exist():
    """The other direction: a renumbered list must not leave a tag behind."""
    unknown = sorted(set(tagged_defects()) - set(DEFECTS))
    assert not unknown, f"DEFECT tags for unknown defect(s): {unknown}"


def test_the_count_matches_what_the_paper_reports():
    """The paper reports ten defects of four kinds."""
    assert len(DEFECTS) == 10
    kinds = {kind for kind, _ in DEFECTS.values()}
    assert len(kinds) == 4, kinds
