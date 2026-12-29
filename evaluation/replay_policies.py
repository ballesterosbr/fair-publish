"""
Run every reconstructed plan against every institutional policy. No network.

For each (dataset, policy) pair: the verdict the tool reaches and, when it
blocks, which rules blocked it. The deposit is a separate step
(record_deposits.py), so that a reader without a token can regenerate the
figures in the paper and create nothing.

The plans were reconstructed from funder records (build_plans.py), which say
nothing dataset by dataset, so the datasets of a project share their declared
access, license and description. The results therefore vary by policy far more
than by dataset.

Usage:  uv run --project .. python replay_policies.py
Output: results/policy_replay.json, and a summary on stdout
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
# Only the plans. The deposit state files the tool writes live beside the plan
# by design, in this same directory, and are not plans.
PLANS = sorted(p for p in (HERE / "plans").glob("*.json")
               if not p.name.endswith("_state.json"))
POLICIES = sorted((HERE / "policies").glob("I*.yml"))
OUT = HERE / "results" / "policy_replay.json"

#: Printed alongside each project so a reader knows which funder it belongs to
#: without opening the plan.
FUNDERS = {
    "101003688": "EC (Horizon 2020)",
    "5R01AI133749": "NIH (R01)",
    "320030_149586": "SNSF",
}


def load_policy_and_report(plan: Path, policy: Path):
    from fair_publish.policy import load as load_policy
    from fair_publish.validator import validate_file

    cfg = load_policy(policy)
    report = validate_file(plan, policy, skip_schema=False)
    return cfg, report


def unenforceable_rule_names() -> set[str]:
    """Rules no plan that keeps to the standard can satisfy.

    Observed, not declared: a rule is here if it passes on none of the tool's
    probe plans (fair_publish/probes.py). The set is 'Version string present',
    since the standard defines no dataset.version.
    """
    from fair_publish import probes
    from fair_publish.rules import ALL_RULES
    return {r.name for r in ALL_RULES if not probes.observe(r).passes_somewhere}


def summarise(report, cfg) -> dict:
    """Per-dataset verdicts plus the rules that blocked, for one pair.

    Each dataset gets two verdicts, the second ignoring rules that no plan in
    the standard's format can pass. Without it, one unreachable rule would hide
    every other requirement, and a policy that asks the impossible would look
    like a project that did not comply.
    """
    unreachable = unenforceable_rule_names()
    datasets = []
    for d in report.to_dict()["datasets"]:
        blocking = [r["rule"] for r in d["results"]
                    if not r["passed"] and r["severity"] == "error"]
        warning = [r["rule"] for r in d["results"]
                   if not r["passed"] and r["severity"] == "warning"]
        reachable_blocking = [r for r in blocking if r not in unreachable]
        datasets.append({
            "dataset_id": d["dataset_id"],
            "title": d.get("title", ""),
            "passed": not blocking,
            "blocked_by": blocking,
            "blocked_by_reachable": reachable_blocking,
            "passed_if_unreachable_dropped": not reachable_blocking,
            "warnings": warning,
        })
    admitted = [d for d in datasets if d["passed"]]
    # Under atomic admission one failure withholds the whole release, so the
    # number deposited is not the number that individually passed.
    deposited = (len(datasets) if cfg.admission == "atomic" and len(admitted) == len(datasets)
                 else (len(admitted) if cfg.admission == "per-dataset" else 0))
    return {
        "admission": cfg.admission,
        "n_rules": len(cfg.rules),
        "n_unreachable_rules": sum(1 for r in cfg.rules if r.name in unreachable),
        "n_datasets": len(datasets),
        "n_individually_passing": len(admitted),
        "n_passing_if_unreachable_dropped":
            sum(1 for d in datasets if d["passed_if_unreachable_dropped"]),
        "n_would_deposit": deposited,
        "release_passes": report.passed,
        "datasets": datasets,
    }


def main() -> int:
    if not PLANS:
        print("no plans found; run build_plans.py first", file=sys.stderr)
        return 1
    if not POLICIES:
        print("no policies found in policies/", file=sys.stderr)
        return 1

    results: dict = {}
    for plan in PLANS:
        code = plan.stem
        results[code] = {"funder": FUNDERS.get(code, "?"), "policies": {}}
        for policy in POLICIES:
            cfg, report = load_policy_and_report(plan, policy)
            results[code]["policies"][policy.stem] = summarise(report, cfg)

    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(results, indent=2) + "\n")

    # ---- stdout summary: the table the paper needs, in text form ----
    names = [p.stem for p in POLICIES]
    width = max(len(c) for c in results) + 2
    print()
    print(f"{'project':<{width}}" + "".join(f"{n.split('_')[0]:>22}" for n in names))
    for code, row in results.items():
        cells = []
        for n in names:
            r = row["policies"][n]
            mark = "deposit all" if r["release_passes"] else (
                f"{r['n_would_deposit']}/{r['n_datasets']} deposited"
                if r["admission"] == "per-dataset" else "release blocked")
            cells.append(f"{mark:>22}")
        print(f"{code:<{width}}" + "".join(cells))

    print("\nblocking rules, by policy:")
    unreachable = unenforceable_rule_names()
    for n in names:
        blockers: dict[str, int] = {}
        total = 0
        for row in results.values():
            for d in row["policies"][n]["datasets"]:
                total += 1
                for rule in d["blocked_by"]:
                    blockers[rule] = blockers.get(rule, 0) + 1
        detail = ", ".join(
            f"{k} ({v}/{total}){' [unreachable]' if k in unreachable else ''}"
            for k, v in sorted(blockers.items(), key=lambda kv: -kv[1]))
        print(f"  {n:<22} {detail or 'nothing blocks'}")

    print("\nwhat the composition costs each policy "
          "(datasets admitted, as written vs with unreachable rules dropped):")
    for n in names:
        as_written = sum(r["policies"][n]["n_individually_passing"] for r in results.values())
        counterfactual = sum(r["policies"][n]["n_passing_if_unreachable_dropped"]
                             for r in results.values())
        total = sum(r["policies"][n]["n_datasets"] for r in results.values())
        nrules = next(iter(results.values()))["policies"][n]["n_rules"]
        nunreach = next(iter(results.values()))["policies"][n]["n_unreachable_rules"]
        print(f"  {n:<22} {as_written:>3}/{total} → {counterfactual:>3}/{total}"
              f"   ({nunreach} of {nrules} rules unreachable)")

    print(f"\nwritten to {OUT.relative_to(HERE)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
