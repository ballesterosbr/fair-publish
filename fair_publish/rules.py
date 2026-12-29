"""The rule protocol and the built-in rules.

A rule is called with a plan and one of its datasets, as madmpy loads them, and
returns a RuleResult. Organizations add their own rules with ``extra_rules`` in
the policy file. Each rule declares its level and the indicators of the RDA FAIR
Data Maturity Model whose evidence it checks: a license is evidence for
R1.1-01M, an ORCID for I3-01M. An indicator of the data, such as I1-01D for a
file format, means the rule checks what the plan states about the data. A rule
with no indicator is a requirement of the organization's own.
"""

from __future__ import annotations
import re
from dataclasses import dataclass
from typing import Protocol, Any, runtime_checkable

from .grants import grants
from .people import FROM_DATASET, orcids, record_creators


# ---------------------------------------------------------------------------
# Core types
# ---------------------------------------------------------------------------

#: The 41 indicators of the RDA FAIR Data Maturity Model v1.00
#: (doi:10.15497/rda00050). The policy loader rejects any other value.
FDMM_INDICATORS = frozenset({
    "F1-01M", "F1-01D", "F1-02M", "F1-02D", "F2-01M", "F3-01M", "F4-01M",
    "A1-01M", "A1-02M", "A1-02D", "A1-03M", "A1-03D", "A1-04M", "A1-04D",
    "A1-05D", "A1.1-01M", "A1.1-01D", "A1.2-01D", "A2-01M",
    "I1-01M", "I1-01D", "I1-02M", "I1-02D", "I2-01M", "I2-01D",
    "I3-01M", "I3-01D", "I3-02M", "I3-02D", "I3-03M", "I3-04M",
    "R1-01M", "R1.1-01M", "R1.1-02M", "R1.1-03M", "R1.2-01M", "R1.2-02M",
    "R1.3-01M", "R1.3-01D", "R1.3-02M", "R1.3-02D",
})

#: Which object a rule constrains. A plan-level rule reads only the plan, so it
#: gives every dataset in the plan the same verdict.
LEVELS = ("plan", "dataset")

@dataclass(frozen=True)
class RuleResult:
    passed: bool
    rule: str
    severity: str       # "error" | "warning"
    field: str          # maDMP field path checked
    message: str        # explanation when failed
    #: Indicators of the RDA FAIR Data Maturity Model (doi:10.15497/rda00050)
    #: whose evidence the rule checks, e.g. ("F2-01M", "R1-01M"). Empty for a
    #: requirement of the organization's own that no indicator asks for.
    indicators: tuple[str, ...] = ()
    level: str = "dataset"  # "plan" | "dataset"


@runtime_checkable
class Rule(Protocol):
    name: str
    severity: str       # "error" blocks publish; "warning" only reports
    level: str          # "plan" | "dataset" — which object the rule constrains
    indicators: tuple[str, ...]  # FAIR Data Maturity Model indicators it supports

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult: ...


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def result(rule: Any, field: str, passed: bool, message: str = "") -> RuleResult:
    """A rule's verdict, with the rule's own name, severity, level and indicators."""
    return RuleResult(
        passed=passed, rule=rule.name, severity=rule.severity, field=field,
        message=message if not passed else "OK",
        indicators=tuple(getattr(rule, "indicators", ()) or ()),
        level=getattr(rule, "level", "dataset"),
    )


# ---------------------------------------------------------------------------
# Built-in FAIR rules
# ---------------------------------------------------------------------------

class OrcidPresent:
    """At least one of the dataset's creators must have an ORCID identifier.

    The plan's contact does not count: it identifies who answers for the plan,
    not who created the dataset.
    """
    name = "Creator ORCID present"
    severity = "warning"
    indicators = ("I3-01M", "I3-03M")
    level = "dataset"

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        creators = list(getattr(dataset, "creator", None) or [])
        has_orcid = any(orcids(person) for person in creators)
        message = ("The dataset names no creator (dataset.creator). The plan's "
                   "contact identifies who answers for the plan, not who created "
                   "this dataset."
                   if not creators else
                   "No creator of this dataset has an ORCID identifier.")
        return result(self, "dataset.creator[].creator_id", has_orcid, message)


class LicenseRecognized:
    """Each distribution should carry a license that SPDX recognizes.

    A warning: depositors use other licenses legitimately, and the blocking
    check is OpenAccessHasLicense.
    """
    name = "License recognized (SPDX)"
    severity = "warning"
    indicators = ("R1.1-02M",)
    level = "dataset"

    # SPDX identifiers (lowercase) accepted as recognized
    _SPDX = {
        "cc-by-4.0", "cc-by-3.0", "cc-by-2.5", "cc-by-2.0", "cc-by-1.0",
        "cc-by-sa-4.0", "cc-by-sa-3.0", "cc-by-sa-2.0",
        "cc-by-nc-4.0", "cc-by-nc-3.0",
        "cc-by-nc-sa-4.0", "cc-by-nc-sa-3.0",
        "cc-by-nd-4.0", "cc-by-nd-3.0",
        "cc-by-nc-nd-4.0", "cc-by-nc-nd-3.0",
        "cc0-1.0",
        "mit", "apache-2.0", "gpl-2.0", "gpl-3.0", "lgpl-2.1", "lgpl-3.0",
        "bsd-2-clause", "bsd-3-clause",
        "ogl-canada-2.0", "odc-by-1.0", "odc-odbl-1.0",
        "eupl-1.1", "eupl-1.2",
        "agpl-3.0",
    }
    # URL substrings that unambiguously identify an open license
    _URL_FRAGMENTS = {
        "creativecommons.org/licenses/",
        "creativecommons.org/publicdomain/",
        "opensource.org/licenses/",
        "spdx.org/licenses/",
    }

    def _recognized(self, ref: str) -> bool:
        # An exact SPDX identifier, or a license URL. No substring search on
        # identifiers, or "mit" would match "mit-license-text.org".
        return ref in self._SPDX or any(u in ref for u in self._URL_FRAGMENTS)

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        distributions = getattr(dataset, "distribution", None) or []
        refs = []
        for dist in distributions:
            for lic in getattr(dist, "license", None) or []:
                ref = str(getattr(lic, "license_ref", "") or "").lower()
                if ref:
                    refs.append(ref)
        recognized = any(self._recognized(ref) for ref in refs)
        passed = bool(refs) and recognized
        msg = ("No license_ref found in any distribution."
               if not refs else
               f"License '{refs[0]}' not in recognized SPDX list.")
        return result(self, "dataset.distribution[].license[].license_ref",
                      passed, msg if not passed else "")


class KeywordsPresent:
    """Dataset must carry at least one subject keyword."""
    name = "At least one subject keyword"
    severity = "warning"
    indicators = ("F2-01M",)
    level = "dataset"

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        keywords = getattr(dataset, "keyword", None) or []
        passed = len(keywords) >= 1
        return result(self, "dataset.keyword", passed,
                      "dataset.keyword is absent or empty.")


class DescriptionLength:
    """Dataset description must meet a minimum length."""
    name = "Description length"
    severity = "warning"
    indicators = ("F2-01M", "R1-01M")
    level = "dataset"
    min_chars: int = 100

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        desc = str(getattr(dataset, "description", "") or "").strip()
        passed = len(desc) >= self.min_chars
        return result(self, "dataset.description", passed,
                      f"Description is {len(desc)} chars; minimum is {self.min_chars}.")


class AccessRightsStated:
    """Each distribution must state data_access explicitly."""
    name = "Access rights stated"
    severity = "error"
    indicators = ("A1-01M",)
    level = "dataset"
    #: v1.3 added ``restricted`` to replace ``shared``, which it deprecates but
    #: still accepts, so both are valid declarations of restricted access.
    _VALID = {"open", "restricted", "shared", "closed"}

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        distributions = getattr(dataset, "distribution", None) or []
        if not distributions:
            return result(self, "dataset.distribution", False,
                          "No distribution found; cannot check access rights.")
        for dist in distributions:
            raw = str(getattr(dist, "data_access", "") or "").strip().lower()
            # madmpy may return enum format like "dataaccess.open"
            ar = raw.split(".")[-1] if "." in raw else raw
            if ar not in self._VALID:
                return result(self, "dataset.distribution[].data_access", False,
                              f"data_access '{raw}' (→'{ar}') must be one of "
                              f"{sorted(self._VALID)}.")
        return result(self, "dataset.distribution[].data_access", True)


class DatasetIdPresent:
    """Each dataset must have an identifier (DOI, URL, …).

    Not among the defaults: the standard requires ``dataset_id.identifier`` and
    madmpy refuses an empty one, so the rule cannot fail on a plan that loads.
    In a deposit, the identifier the record carries (F3-01M) is the one the
    repository mints.
    """
    name = "Dataset identifier present"
    severity = "error"
    indicators = ("F3-01M",)
    level = "dataset"

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        did = getattr(dataset, "dataset_id", None)
        identifier = str(getattr(did, "identifier", "") or "").strip()
        passed = bool(identifier)
        return result(self, "dataset.dataset_id.identifier", passed,
                      "dataset.dataset_id.identifier is absent or empty.")


class VersionStringPresent:
    """Each dataset should carry a version string such as '1.0.0'.

    The standard defines no ``dataset.version``, so a plan that keeps to it
    cannot pass, and the probes warn when a policy selects the rule. It is
    there for plans that extend the format. No indicator asks for a version.
    """
    name = "Version string present"
    severity = "warning"
    indicators = ()
    level = "dataset"
    _SEMVER = re.compile(r"^v?\d+\.\d+")

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        version = str(getattr(dataset, "version", "") or "").strip()
        passed = bool(version) and bool(self._SEMVER.match(version))
        msg = ("dataset.version is absent or empty."
               if not version else
               f"'{version}' is not a valid version string (expected e.g. '1.0.0').")
        return result(self, "dataset.version", passed, msg)


class OrcidFormatValid:
    """Every ORCID the record will carry must be well-formed (XXXX-XXXX-XXXX-XXXX).

    It reads the people the adapters credit (``people.record_creators``). A
    record that would carry no ORCID fails.
    """
    name = "ORCID format valid"
    severity = "error"
    indicators = ("I3-01M",)
    level = "dataset"
    _ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dXx]$")

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        people, source = record_creators(dmp, dataset)
        field = ("dataset.creator[].creator_id" if source == FROM_DATASET else
                 "dmp.contact.contact_id, dmp.contributor[].contributor_id")
        found = [value for person in people for value in orcids(person)]
        if not found:
            return result(self, field, False,
                          "No ORCID identifier found to validate.")
        bad = [value for value in found if not self._ORCID_RE.match(value)]
        return result(self, field, not bad,
                      f"Malformed ORCID: '{bad[0]}'" if bad else "")


class TitleLength:
    """Dataset title must be at least min_chars characters to be informative."""
    name = "Title length"
    severity = "warning"
    indicators = ("F2-01M",)
    level = "dataset"
    min_chars: int = 20

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        title = str(getattr(dataset, "title", "") or "").strip()
        passed = len(title) >= self.min_chars
        return result(self, "dataset.title", passed,
                      f"Title is {len(title)} chars; minimum is {self.min_chars}.")


class DistributionPresent:
    """Each dataset must declare at least one distribution.

    The entry is enough: before it is deposited, a dataset often has no access
    URL yet.
    """
    name = "Distribution present"
    severity = "error"
    indicators = ("A1-01M",)
    level = "dataset"

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        distributions = getattr(dataset, "distribution", None) or []
        passed = bool(distributions)
        return result(self, "dataset.distribution", passed,
                      "No distribution declared for the dataset.")


class LicensePresent:
    """Each distribution should declare a license.

    A warning: a restricted distribution may carry none, and the blocking check
    is OpenAccessHasLicense.
    """
    name = "License present"
    severity = "warning"
    indicators = ("R1.1-01M",)
    level = "dataset"

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        distributions = getattr(dataset, "distribution", None) or []
        refs = [
            str(getattr(lic, "license_ref", "") or "").strip()
            for dist in distributions
            for lic in (getattr(dist, "license", None) or [])
        ]
        passed = any(refs)
        return result(self, "dataset.distribution[].license[].license_ref", passed,
                      "No licence declared in any distribution.")


class FundingPresent:
    """The plan must declare at least one awarded grant.

    A plan-level rule, because the standard defines funding only on the plan's
    projects: one grant satisfies it for every dataset. It reads grants.py, as
    the adapters do, so funding only planned, applied for or rejected does not
    count.
    """
    name = "Funding/grant present"
    severity = "warning"
    indicators = ("I3-01M",)
    level = "plan"

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        return result(self, "dmp.project[].funding", bool(grants(dmp)),
                      "No awarded funding declared in dmp.project[].funding (one "
                      "marked planned, applied or rejected does not count).")


class NonProprietaryFormats:
    """Distribution formats must not all be proprietary.

    Unknown or absent formats pass. The format is a property of the files
    (I1-01D), so the rule checks what the plan says it will be.
    """
    name = "Non-proprietary file formats"
    severity = "warning"
    indicators = ("I1-01D",)
    level = "dataset"
    _PROPRIETARY = {"xls", "doc", "ppt", "sav", "dta", "sas7bdat",
                    "mat", "mdb", "accdb", "nb"}

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        fmts: list[str] = []
        for dist in getattr(dataset, "distribution", None) or []:
            f = getattr(dist, "format", None)
            if isinstance(f, (list, tuple)):
                fmts += [str(x) for x in f]
            elif f:
                fmts.append(str(f))
        norm = [t.lower().strip().split("/")[-1].split(".")[-1]
                for t in fmts if t]
        passed = (not norm) or (not all(t in self._PROPRIETARY for t in norm))
        return result(self, "dataset.distribution[].format", passed,
                      f"All declared formats are proprietary: {norm}.")


class OpenAccessHasLicense:
    """Cross-field consistency: an open distribution must declare a license.

    An error check (not completeness): open access without a license is
    internally inconsistent. Non-open distributions pass vacuously.
    """
    name = "Open access has license"
    severity = "error"
    indicators = ("R1.1-01M",)
    level = "dataset"

    def __call__(self, dmp: Any, dataset: Any) -> RuleResult:
        for dist in getattr(dataset, "distribution", None) or []:
            raw = str(getattr(dist, "data_access", "") or "").strip().lower()
            access = raw.split(".")[-1] if "." in raw else raw
            if access == "open":
                refs = [
                    str(getattr(lic, "license_ref", "") or "").strip()
                    for lic in (getattr(dist, "license", None) or [])
                ]
                if not any(refs):
                    return result(self, "dataset.distribution[].license", False,
                                  "Distribution is open-access but declares no licence.")
        return result(self, "dataset.distribution[].license", True)


# ---------------------------------------------------------------------------
# Default rule set
# ---------------------------------------------------------------------------

DEFAULT_RULES: list[Rule] = [
    # identity
    OrcidPresent(),
    OrcidFormatValid(),
    # descriptive richness
    TitleLength(),
    DescriptionLength(),
    KeywordsPresent(),
    # licensing (presence & SPDX recognition advise; open-has-license blocks)
    LicensePresent(),
    LicenseRecognized(),
    # VersionStringPresent and DatasetIdPresent are left out: the first cannot
    # pass on a plan that keeps to the standard, and the second cannot fail on
    # one that loads.
    # access, files, formats
    AccessRightsStated(),
    DistributionPresent(),
    NonProprietaryFormats(),
    # provenance & consistency
    FundingPresent(),
    OpenAccessHasLicense(),
]

#: Every rule a policy file can select by name. DEFAULT_RULES are the rules used
#: when there is no policy file.
ALL_RULES: list[Rule] = DEFAULT_RULES + [
    VersionStringPresent(),
    DatasetIdPresent(),
]
