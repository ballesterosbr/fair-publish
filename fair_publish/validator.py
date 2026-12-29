"""Validation: check a plan against the standard, then run the policy's rules on each dataset.

The report groups the verdicts by dataset.
"""

from __future__ import annotations
import contextlib
import io
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import madmpy

from .rules import RuleResult
from .policy import PolicyConfig, load as load_policy
from .rda_standard import SPEC_VERSION, SchemaError, normalise_for_madmpy, validate_document


# ---------------------------------------------------------------------------
# Report types
# ---------------------------------------------------------------------------

@dataclass
class DatasetReport:
    dataset_title: str
    dataset_id: str
    results: list[RuleResult] = field(default_factory=list)

    @property
    def errors(self) -> list[RuleResult]:
        return [r for r in self.results if not r.passed and r.severity == "error"]

    @property
    def warnings(self) -> list[RuleResult]:
        return [r for r in self.results if not r.passed and r.severity == "warning"]

    @property
    def passed(self) -> bool:
        return len(self.errors) == 0


def _label(r: RuleResult) -> str:
    """How a verdict is named in the report, e.g. ``[I3-01M] Funding/grant present (plan)``.

    The indicators the rule checks (a dash if none), the rule, and "(plan)" for
    a rule whose one verdict covers every dataset of the plan.
    """
    tags = ", ".join(r.indicators) or "—"
    return f"[{tags}] {r.rule}" + (" (plan)" if r.level == "plan" else "")


#: How a plan's datasets are admitted when some of them fail. "atomic" deposits
#: nothing unless every dataset passes, and "per-dataset" deposits those that pass.
ADMISSION_MODES = ("atomic", "per-dataset")


@dataclass
class ValidationReport:
    dmp_title: str
    datasets: list[DatasetReport] = field(default_factory=list)
    admission: str = "atomic"

    @property
    def passed(self) -> bool:
        """Whether the release may proceed: one dataset failing stops it only when atomic."""
        if self.admission == "per-dataset":
            return any(d.passed for d in self.datasets) if self.datasets else True
        return all(d.passed for d in self.datasets)

    def publishable_datasets(self, admission: str | None = None) -> list[DatasetReport]:
        """The datasets a deposit step should act on under the given mode."""
        mode = admission or self.admission
        if mode not in ADMISSION_MODES:
            raise ValueError(f"Unknown admission mode {mode!r}; "
                             f"expected one of {list(ADMISSION_MODES)}.")
        if mode == "per-dataset":
            return [d for d in self.datasets if d.passed]
        return list(self.datasets) if all(d.passed for d in self.datasets) else []

    @property
    def total_errors(self) -> int:
        return sum(len(d.errors) for d in self.datasets)

    @property
    def total_warnings(self) -> int:
        return sum(len(d.warnings) for d in self.datasets)

    def summary(self) -> str:
        lines = [
            f"DMP: {self.dmp_title}",
            f"Datasets: {len(self.datasets)}  "
            f"Errors: {self.total_errors}  Warnings: {self.total_warnings}",
        ]
        for dr in self.datasets:
            lines.append(f"\n  Dataset: {dr.dataset_title} [{dr.dataset_id}]")
            for r in dr.results:
                icon = "✓" if r.passed else ("✗" if r.severity == "error" else "⚠")
                lines.append(f"    {icon} {_label(r)}")
                if not r.passed:
                    lines.append(f"        {r.message}")
        lines.append("")
        held = [d.dataset_title for d in self.datasets if not d.passed]
        if self.admission == "per-dataset" and held:
            lines.append(f"Admission: per-dataset. Holding back {len(held)}: "
                         f"{', '.join(held)}")
        elif self.admission == "atomic" and held:
            lines.append(f"Admission: atomic. {len(held)} failing dataset(s) "
                         f"withhold the whole release.")
        lines.append("PASSED" if self.passed else "FAILED — fix errors before depositing.")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "dmp_title": self.dmp_title,
            "admission": self.admission,
            "passed": self.passed,
            "total_errors": self.total_errors,
            "total_warnings": self.total_warnings,
            "datasets": [
                {
                    "title": dr.dataset_title,
                    "dataset_id": dr.dataset_id,
                    "passed": dr.passed,
                    "results": [
                        {
                            "rule": r.rule, "passed": r.passed,
                            "severity": r.severity, "field": r.field,
                            "message": r.message,
                            "indicators": list(r.indicators), "level": r.level,
                        }
                        for r in dr.results
                    ],
                }
                for dr in self.datasets
            ],
        }


# ---------------------------------------------------------------------------
# Validation functions
# ---------------------------------------------------------------------------

def check_schema(dmp_path: Path) -> None:
    """Validate a maDMP file against the standard's JSON Schema (SchemaError if not)."""
    with dmp_path.open() as f:
        doc = json.load(f)
    validate_document(doc, source=str(dmp_path))


def _report_dropped_keys(raw: dict, model) -> list[str]:
    """Report the keys the model does not define, such as ``dataset.version``.

    A rule that reads such a key depends on an extension of the standard, which
    no conforming consumer has to carry.
    """
    dropped: list[str] = []

    def check(obj, model_cls, path: str) -> None:
        if not isinstance(obj, dict) or model_cls is None:
            return
        known = set(getattr(model_cls, "model_fields", {}))
        for key, value in obj.items():
            if key not in known:
                dropped.append(f"{path}.{key}")
                continue
            child = {
                "dataset": getattr(model, "Dataset", None),
                "distribution": getattr(model, "Distribution", None),
                "contact": getattr(model, "Contact", None),
                "contributor": getattr(model, "Contributor", None),
                "project": getattr(model, "Project", None),
            }.get(key)
            if child is None:
                continue
            for i, item in enumerate(value if isinstance(value, list) else [value]):
                check(item, child,
                      f"{path}.{key}[{i}]" if isinstance(value, list) else f"{path}.{key}")

    check(raw, getattr(model, "DMP", None), "dmp")
    if dropped:
        print("  [schema] the standard does not define these keys, so a rule "
              f"reading one depends on a non-standard extension: "
              f"{', '.join(sorted(dropped))}",
              file=sys.stderr)
    return dropped


def _load_dmp(dmp_path: Path, *, skip_schema: bool = False):
    """Parse a maDMP file into a madmpy DMP object (see ``load_document``)."""
    with dmp_path.open() as f:
        data = json.load(f)
    return load_document(data, source=str(dmp_path), skip_schema=skip_schema)


def load_document(data: dict, *, source: str = "<document>",
                  skip_schema: bool = False):
    """Load a parsed maDMP, ``{"dmp": {...}}``, into a madmpy DMP object.

    The document is validated against the standard first, unless skip_schema
    says a separate step has done it. The probe plans are loaded here too.
    """
    if not skip_schema:
        validate_document(data, source=source)
    with contextlib.redirect_stdout(sys.stderr):
        # The model of the version validated against, not madmpy's default.
        madmpy.set_version(SPEC_VERSION)
        dmp_module = madmpy.load()

    normalised, touched = normalise_for_madmpy(data["dmp"])
    if touched:
        print(f"  [compat] adjusted for madmpy, which deviates from the standard "
              f"here: {', '.join(touched)}", file=sys.stderr)
    _report_dropped_keys(normalised, dmp_module)
    return dmp_module.DMP(**normalised)


def validate(dmp_path: Path, policy: PolicyConfig,
             *, skip_schema: bool = False) -> ValidationReport:
    """Run the policy's rules on every dataset of a plan."""
    dmp = _load_dmp(dmp_path, skip_schema=skip_schema)
    report = ValidationReport(
        dmp_title=getattr(dmp, "title", str(dmp_path)),
        admission=getattr(policy, "admission", "atomic"),
    )

    datasets = getattr(dmp, "dataset", None) or []
    for dataset in datasets:
        did = getattr(getattr(dataset, "dataset_id", None), "identifier", "") or ""
        dr = DatasetReport(
            dataset_title=getattr(dataset, "title", str(did)),
            dataset_id=str(did),
        )
        for rule in policy.rules:
            dr.results.append(rule(dmp, dataset))
        report.datasets.append(dr)

    return report


def validate_file(dmp_path: Path, policy_path: Path,
                  *, skip_schema: bool = False) -> ValidationReport:
    # Documents a policy declares belong to the project, so they sit beside the plan.
    policy = load_policy(policy_path, inputs_root=Path(dmp_path).parent)
    return validate(dmp_path, policy, skip_schema=skip_schema)
