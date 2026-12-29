"""Load a policy file: the rules that apply, their severity, and how datasets are admitted.

The file is YAML, checked against schemas/fair-policy-schema-1.json. Rules are
named after the built-in rules in rules.py, and ``extra_rules`` loads rule
classes from the organization's own modules. example/policy.yml is a complete
example.
"""

from __future__ import annotations
import importlib
import json
import sys
import importlib.util
from pathlib import Path
from dataclasses import dataclass, field

import jsonschema
import yaml

from . import delivery, probes
from .rules import Rule, DEFAULT_RULES, ALL_RULES, FDMM_INDICATORS, LEVELS

_VALID_SEVERITIES = {"error", "warning"}


@dataclass
class PolicyConfig:
    rules: list[Rule]
    targets: list[str] = field(default_factory=lambda: ["zenodo"])
    version: str = "unversioned"
    #: "atomic" (default) or "per-dataset"; see validator.ADMISSION_MODES.
    admission: str = "atomic"
    #: Values used where the plan gives none. Only ``affiliation`` at present.
    organization: dict = field(default_factory=dict)
    #: Link each record to the plan as a related identifier. Off by default,
    #: because the field would be filled with no resource behind it.
    link_to_plan: bool = False
    #: Documents other than the plan that rules may read, keyed by the name
    #: given in the policy. A rule reads only what its policy declares.
    inputs: dict = field(default_factory=dict)


def _check_severity(severity: str, rule_name: str) -> str:
    if severity not in _VALID_SEVERITIES:
        raise ValueError(
            f"Rule '{rule_name}' has invalid severity '{severity}'; "
            f"must be one of {sorted(_VALID_SEVERITIES)}."
        )
    return severity


#: Probe findings already printed, so that a run over several plans warns once.
_WARNED_BY_PROBES: set[str] = set()


def _load_builtin(name: str, severity: str, config: dict) -> Rule | None:
    for rule in ALL_RULES:
        if rule.name == name:
            instance = rule.__class__()
            instance.severity = severity
            _configure(instance, config)
            return instance
    return None


def _report_probe_findings(rules: list[Rule]) -> None:
    """Warn about rules the probe plans (probes.py) show cannot pass or fail.

    A warning, not an error: an organization may choose such a rule on purpose,
    for a plan format it has extended.
    """
    for rule in rules:
        for message in probes.findings(rule):
            if message not in _WARNED_BY_PROBES:
                _WARNED_BY_PROBES.add(message)
                print(f"  [policy] {message}", file=sys.stderr)


#: Attributes a rule declares about itself, which ``config`` may not change.
_DECLARATIONS = frozenset({"name", "severity", "level", "indicators", "reads",
                           "inputs"})


def _configure(rule: Rule, config: dict | None) -> None:
    """Apply a policy's ``config`` to a rule: thresholds the rule has, nothing else.

    A key the rule does not have is refused rather than set, so that
    ``min_char: 150`` is reported instead of leaving the default of 100 in force.
    """
    settings = sorted(k for k, v in vars(type(rule)).items()
                      if not k.startswith("_") and k not in _DECLARATIONS
                      and not callable(v))
    for key, value in (config or {}).items():
        if key not in settings:
            raise ValueError(
                f"Rule {getattr(rule, 'name', type(rule).__name__)!r} has no "
                f"setting {key!r}. Settings it accepts: "
                f"{', '.join(settings) or 'none'}."
                + (" Its level and indicators are the rule's own declaration, "
                   "which a policy cannot change." if key in _DECLARATIONS else ""))
        setattr(rule, key, value)


def _load_external(module_path: str, class_name: str, severity: str, config: dict,
                   base_dir: Path | None = None) -> Rule:
    # Support both dotted module names and file paths. A file path is looked for
    # beside the policy file first, then relative to the current folder, so a
    # project cannot replace a rule module its organization keeps with the
    # policy by adding a file of the same name.
    candidates = [base_dir / module_path] if base_dir is not None else []
    candidates.append(Path(module_path))
    file_path = next((p for p in candidates if p.exists()), None)
    try:
        if file_path is not None:
            spec = importlib.util.spec_from_file_location("_ext_rule", file_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        else:
            mod = importlib.import_module(module_path)
    except ModuleNotFoundError as exc:
        raise ValueError(f"Cannot import extra rule module '{module_path}': {exc}") from exc
    try:
        cls = getattr(mod, class_name)
    except AttributeError:
        raise ValueError(
            f"Module '{module_path}' has no class '{class_name}'."
        )
    instance = cls()
    instance.severity = severity
    check_declaration(instance, f"{module_path}:{class_name}")
    _configure(instance, config)
    return instance


def check_declaration(rule: Rule, label: str) -> None:
    """Require a rule to declare its level and the indicators it checks.

    The report prints both beside each verdict. An empty tuple of indicators
    declares a requirement of the organization's own.
    """
    level = getattr(rule, "level", None)
    if level not in LEVELS:
        raise ValueError(
            f"Rule {label} declares level {level!r}. A rule must declare "
            f"level = 'dataset' if its verdict can differ between the datasets "
            f"of a plan, or level = 'plan' if it reads only the plan.")
    if not hasattr(rule, "indicators"):
        raise ValueError(
            f"Rule {label} declares no indicators. Declare the indicators of the "
            f"RDA FAIR Data Maturity Model whose evidence it checks, e.g. "
            f"indicators = ('I2-01M',), or indicators = () for a requirement of "
            f"the organisation's own.")
    indicators = rule.indicators
    if isinstance(indicators, str) or not isinstance(indicators, (tuple, list)):
        raise ValueError(
            f"Rule {label} declares indicators {indicators!r}; expected a tuple "
            f"of indicator identifiers, e.g. ('I2-01M',).")
    unknown = [i for i in indicators if i not in FDMM_INDICATORS]
    if unknown:
        raise ValueError(
            f"Rule {label} names {unknown}, which are not indicators of the RDA "
            f"FAIR Data Maturity Model v1.00 (e.g. 'F2-01M', 'R1.1-01M').")


POLICY_SCHEMA_PATH = (Path(__file__).parent / "schemas"
                      / "fair-policy-schema-1.json")


def policy_schema() -> dict:
    """The JSON Schema of the policy file."""
    with POLICY_SCHEMA_PATH.open() as f:
        return json.load(f)


def check_policy_document(data: dict, source: str = "<policy>") -> None:
    """Validate a parsed policy against the schema, reporting every problem."""
    validator = jsonschema.Draft7Validator(policy_schema())
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    if not errors:
        return
    lines = []
    for err in errors:
        where = ".".join(str(p) for p in err.absolute_path) or "(top level)"
        lines.append(f"  {where}: {err.message}")
    raise ValueError(
        f"Policy file does not conform to the fair-publish policy schema "
        f"({source}):\n" + "\n".join(lines))


def _load_inputs(declarations: list[dict], base_dir: Path) -> dict:
    """Read the documents the policy declares, from the plan's directory.

    The policy belongs to the organization, while these documents belong to the
    project, so their paths are relative to the plan.
    """
    loaded: dict = {}
    for entry in declarations:
        name, rel = entry["name"], entry["path"]
        path = (base_dir / rel).resolve()
        if not path.exists():
            if entry.get("required", True):
                raise ValueError(
                    f"Policy declares input {name!r} at {rel!r}, and no such file "
                    f"exists beside the plan (looked in {base_dir}). Declare it "
                    f"'required: false' if a project may legitimately not have one.")
            loaded[name] = None
            continue
        try:
            with path.open() as f:
                loaded[name] = yaml.safe_load(f)
        except yaml.YAMLError as exc:
            raise ValueError(
                f"Policy input {name!r} ({path}) is not valid YAML or JSON: {exc}"
            ) from exc
    return loaded


def _attach_inputs(rule: Rule, available: dict) -> None:
    """Give a rule the documents named in its ``reads`` attribute, and no others."""
    wanted = tuple(getattr(rule, "reads", ()) or ())
    missing = [n for n in wanted if n not in available]
    if missing:
        raise ValueError(
            f"Rule {rule.name!r} reads {missing}, which the policy does not "
            f"declare under 'inputs'. Declared: {sorted(available) or 'none'}.")
    rule.inputs = {n: available[n] for n in wanted}


#: Delivery findings already reported in this process; see _WARNED_BY_PROBES.
_WARNED_UNDELIVERED: set[str] = set()


def _report_undelivered(rules: list[Rule], targets: list[str]) -> None:
    """Warn about rules whose evidence an adapter of the policy does not write.

    Such a rule passes on the plan and enforces nothing on the record. The
    check compares what the rule reads with what each target's adapter maps
    (delivery.py), so it depends on the targets.
    """
    for rule in rules:
        for message in delivery.findings(rule, targets):
            if message not in _WARNED_UNDELIVERED:
                _WARNED_UNDELIVERED.add(message)
                print(f"  [policy] {message}", file=sys.stderr)


def load(policy_path: Path, inputs_root: Path | None = None) -> PolicyConfig:
    """Read and check a policy file. Without one, the default rules apply."""
    if not policy_path.exists():
        return PolicyConfig(rules=list(DEFAULT_RULES))

    try:
        with policy_path.open() as f:
            data = yaml.safe_load(f) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"Policy file is not valid YAML ({policy_path}): {exc}") from exc

    if data:
        check_policy_document(data, str(policy_path))

    rules: list[Rule] = []
    for i, entry in enumerate(data.get("rules", [])):
        if "name" not in entry:
            raise ValueError(f"Policy rule at index {i} is missing the required 'name' field.")
        name = entry["name"]
        severity = _check_severity(entry.get("severity", "error"), name)
        config = entry.get("config", {})
        rule = _load_builtin(name, severity, config)
        if rule is None:
            raise ValueError(f"Unknown built-in rule: '{name}'. "
                             "Use extra_rules for custom modules.")
        rules.append(rule)

    for entry in data.get("extra_rules", []):
        rule = _load_external(
            entry["module"], entry["class"],
            _check_severity(entry.get("severity", "error"), entry.get("class", "?")),
            entry.get("config", {}),
            base_dir=policy_path.parent,
        )
        rules.append(rule)

    if not rules:
        rules = list(DEFAULT_RULES)

    # Read declared documents now, so that a missing one fails here and not
    # inside a rule during a release.
    declared = _load_inputs(data.get("inputs", []) or [],
                            Path(inputs_root) if inputs_root else Path.cwd())
    for rule in rules:
        _attach_inputs(rule, declared)
    _report_probe_findings(rules)

    admission = str(data.get("admission", "atomic"))
    if admission not in ("atomic", "per-dataset"):
        raise ValueError(f"Policy has invalid admission {admission!r}; "
                         "must be 'atomic' or 'per-dataset'.")

    targets = data.get("targets", ["zenodo"])
    _report_undelivered(rules, targets)

    return PolicyConfig(
        rules=rules,
        targets=targets,
        version=str(data.get("version", "unversioned")),
        admission=admission,
        organization=data.get("organization", {}) or {},
        link_to_plan=bool(data.get("link_to_plan", False)),
        inputs=declared,
    )
