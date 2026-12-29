"""
A rule that reads a document other than the plan.

It shows the mechanism and its limit: the rule can check that every variable
declares its units, but neither Zenodo nor Dataverse has a field for
per-variable units, so nothing carries that fact into a record. A rule can be
reachable and still not delivered.
"""

from __future__ import annotations
from typing import Any

from fair_publish.rules import RuleResult, result


class VariableUnitsDeclared:
    """Every variable in the declared data dictionary must state its units."""

    name = "Variable units declared"
    severity = "error"
    #: Units are attributes a reuser needs to read the data (R1-01M).
    indicators = ("R1-01M",)
    level = "plan"          # the dictionary describes the study, not one dataset
    #: What this rule reads besides the plan. The policy must declare it under
    #: `inputs:` by this name, or loading fails.
    reads = ("dictionary",)

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        doc = (self.inputs or {}).get("dictionary") or {}
        variables = doc.get("variables") or []
        if not variables:
            return result(self, "inputs.dictionary", False,
                          "The declared data dictionary lists no variables.")
        missing = [v.get("name", "?") for v in variables if not v.get("units")]
        return result(
            self, "inputs.dictionary", not missing,
            f"Variables with no units declared: {', '.join(missing)}." if missing else "",
        )
