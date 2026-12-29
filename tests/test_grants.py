"""
Grants, read once for 'Funding/grant present' and the adapters (grants.py).

A funding entry marked planned, applied or rejected is not a grant the data were
produced under, so neither the rule nor the adapters count it.
"""

from __future__ import annotations

import pytest

from fair_publish.adapters.dataverse import _dataset_to_dataverse_metadata
from fair_publish.grants import grants
from fair_publish.rules import FundingPresent

from conftest import Bag, dataset, dmp


def _plan(*fundings: Bag) -> Bag:
    plan = dmp()
    plan.project = [Bag(title="A project", funding=list(fundings))]
    return plan


def _funding(status: str | None = "granted", number: str = "5R01AI133749") -> Bag:
    kw = {"funder_id": Bag(identifier="https://doi.org/10.13039/100000002", type="fundref"),
          "grant_id": Bag(identifier=number, type="other")}
    if status is not None:
        kw["funding_status"] = status
    return Bag(**kw)


@pytest.mark.parametrize("status, counts", [
    ("granted", True), (None, True),
    ("planned", False), ("applied", False), ("rejected", False),
])
def test_only_a_funding_that_was_awarded_is_a_grant(status, counts):
    plan = _plan(_funding(status))
    assert bool(grants(plan)) is counts
    assert FundingPresent()(plan, plan.dataset[0]).passed is counts


def test_dataverse_receives_each_grant_the_rule_accepted():
    plan = _plan(_funding("granted"), _funding("rejected", number="R-0"))
    fields = _dataset_to_dataverse_metadata(plan, dataset(), "v1.0.0")[
        "datasetVersion"]["metadataBlocks"]["citation"]["fields"]
    entries = next(f for f in fields if f["typeName"] == "grantNumber")["value"]
    assert [(e["grantNumberAgency"]["value"], e["grantNumberValue"]["value"])
            for e in entries] == [("https://doi.org/10.13039/100000002", "5R01AI133749")]


def test_a_plan_without_grants_sends_no_grant_field():
    fields = _dataset_to_dataverse_metadata(dmp(funded=False), dataset(), "v1.0.0")[
        "datasetVersion"]["metadataBlocks"]["citation"]["fields"]
    assert "grantNumber" not in {f["typeName"] for f in fields}
