"""Probe plans: what a rule can do, found by running it.

The policy loader runs each rule on six probe datasets and reports two kinds of
finding:

* reachability: a rule that passes on no probe, or fails on none, gives the
  same verdict whatever the plan says;
* level: a rule declared ``dataset`` whose verdict follows the plan, or a rule
  declared ``plan`` whose verdict differs between the datasets of one plan.

There are two plans of three datasets each. The bare plan has only the elements
the standard requires, and the full plan adds an identified contact and
contributor and a funded project. In each, the empty dataset has only its
required elements, the good one has the elements the rules read with values a
careful author would write, and the bad one has the same elements with values a
rule should reject. All six conform to the standard and are loaded as a real
plan is.

This is evidence, not proof: a rule that needs a value no probe uses is
reported as unable to pass. Rules that read a document besides the plan
(``reads``) are not probed.
"""

from __future__ import annotations

import contextlib
import io
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from .rda_standard import SPEC_VERSION, schema
from .rules import RuleResult

# ---------------------------------------------------------------------------
# The probe plans
# ---------------------------------------------------------------------------

_DAY = "2026-01-01"
_STAMP = "2026-01-01T00:00:00Z"
#: The ORCID record that ORCID keeps for testing (Josiah Carberry).
_ORCID = "https://orcid.org/0000-0002-1825-0097"

#: About 500 characters, so that a raised minimum length still has a probe that
#: passes. It names no governance framework, so that a rule asking for one when
#: a dataset holds personal data can fail.
GOOD_DESCRIPTION = (
    "Concentrations of 212 plasma metabolites measured by liquid chromatography "
    "and mass spectrometry in fasting samples from 1,480 adults, taken at five "
    "yearly visits between 2019 and 2023. Each row is one sample. The columns "
    "give the participant code, the visit, the assay batch and the "
    "concentration of each metabolite in micromoles per litre, followed by the "
    "limit of detection of each assay. Values below the limit are recorded as "
    "missing and flagged in a separate column, and the calibration standards "
    "used in each batch are listed in the accompanying file."
)


def _empty_dataset() -> dict:
    """Only what the standard requires of a dataset, as empty as the model admits.

    The schema admits an empty identifier but madmpy does not, so the identifier
    is the shortest one.
    """
    return {
        "title": "",
        "dataset_id": {"identifier": "1", "type": "other"},
        "personal_data": "unknown",
        "sensitive_data": "unknown",
    }


def _good_dataset() -> dict:
    return {
        "title": ("Plasma metabolite concentrations in a longitudinal adult "
                  "cohort, visits 1 to 5"),
        "description": GOOD_DESCRIPTION,
        "dataset_id": {"identifier": "https://doi.org/10.1234/probe-dataset",
                       "type": "doi"},
        "personal_data": "no",
        "sensitive_data": "no",
        "type": "dataset",
        "language": "eng",
        "issued": _DAY,
        "keyword": ["metabolomics", "http://snomed.info/id/73211009"],
        "creator": [{
            "name": "Carberry, Josiah",
            "creator_id": {"identifier": _ORCID, "type": "orcid"},
        }],
        "metadata": [{
            "language": "eng",
            "metadata_standard_id": {
                "identifier": "https://www.dublincore.org/specifications/dublin-core/dcmi-terms/",
                "type": "url"},
        }],
        "related_identifier": [{
            "identifier": "https://doi.org/10.1234/probe-article",
            "relation_type": "IsSupplementTo",
            "type": "doi",
        }],
        "distribution": [{
            "title": "Metabolite concentrations (CSV)",
            "data_access": "open",
            "format": ["text/csv"],
            "byte_size": 1048576,
            "access_url": "https://doi.org/10.1234/probe-dataset",
            "license": [{
                "license_ref": "https://creativecommons.org/licenses/by/4.0/",
                "start_date": _DAY,
            }],
        }],
    }


def _bad_dataset() -> dict:
    """The elements of the good dataset, with values a rule should reject."""
    return {
        "title": "Data",
        "description": "Data.",
        "dataset_id": {"identifier": "data", "type": "other"},
        "personal_data": "yes",
        "sensitive_data": "no",
        "keyword": ["data"],
        "creator": [{
            "name": "Carberry, Josiah",
            "creator_id": {"identifier": "staff-0042", "type": "other"},
        }],
        "distribution": [{
            "title": "Data",
            "data_access": "open",
            "format": ["xls"],
            "license": [],
        }],
    }


def _datasets() -> list[dict]:
    return [_empty_dataset(), _good_dataset(), _bad_dataset()]


#: The names the datasets go by in a finding, in the order _datasets() gives them.
DATASETS = ("empty", "good", "bad")


def _bare_plan() -> dict:
    """Only what the standard requires of a plan; a contact with no ORCID."""
    return {"dmp": {
        "title": "",
        "created": _STAMP,
        "modified": _STAMP,
        "language": "eng",
        "ethical_issues_exist": "unknown",
        "dmp_id": {"identifier": "1", "type": "other"},
        "contact": {"name": "", "mbox": "nobody@example.org",
                    "contact_id": {"identifier": "1", "type": "other"}},
        "dataset": _datasets(),
    }}


def _full_plan() -> dict:
    """An identified contact and contributor, and a funded project."""
    plan = _bare_plan()
    plan["dmp"].update({
        "title": "Metabolic biomarkers in a longitudinal adult cohort",
        "description": "Data management plan for the cohort's metabolomics.",
        "dmp_id": {"identifier": "https://doi.org/10.1234/probe-plan", "type": "doi"},
        "contact": {"name": "Carberry, Josiah", "mbox": "probe@example.org",
                    "contact_id": {"identifier": _ORCID, "type": "orcid"}},
        "contributor": [{
            "name": "Carberry, Josiah",
            "contributor_id": {"identifier": _ORCID, "type": "orcid"},
            "role": ["DataManager"],
        }],
        "project": [{
            "title": "Metabolic biomarkers in a longitudinal adult cohort",
            "funding": [{
                # A Crossref Funder ID (the European Commission's), the form both
                # adapters can send; the grant number is a placeholder.
                "funder_id": {"identifier": "https://doi.org/10.13039/501100000780",
                              "type": "fundref"},
                "grant_id": {"identifier": "GA-0001", "type": "other"},
                "funding_status": "granted",
            }],
        }],
    })
    return plan


def documents() -> dict[str, dict]:
    """The probe plans as JSON documents, by name. Fresh copies on each call."""
    return {"bare": _bare_plan(), "full": _full_plan()}


@lru_cache(maxsize=1)
def _loaded() -> tuple[tuple[str, Any], ...]:
    """The probe plans loaded into the model, once per process."""
    # Imported here: the validator imports the policy loader, which imports this.
    from .validator import load_document
    quiet = io.StringIO()
    with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
        return tuple((name, load_document(doc, source=f"probe plan '{name}'"))
                     for name, doc in documents().items())


# ---------------------------------------------------------------------------
# Observing a rule
# ---------------------------------------------------------------------------

@dataclass
class Observation:
    """A rule's verdicts on the six probes, keyed by (plan, dataset)."""
    rule: str
    level: str
    verdicts: dict[tuple[str, str], bool] = field(default_factory=dict)
    #: The elements the rule reported reading, from its results' ``field``.
    fields: list[str] = field(default_factory=list)
    #: What went wrong instead of a verdict, if anything did.
    error: str = ""

    @property
    def passes_somewhere(self) -> bool:
        return any(self.verdicts.values())

    @property
    def fails_somewhere(self) -> bool:
        return not all(self.verdicts.values())

    def _by_plan(self) -> dict[str, set[bool]]:
        by_plan: dict[str, set[bool]] = {}
        for (plan, _), passed in self.verdicts.items():
            by_plan.setdefault(plan, set()).add(passed)
        return by_plan

    @property
    def varies_within_a_plan(self) -> bool:
        return any(len(seen) > 1 for seen in self._by_plan().values())

    @property
    def follows_the_plan(self) -> bool:
        """The same verdict for every dataset of a plan, and not for every plan."""
        by_plan = self._by_plan()
        if self.varies_within_a_plan:
            return False
        return len({next(iter(seen)) for seen in by_plan.values()}) > 1


def observe(rule: Any) -> Observation:
    """Run a rule on every probe dataset and record what it does."""
    obs = Observation(rule=getattr(rule, "name", type(rule).__name__),
                      level=str(getattr(rule, "level", "")))
    for plan_name, dmp in _loaded():
        for ds_name, dataset in zip(DATASETS, getattr(dmp, "dataset", None) or []):
            where = f"probe plan '{plan_name}', dataset '{ds_name}'"
            try:
                verdict = rule(dmp, dataset)
            except Exception as exc:  # an organization's rule can raise anything
                obs.error = (f"raised {type(exc).__name__}: {exc} on {where}, which "
                             f"conforms to the standard")
                return obs
            if not isinstance(verdict, RuleResult):
                obs.error = (f"returned {type(verdict).__name__} instead of a "
                             f"RuleResult on {where}")
                return obs
            obs.verdicts[(plan_name, ds_name)] = verdict.passed
            if verdict.field and verdict.field not in obs.fields:
                obs.fields.append(verdict.field)
    return obs


# ---------------------------------------------------------------------------
# What the standard defines
# ---------------------------------------------------------------------------

def _resolve(node: dict) -> dict:
    """Follow references, array items and alternatives down to an object."""
    defs = schema().get("$defs", {})
    for _ in range(20):
        if "$ref" in node:
            node = defs[node["$ref"].split("/")[-1]]
        elif node.get("type") == "array" and isinstance(node.get("items"), dict):
            node = node["items"]
        elif "oneOf" in node:
            objects = [_resolve(alt) for alt in node["oneOf"]]
            node = next((o for o in objects if "properties" in o), objects[0])
        else:
            break
    return node


def _walk(path: str) -> list[tuple[str, dict]] | None:
    """The schema node of each step of a path into the plan, with its parent.

    ``path`` is a result's ``field``, such as ``dataset.version`` or
    ``dataset.distribution[].license[].license_ref``. None when it is not a path
    into the plan (a declared input, or free text); a shorter list than the path
    when a step is one the standard does not define.
    """
    parts = [p for p in path.strip().replace("[]", "").split(".") if p]
    if not parts or parts[0] not in ("dmp", "dataset"):
        return None
    if parts[0] == "dmp":
        parts = parts[1:]
    steps: list[tuple[str, dict]] = []
    node = schema()["$defs"]["DMPData"]
    for part in parts:
        parent = _resolve(node)
        if part not in parent.get("properties", {}):
            break
        steps.append((part, parent))
        node = parent["properties"][part]
    return steps if len(steps) == len(parts) else steps + [("", {})]


def defined_by_standard(path: str) -> bool | None:
    """Whether the standard defines an element a rule reports reading."""
    steps = _walk(path)
    if steps is None:
        return None
    return all(name for name, _ in steps)


def required_by_standard(path: str) -> bool | None:
    """Whether every plan the standard admits carries the element.

    True when each step of the path is required by its parent, as
    ``dataset.dataset_id.identifier`` is. A list counts as carried only if
    its elements are what the path names, so a path through an array is
    required only when the array is.
    """
    steps = _walk(path)
    if steps is None:
        return None
    return all(name and name in parent.get("required", []) for name, parent in steps)


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------

def findings(rule: Any) -> list[str]:
    """What the probes show is wrong with a rule, as sentences for the reader."""
    if getattr(rule, "reads", ()):
        return []
    obs = observe(rule)
    name = f"rule '{obs.rule}'"
    if obs.error:
        return [f"{name} {obs.error}. A plan of that shape would stop the validation."]

    out: list[str] = []
    read = ", ".join(obs.fields) or "no element it named"
    paths = [p.strip() for field_ in obs.fields for p in field_.split(",") if p.strip()]
    if not obs.passes_somewhere:
        undefined = [p for p in paths if defined_by_standard(p) is False]
        if undefined:
            out.append(
                f"{name} passed on none of the probe plans: it reads "
                f"{', '.join(undefined)}, which the RDA DMP Common Standard "
                f"v{SPEC_VERSION} does not define, so a plan can carry it only as an "
                f"extension no conforming consumer is required to read. Selected, "
                f"it fails every dataset of a plan that keeps to the standard.")
        else:
            out.append(
                f"{name} passed on none of the probe plans (it read {read}). "
                f"Either it needs a value no probe uses, which a plan of your own "
                f"can show, or no plan can satisfy it and it fails every dataset.")
    elif not obs.fails_somewhere:
        required = bool(paths) and all(required_by_standard(p) for p in paths)
        why = (f" It reads only {read}, which the standard requires of every plan, "
               f"so the check repeats what loading the plan already enforces."
               if required else f" (It read {read}.)")
        out.append(
            f"{name} failed on none of the probe plans, including datasets that "
            f"carry only the elements the standard requires.{why} A rule that "
            f"cannot fail reports a pass that carries no information.")
    elif obs.level == "dataset" and obs.follows_the_plan:
        out.append(
            f"{name} is declared level 'dataset', but on the probe plans its "
            f"verdict follows the plan: the same for every dataset of a plan, "
            f"different between plans (it read {read}). One plan's value then "
            f"passes or fails all of its datasets.")
    elif obs.level == "plan" and obs.varies_within_a_plan:
        out.append(
            f"{name} is declared level 'plan', but its verdict differs between "
            f"the datasets of one probe plan (it read {read}). The report marks "
            f"it '(plan)', which tells the reader one verdict covers every dataset.")
    return out
