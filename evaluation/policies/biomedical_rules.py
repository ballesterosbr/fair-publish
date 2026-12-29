"""
Biomedical domain policy extensions for the fair-publish pipeline.

Implements the IRyCIS-specific requirements:
SNOMED CT / MeSH terminology enforcement and patient-data sensitivity annotation.

Usage in .github/policies/fair-policy.yml:

    extra_rules:
      - module: biomedical_rules.py     # path relative to the repository root
        class: SnomedCtKeyword
        severity: error
      - module: biomedical_rules.py
        class: PatientDataStatement
        severity: error
"""

from __future__ import annotations
import re
from typing import Any

from fair_publish import terms
from fair_publish.rules import RuleResult, result


class SnomedCtKeyword:
    """At least one dataset keyword must be a SNOMED CT or MeSH term.

    A term is recognized by ``fair_publish.terms``, the module the deposit
    adapters use to decide what to send as a controlled term, so the rule
    accepts exactly what will reach the record as one:
      - a concept URI (e.g. 'http://snomed.info/id/73211009',
        'http://id.nlm.nih.gov/mesh/D008659');
      - a code with the vocabulary's prefix (e.g. 'SNOMED:73211009',
        'SCTID:73211009', 'MESH:D008659').
    A bare number is not accepted: it cannot be told apart from a year or a
    grant number, and no repository would receive it as a term.
    """
    name = "SNOMED CT or MeSH keyword required"
    severity = "error"
    #: A term from a controlled vocabulary is evidence for I2-01M (FAIR-compliant
    #: vocabularies). R1.3 is not claimed: the plan can only name the community
    #: standard its metadata follow, which is intent, not evidence the record
    #: complies.
    indicators = ("I2-01M",)
    level = "dataset"

    _VOCABULARIES = (terms.SNOMED_CT, terms.MESH)

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        keywords = [str(k) for k in (getattr(dataset, "keyword", None) or [])]
        found = [t for t in map(terms.term, keywords)
                 if t is not None and t.vocabulary in self._VOCABULARIES]
        return result(
            self, "dataset.keyword", bool(found),
            "No keyword is a SNOMED CT or MeSH term (a concept URI, or a code "
            "such as SNOMED:73211009 or MESH:D008659). "
            f"Current keywords: {keywords or ['(none)']}",
        )


def _yes_no(value: Any) -> str:
    """'yes', 'no' or 'unknown', whether the value is a plain string or a madmpy enum.

    madmpy loads ``personal_data`` as ``YesNoUnknown.YES``, whose ``str()`` is
    ``"yesnounknown.yes"``, so comparing it with ``"yes"`` would never match.
    """
    raw = getattr(value, "value", value)
    return str(raw or "").strip().lower().split(".")[-1]


class PatientDataStatement:
    """Datasets from patient records must declare sensitivity and a governance framework.

    Checks that:
      1. personal_data and sensitive_data are both declared (not absent).
      2. If either is 'yes', the dataset description must reference a recognized
         data governance framework (GDPR, IRB, ethics approval, anonymization, etc.).
    """
    name = "Patient data sensitivity declared"
    severity = "error"
    #: No indicator of the FAIR Data Maturity Model asks whether a dataset holds
    #: personal data: this is the organization's own governance requirement.
    indicators = ()
    level = "dataset"

    _GOVERNANCE_TERMS = re.compile(
        r"(?i)"
        r"(gdpr|general\s+data\s+protection"
        r"|irb|institutional\s+review\s+board"
        r"|ethics\s+(committee|approval|review)"
        r"|data\s+governance"
        r"|informed\s+consent"
        r"|anonymi[sz]ed|de-identified"
        r"|pseudonymis[ez]d)"
    )

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        personal = _yes_no(getattr(dataset, "personal_data", ""))
        sensitive = _yes_no(getattr(dataset, "sensitive_data", ""))

        if not personal or not sensitive:
            missing = [f for f, v in [("personal_data", personal), ("sensitive_data", sensitive)] if not v]
            return result(
                self, "dataset.personal_data", False,
                f"Required field(s) not declared: {', '.join(missing)}.",
            )

        if personal == "yes" or sensitive == "yes":
            description = str(getattr(dataset, "description", "") or "")
            if not self._GOVERNANCE_TERMS.search(description):
                return result(
                    self, "dataset.description", False,
                    "Dataset is marked as personal/sensitive but the description does not "
                    "reference a data governance framework (GDPR, IRB, ethics approval, "
                    "anonymization, pseudonymization, etc.).",
                )

        return result(self, "dataset.personal_data", True)
