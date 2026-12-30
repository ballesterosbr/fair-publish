"""
Deposit the reconstructed plans with the tool, and keep every exchange with the
repository as evidence.

The deposits the paper reports were made with `fair-publish deposit`, the
command an organization runs. This script runs that same command, in process,
once per plan, and records each HTTP request the adapters make and the answer
the repository gives: method, URL, status, the JSON sent and the JSON received.
A reader without an account can then see what was sent and what the repository
stored, after the test installation has been emptied.

What is left out of the record, so that it can be published:
  - the token: no header is recorded, and an ``access_token`` query parameter
    is dropped from the URL;
  - the account: the keys ``owner``, ``owners`` and ``owned_by`` are removed
    from every body, as in the other probes;
  - file contents: an upload is recorded by its size.

The token is read from the file given with --token-file and put in the
environment variable the adapter reads (ZENODO_TOKEN or DATAVERSE_TOKEN). It is
never printed or written.

Usage:
  uv run --project .. python record_deposits.py \\
      --policy policies/I1_permissive.yml --release-tag v1.0.0 --sandbox \\
      --token-file ~/.config/fair-publish/zenodo-sandbox.token \\
      --out probes/deposits/<date>/zenodo plans/*.json

The tool writes its state file beside the plans, as in a repository; the script
copies it into --out at the end.

With --check it deposits nothing. It reads back each draft the release
deposited and compares it with what the deposit sent, as `fair-publish publish`
does before publishing, and records the reads and the verdicts. It publishes
nothing.

With --publish it runs `fair-publish publish`, the command of the publication
workflow, and records it in the same way, in <plan>.publish.*. The command reads
back each draft the release deposited and publishes those that still match.
Publishing cannot be undone.

The state files of the deposits of 16 December 2026 are kept only in
probes/deposits/2026-12-16/, not in plans/: a deposit made from plans/ with
another account would otherwise try to update drafts that belong to the
depositor of that test. --check reads the state beside the plans, so it needs
the state file copied back there, and only that depositor's token can read
those drafts.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ACCOUNT_KEYS = {"owner", "owners", "owned_by"}
TOKEN_VARIABLE = {"zenodo": "ZENODO_TOKEN", "dataverse": "DATAVERSE_TOKEN"}


def without_account(value):
    """The body with the account's keys removed, at any depth."""
    if isinstance(value, dict):
        return {k: without_account(v) for k, v in value.items() if k not in ACCOUNT_KEYS}
    if isinstance(value, list):
        return [without_account(v) for v in value]
    return value


def without_token(url: str) -> str:
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "access_token"]
    return urlunsplit(parts._replace(query=urlencode(query)))


def body_sent(kwargs: dict):
    if kwargs.get("json") is not None:
        return without_account(kwargs["json"])
    data = kwargs.get("data")
    if data is None:
        return None
    if isinstance(data, (bytes, bytearray)):
        return {"bytes": len(data)}
    if isinstance(data, str):
        try:
            return without_account(json.loads(data))
        except ValueError:
            return {"chars": len(data)}
    if hasattr(data, "seek") and hasattr(data, "tell"):
        here = data.tell()
        data.seek(0, os.SEEK_END)
        size = data.tell()
        data.seek(here)
        return {"bytes": size}
    return {"type": type(data).__name__}


def body_received(response):
    try:
        return without_account(response.json())
    except ValueError:
        return {"text": response.text[:2000]}


@contextlib.contextmanager
def recording(log: list[dict], pause: float = 0.0):
    """Record every request made through ``requests`` while the block runs.

    ``pause`` seconds pass before each request. The adapters do not retry a
    refusal for too many requests, and a deposit of a whole plan makes about
    three per dataset.
    """
    import requests.sessions
    original = requests.sessions.Session.request

    def request(self, method, url, **kwargs):
        time.sleep(pause)
        response = original(self, method, url, **kwargs)
        log.append({
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "method": method.upper(),
            # The address as requested, query included: a read names its
            # dataset there (?persistentId=doi:...), not in the path.
            "url": without_token(getattr(response, "url", None) or url),
            "status": response.status_code,
            "sent": body_sent(kwargs),
            "received": body_received(response),
        })
        return response

    requests.sessions.Session.request = request
    try:
        yield
    finally:
        requests.sessions.Session.request = original


def run_command(command: str, plan: Path, args) -> tuple[int, str, str, list[dict]]:
    """`fair-publish deposit` or `publish` on one plan, with every exchange."""
    from fair_publish.cli import cli

    argv = [command, str(plan), "--policy", str(args.policy),
            "--release-tag", args.release_tag, "--format", "json"]
    if args.sandbox:
        argv.append("--sandbox")
    log: list[dict] = []
    out, err = io.StringIO(), io.StringIO()
    with recording(log, args.pause), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        try:
            cli.main(argv, standalone_mode=False)
            code = 0
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
        except Exception as exc:  # recorded, not hidden
            print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
            code = 1
    return code, out.getvalue(), err.getvalue(), log


def run_check(plan: Path, target: str, args) -> tuple[list[dict], list[dict]]:
    """The draft check `publish` makes, without publishing: verdicts and reads."""
    from fair_publish.adapters import build_adapter
    from fair_publish.cli import _load_dmp
    from fair_publish.policy import load as load_policy
    from fair_publish.state import load as load_state

    cfg = load_policy(args.policy)
    dmp = _load_dmp(plan, skip_schema=True)
    state = load_state(plan.parent, f"{target}_state.json")
    adapter = build_adapter(target, sandbox=args.sandbox)
    log: list[dict] = []
    with recording(log, args.pause), contextlib.redirect_stderr(io.StringIO()):
        checks = adapter.check_drafts(dmp, state, args.release_tag,
                                      organization=cfg.organization,
                                      link_to_plan=cfg.link_to_plan)
    verdicts = [{"dataset_id": c.key, "record": c.record, "status": c.status,
                 "differences": c.differences} for c in checks]
    return verdicts, log


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("plans", nargs="+", type=Path)
    ap.add_argument("--policy", type=Path, required=True)
    ap.add_argument("--release-tag", required=True)
    ap.add_argument("--sandbox", action="store_true")
    ap.add_argument("--token-file", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="deposit nothing: read back and compare this release's drafts")
    mode.add_argument("--publish", action="store_true",
                      help="publish this release's drafts that still match, which "
                           "cannot be undone")
    ap.add_argument("--pause", type=float, default=0.7,
                    help="seconds before each request (default 0.7, under 90 a minute)")
    args = ap.parse_args()

    from fair_publish.policy import load as load_policy
    targets = [t.lower() for t in (load_policy(args.policy).targets or ["zenodo"])]
    if len(targets) != 1:
        raise SystemExit("One target per run, so that each log is one repository's.")
    target = targets[0]
    os.environ[TOKEN_VARIABLE[target]] = args.token_file.expanduser().read_text().strip()

    args.out.mkdir(parents=True, exist_ok=True)
    if args.check:
        for plan in args.plans:
            verdicts, log = run_check(plan, target, args)
            (args.out / f"{plan.stem}.check.json").write_text(
                json.dumps(verdicts, indent=1, ensure_ascii=False) + "\n")
            (args.out / f"{plan.stem}.check.http.json").write_text(
                json.dumps(log, indent=1, ensure_ascii=False) + "\n")
            counts: dict[str, int] = {}
            for v in verdicts:
                counts[v["status"]] = counts.get(v["status"], 0) + 1
            print(f"{plan.stem}: {counts}, {len(log)} requests", file=sys.stderr)
        return 0
    command = "publish" if args.publish else "deposit"
    failed = 0
    for plan in args.plans:
        code, stdout, stderr, log = run_command(command, plan, args)
        stem = plan.stem + (".publish" if args.publish else "")
        (args.out / f"{stem}.http.json").write_text(
            json.dumps(log, indent=1, ensure_ascii=False) + "\n")
        (args.out / f"{stem}.stdout.json").write_text(stdout)
        (args.out / f"{stem}.stderr.txt").write_text(stderr)
        print(f"{stem}: exit {code}, {len(log)} requests", file=sys.stderr)
        failed += code != 0
        # Publishing leaves the state file as the deposit wrote it.
        state = plan.parent / f"{target}_state.json"
        if state.exists() and not args.publish:
            shutil.copy(state, args.out / state.name)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
