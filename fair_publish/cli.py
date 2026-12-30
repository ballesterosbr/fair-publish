"""The fair-publish command line: schema-check, validate, report, deposit and publish."""

from __future__ import annotations
import json
import sys
from pathlib import Path

import click

from .validator import validate_file, check_schema, _load_dmp
from .policy import load as load_policy


def _fail(message: str) -> None:
    """Print a configuration error and exit 2, without a traceback."""
    click.echo(str(message), err=True)
    sys.exit(2)


def _policy_option(command):
    """--policy, which must name a file that exists: click refuses one that does
    not, so a mistyped path cannot pass for the absence of a policy."""
    return click.option(
        "--policy", type=click.Path(exists=True, dir_okay=False, path_type=Path),
        help="Policy file. Left out, policy.yml in the current folder, or the "
             "default rules if there is none, which the command says.")(command)


def _policy(given: Path | None) -> Path:
    """The policy to apply: the file given, or else policy.yml here. Without
    either the default rules apply, and the command says so."""
    if given is not None:
        return given
    default = Path("policy.yml")
    if not default.exists():
        click.echo("No --policy given and no policy.yml here: the default rules apply.",
                   err=True)
    return default


@click.group()
def cli():
    """Policy-enforced FAIR metadata validation and deposit to Zenodo and Dataverse."""


# ── schema-check ──────────────────────────────────────────────────────────

@cli.command("schema-check")
@click.argument("dmp", type=click.Path(exists=True, path_type=Path))
def schema_check(dmp: Path):
    """Check maDMP structural validity against the RDA maDMP Common Standard.

    Exits 0 if the document is schema-valid, 1 otherwise.
    Run this as a first CI step before policy checking.
    """
    try:
        check_schema(dmp)
        click.echo(f"Schema valid: {dmp}")
    except Exception as exc:
        click.echo(f"Schema error: {exc}", err=True)
        sys.exit(1)


# ── validate ──────────────────────────────────────────────────────────────

@cli.command()
@click.argument("dmp", type=click.Path(exists=True, path_type=Path))
@_policy_option
@click.option("--skip-schema", is_flag=True, default=False,
              help="Skip RDA schema check (use when schema-check ran as a prior step).")
def validate(dmp: Path, policy: Path | None, skip_schema: bool):
    """Validate maDMP against institutional policy. Exit 1 if any error-level rule fails."""
    policy = _policy(policy)
    try:
        report = validate_file(dmp, policy, skip_schema=skip_schema)
    except ValueError as exc:
        _fail(exc)
    click.echo(report.summary())
    sys.exit(0 if report.passed else 1)


# ── report ────────────────────────────────────────────────────────────────

@cli.command()
@click.argument("dmp", type=click.Path(exists=True, path_type=Path))
@_policy_option
@click.option("--format", "fmt", default="text",
              type=click.Choice(["text", "json"]), show_default=True)
@click.option("--skip-schema", is_flag=True, default=False,
              help="Skip RDA schema check (use when schema-check ran as a prior step).")
def report(dmp: Path, policy: Path | None, fmt: str, skip_schema: bool):
    """Print validation report without depositing anything."""
    policy = _policy(policy)
    try:
        r = validate_file(dmp, policy, skip_schema=skip_schema)
    except ValueError as exc:
        _fail(exc)
    click.echo(json.dumps(r.to_dict(), indent=2) if fmt == "json" else r.summary())
    sys.exit(0 if r.passed else 1)


# ── deposit ───────────────────────────────────────────────────────────────

def _adapters(targets: list[str], sandbox: bool) -> dict:
    """An adapter for each target. A missing token, or a target that cannot run
    as asked, is reported as a configuration error, before anything is sent."""
    from .adapters import build_adapter
    try:
        return {target: build_adapter(target, sandbox=sandbox) for target in targets}
    except ValueError as exc:
        _fail(exc)


def _hold_back_refused(dmp_obj, adapters: dict, admitted: set[str] | None,
                       admission: str, *, atomic_outcome: str) -> set[str] | None:
    """The admitted datasets less those a target refuses.

    A target refuses a dataset it could only receive without evidence the plan
    declares, such as its license. The dataset is then held back on every
    target, or under atomic admission the release stops. deposit and publish
    both call this, so that publish looks for the drafts deposit made.
    """
    refused: dict[str, list[str]] = {}
    for target, adapter in adapters.items():
        for key, reason in adapter.refusals(dmp_obj, only_datasets=admitted).items():
            refused.setdefault(key, []).append(f"{target}: {reason}")
    if not refused:
        return admitted
    detail = "\n".join(f"  {key} ({'; '.join(why)})" for key, why in refused.items())
    if admission != "per-dataset":
        click.echo(f"Aborting: a target would have to receive these datasets "
                   f"without evidence the plan declares, and under atomic "
                   f"admission {atomic_outcome}.\n{detail}", err=True)
        sys.exit(1)
    click.echo(f"Holding back {len(refused)} dataset(s) a target would have to "
               f"receive without evidence the plan declares:\n{detail}", err=True)
    return set(admitted or ()) - set(refused)


@cli.command()
@click.argument("dmp", type=click.Path(exists=True, path_type=Path))
@_policy_option
@click.option("--state", "state_path", default="zenodo_state.json", show_default=True,
              type=click.Path(path_type=Path),
              help="State file of the Zenodo target. Other targets use "
                   "<target>_state.json beside the plan.")
@click.option("--release-tag", default="",
              help="The release this deposit is made for (e.g. v1.2.0). Zenodo "
                   "receives it as the record's version, declared as not coming "
                   "from the plan; without it no version is sent.")
@click.option("--sandbox", is_flag=True, default=False)
@click.option("--dry-run", is_flag=True, default=False,
              help="Print the metadata each target would receive and deposit "
                   "nothing. Needs no API token.")
@click.option("--format", "fmt", default="text",
              type=click.Choice(["text", "json"]), show_default=True)
def deposit(dmp: Path, policy: Path | None, state_path: Path,
            release_tag: str, sandbox: bool, dry_run: bool, fmt: str):
    """Validate, then deposit each admitted dataset as a draft on every target.

    Nothing is public until `publish` publishes it. With --dry-run the command
    prints what each target would receive, deposits nothing and needs no token.
    """
    policy = _policy(policy)
    # --- Validate first ---
    try:
        policy_cfg = load_policy(policy)
        report_obj = validate_file(dmp, policy)
    except ValueError as exc:
        _fail(exc)
    if fmt == "text":
        click.echo(report_obj.summary())
    if not report_obj.passed:
        click.echo("Aborting: fix errors before depositing.", err=True)
        sys.exit(1)

    # --- Load DMP object (schema already validated above) ---
    dmp_obj = _load_dmp(dmp, skip_schema=True)

    from .state import (load as load_state, save as save_state,
                        state_filename, dataset_key)
    from .adapters import build_previewer, PublishError

    repo_root = dmp.parent
    version_tag = release_tag
    targets = policy_cfg.targets or ["zenodo"]
    admitted = ({d.dataset_id for d in report_obj.publishable_datasets()}
                if policy_cfg.admission == "per-dataset" else None)

    # --- Dry run: map, print, deposit nothing ---
    if dry_run:
        previews = [rec for target in targets
                    for rec in build_previewer(target)(
                        dmp_obj, version_tag,
                        organization=policy_cfg.organization,
                        link_to_plan=policy_cfg.link_to_plan,
                        only_datasets=admitted)]
        if fmt == "json":
            click.echo(json.dumps({"dry_run": True, "records": previews}, indent=2))
        else:
            for rec in previews:
                click.echo(f"\n--- {rec['target']}: {rec['dataset_id']} ---")
                click.echo(json.dumps(rec["metadata"], indent=2))
                for note in rec.get("notes", []):
                    click.echo(f"Note: {note}")
            click.echo(f"\nDry run: {len(previews)} record(s) would be deposited; "
                       f"nothing was sent.")
        return

    # --- Hold back what a target could only receive degraded ---
    adapters = _adapters(targets, sandbox)
    admitted = _hold_back_refused(dmp_obj, adapters, admitted, policy_cfg.admission,
                                  atomic_outcome="nothing is deposited")

    # The state also keeps what earlier releases deposited. Report only the
    # datasets this run sends.
    sent = {key for d in (getattr(dmp_obj, "dataset", None) or [])
            if (key := dataset_key(d)) and (admitted is None or key in admitted)}

    # --- Deposit to each configured target (own state file per target) ---
    all_results: dict[str, dict] = {}
    for target in targets:
        # --state names the Zenodo file; other targets use <target>_state.json.
        fname = state_path.name if target.lower() == "zenodo" else state_filename(target)
        state = load_state(repo_root, fname)
        adapter = adapters[target]
        try:
            updated_state = adapter.deposit_dmp(
                dmp_obj, state, version_tag,
                policy_version=policy_cfg.version,
                organization=policy_cfg.organization,
                link_to_plan=policy_cfg.link_to_plan,
                only_datasets=admitted,
            )
        except PublishError as exc:
            save_state(repo_root, exc.partial_state, fname)
            click.echo(f"Partial deposit failure on '{target}' — state saved for "
                       f"completed datasets.\n{exc}", err=True)
            sys.exit(1)
        save_state(repo_root, updated_state, fname)
        drafts = {k: v for k, v in updated_state.items() if k in sent}
        all_results[target] = {
            # Both adapters leave each record a draft, until `publish` checks
            # and publishes it or a curator publishes it on the repository.
            "drafts": drafts,
            "new": {k: v for k, v in drafts.items() if k not in state},
            "updated": {k: v for k, v in drafts.items() if k in state},
            # What the records carry that the plan did not supply.
            "injected": _injected(target, dmp_obj, version_tag, sent),
        }

    # --- Output ---
    if fmt == "json":
        click.echo(json.dumps({"targets": all_results}, indent=2))
    else:
        for target, res in all_results.items():
            drafts, new = res["drafts"], res["new"]
            click.echo(f"\nDeposited {len(drafts)} dataset(s) to {target} as drafts. "
                       f"None is public yet: `fair-publish publish` publishes each "
                       f"draft that still says what was deposited.")
            for k, entry in drafts.items():
                action = "new draft" if k in new else "draft updated"
                ref = entry.get("record_id") or entry.get("persistent_id", "?")
                click.echo(f"  [{action}] {k} → {ref} policy={entry['policy_version']}")
            for note in res["injected"]:
                click.echo(f"  [not from the plan] {note}")


def _injected(target: str, dmp_obj, version_tag: str, sent: set[str]) -> list[str]:
    """What this target's records carry from outside the plan.

    Read from one dataset's mapping, since injected fields do not depend on the
    dataset.
    """
    import contextlib
    import io
    from .adapters import build_mapper, injected_notes, injected_writes, record_fields
    from .state import dataset_key

    dataset = next((d for d in (getattr(dmp_obj, "dataset", None) or [])
                    if dataset_key(d) in sent), None)
    if dataset is None:
        return []
    with contextlib.redirect_stderr(io.StringIO()):
        fields = record_fields(target, build_mapper(target, version_tag)(dmp_obj, dataset))
    return injected_notes(fields, injected_writes(target))


# ── publish ───────────────────────────────────────────────────────────────

#: Why a dataset's draft cannot be published, by the status its check gives.
_HELD_BECAUSE = {
    "differs": "the draft differs from what was deposited",
    "missing": "no draft of it was deposited from this release",
    "unreadable": "the draft could not be read",
}


@cli.command()
@click.argument("dmp", type=click.Path(exists=True, path_type=Path))
@_policy_option
@click.option("--state", "state_path", default="zenodo_state.json", show_default=True,
              type=click.Path(path_type=Path),
              help="Zenodo state file written by deposit.")
@click.option("--release-tag", default="",
              help="The release whose drafts to publish, as given to deposit "
                   "(e.g. v1.2.0).")
@click.option("--sandbox", is_flag=True, default=False)
@click.option("--format", "fmt", default="text",
              type=click.Choice(["text", "json"]), show_default=True)
def publish(dmp: Path, policy: Path | None, state_path: Path,
            release_tag: str, sandbox: bool, fmt: str):
    """Publish the drafts a release deposited, each only if it is unchanged.

    Each draft is read back and compared with what `deposit` would send for the
    plan. A draft that differs is held, and the command says what differs. A
    dataset held on one target is held on all, and under atomic admission
    nothing is published while any draft is held. Publishing cannot be undone.
    """
    policy = _policy(policy)
    try:
        policy_cfg = load_policy(policy)
        report_obj = validate_file(dmp, policy)
    except ValueError as exc:
        _fail(exc)
    if fmt == "text":
        click.echo(report_obj.summary())
    if not report_obj.passed:
        click.echo("Aborting: the plan does not pass the policy, so nothing is "
                   "published.", err=True)
        sys.exit(1)

    dmp_obj = _load_dmp(dmp, skip_schema=True)

    from .state import load as load_state, state_filename
    from .adapters import PublishError

    repo_root = dmp.parent
    version_tag = release_tag
    targets = policy_cfg.targets or ["zenodo"]
    admitted = ({d.dataset_id for d in report_obj.publishable_datasets()}
                if policy_cfg.admission == "per-dataset" else None)
    adapters = _adapters(targets, sandbox)
    admitted = _hold_back_refused(dmp_obj, adapters, admitted, policy_cfg.admission,
                                  atomic_outcome="nothing was deposited, so "
                                                 "nothing is published")

    # --- Read every draft back before publishing any ---
    checks = {}
    for target, adapter in adapters.items():
        fname = state_path.name if target.lower() == "zenodo" else state_filename(target)
        checks[target] = adapter.check_drafts(
            dmp_obj, load_state(repo_root, fname), version_tag,
            organization=policy_cfg.organization,
            link_to_plan=policy_cfg.link_to_plan,
            only_datasets=admitted)

    held: dict[str, list[str]] = {}
    for target, target_checks in checks.items():
        for check in target_checks:
            if check.status in _HELD_BECAUSE:
                held.setdefault(check.key, []).append(
                    f"{target}: {_HELD_BECAUSE[check.status]}")
    stop = bool(held) and policy_cfg.admission != "per-dataset"

    # --- Publish what still matches, on every target ---
    published: dict[str, dict[str, str]] = {}
    failed: dict[str, dict[str, str]] = {}
    if not stop:
        for target, target_checks in checks.items():
            for check in target_checks:
                if check.status != "matches" or check.key in held:
                    continue
                try:
                    public_id = adapters[target].publish_draft(check.record)
                except PublishError as exc:
                    failed.setdefault(target, {})[check.key] = str(exc)
                    continue
                published.setdefault(target, {})[check.key] = public_id

    # --- Output ---
    if fmt == "json":
        click.echo(json.dumps({
            "release": version_tag,
            "stopped": stop,
            "published": published,
            "held": held,
            "failed": failed,
            "checks": {target: [vars(c) for c in target_checks]
                       for target, target_checks in checks.items()},
        }, indent=2))
    else:
        for target, target_checks in checks.items():
            click.echo(f"\n{target}:")
            for check in target_checks:
                if check.key in published.get(target, {}):
                    click.echo(f"  [published] {check.key} → {published[target][check.key]}")
                elif check.key in failed.get(target, {}):
                    click.echo(f"  [failed] {check.key}: {failed[target][check.key]}")
                elif check.status == "published":
                    click.echo(f"  [already public] {check.key} ({check.record})")
                elif check.status in _HELD_BECAUSE:
                    click.echo(f"  [held] {check.key}: {_HELD_BECAUSE[check.status]}")
                    for line in check.differences:
                        click.echo(f"      {line}")
                elif check.key in held:
                    click.echo(f"  [held] {check.key}: matches here, held because "
                               f"{'; '.join(held[check.key])}")
                else:
                    click.echo(f"  [not published] {check.key}: matches, but "
                               f"nothing is published while a draft is held")
        count = sum(len(v) for v in published.values())
        if stop:
            click.echo(f"\nAborting: under atomic admission nothing is published "
                       f"while a draft is held ({len(held)} dataset(s)).", err=True)
        else:
            click.echo(f"\nPublished {count} record(s)."
                       + (f" Held {len(held)} dataset(s) on every target." if held else ""))
    sys.exit(1 if held or failed else 0)


def main():
    cli()
