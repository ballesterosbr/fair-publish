"""The reusable workflows, run step by step against local git repositories.

What can go wrong in them is mostly shell and git, so each ``run:`` step runs
with bash in a clone checked out on a tag, as actions/checkout leaves a
release, against a bare repository standing in for GitHub. Like GitHub, it
refuses the job's token a ref on a commit whose workflow files differ from
main's. The policy is in another bare repository, the organization's .github
repository. ``uses:`` steps are skipped, ``pip`` installs nothing,
``fair-publish`` is the real command line with a target that keeps its drafts
in memory, and ``python3`` is the version the workflow sets up.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
STATE_BRANCH = "fair-publish-state"


def _git_version() -> tuple[int, ...]:
    out = subprocess.run(["git", "--version"], capture_output=True, text=True).stdout
    return tuple(int(n) for n in re.findall(r"\d+", out)[:2])


pytestmark = pytest.mark.skipif(
    not shutil.which("git") or not shutil.which("bash") or _git_version() < (2, 42),
    reason="needs bash and git 2.42 or later (worktree --orphan), as GitHub's runners have")


def _python(version: str) -> str | None:
    """An interpreter of the version a workflow sets up, if this machine has one."""
    found = shutil.which(f"python{version}")
    if found:
        return found
    if shutil.which("uv"):
        out = subprocess.run(["uv", "python", "find", "--no-project", version],
                             capture_output=True, text=True)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    return None


#: fair-publish as installed on the runner: the real command line, with a
#: target that keeps its drafts in memory and logs what it is asked to do.
FAKE_FAIR_PUBLISH = '''#!@PYTHON@
import json, os, sys
import fair_publish.adapters as adapters
from fair_publish.adapters import DraftCheck, PublishError
from fair_publish.cli import main
from fair_publish.state import dataset_key

HELD = set(filter(None, os.environ.get("FAKE_HELD", "").split(",")))


def log(**event):
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps(event) + "\\n")


def public():
    """The records published so far, by any job of the project."""
    path = os.environ["FAKE_PUBLIC"]
    return set(open(path).read().split()) if os.path.exists(path) else set()


class Target:
    def refusals(self, dmp, *, only_datasets=None):
        return {}

    def deposit_dmp(self, dmp, state, version_tag, policy_version="unversioned", **kw):
        log(deposit=version_tag, state_seen=state,
            dataverse_alias=os.environ.get("DATAVERSE_ALIAS"))
        out = dict(state)
        for i, dataset in enumerate(dmp.dataset):
            key = dataset_key(dataset)
            record = (state.get(key) or {}).get("record_id") or str(100 + i)
            out[key] = {"record_id": record, "policy_version": policy_version,
                        "plan_version": version_tag}
        if os.environ.get("FAKE_FAIL"):
            raise PublishError("connection reset after the first record", out)
        return out

    def check_drafts(self, dmp, state, version_tag, **kw):
        if "DATAVERSE_ALIAS" in os.environ:
            log(checked_in=os.environ["DATAVERSE_ALIAS"])
        checks = []
        for dataset in dmp.dataset:
            key = dataset_key(dataset)
            entry = state.get(key) or {}
            if entry.get("plan_version") != version_tag:
                checks.append(DraftCheck(key, "", "missing", []))
            elif entry["record_id"] in public():
                checks.append(DraftCheck(key, entry["record_id"], "published"))
            elif key in HELD:
                checks.append(DraftCheck(key, entry["record_id"], "differs", [
                    "license: deposited 'cc-by-4.0', the draft has 'cc0-1.0'"]))
            else:
                checks.append(DraftCheck(key, entry["record_id"], "matches"))
        return checks

    def publish_draft(self, record):
        log(published=record)
        with open(os.environ["FAKE_PUBLIC"], "a") as f:
            f.write(record + "\\n")
        return "10.5072/zenodo." + record


adapters.build_adapter = lambda target, *, sandbox=False: Target()
sys.argv[0] = "fair-publish"
main()
'''

FAKE_PIP = '''#!/bin/sh
echo "$*" >> "$FAKE_PIP_LOG"
'''

EXAMPLE_POLICY = (ROOT / "example" / "policy.yml").read_text()

#: The example policy with a version, which each state entry records.
def versioned(version: str) -> str:
    return f'version: "{version}"\n' + EXAMPLE_POLICY

#: The example policy with funding raised from a warning to an error. The
#: example plan declares no awarded funding, so it fails this policy.
STRICT_POLICY = EXAMPLE_POLICY.replace(
    "  - name: Funding/grant present\n    severity: warning",
    "  - name: Funding/grant present\n    severity: error")
assert STRICT_POLICY != EXAMPLE_POLICY

#: The project's own workflow, which calls fair-deposit.yml as the README shows.
CALLER = """\
on:
  release:
    types: [published]
permissions:
  contents: write
jobs:
  deposit:
    uses: example-org/.github/.github/workflows/fair-deposit.yml@v1
    with:
      dmp_path: dmp.json
      fair_publish_version: "0.1.0"
    secrets:
      zenodo_token: ${{ secrets.ZENODO_TOKEN }}
"""

#: What GitHub does with a push made with a workflow's token, which cannot have
#: the `workflows` permission: it refuses a ref on a commit whose workflow files
#: are new or changed with respect to the default branch. Seen in the
#: end-to-end test on GitHub on 30 Dec 2026, where a tag on the release commit
#: was refused once main had changed a workflow, and a new branch whose only
#: file is the state was accepted. The job's steps run with GITHUB_ACTIONS=true,
#: as on a runner. The pushes that set up the project do not.
GITHUB_WORKFLOW_RULE = r"""#!/bin/sh
[ "$GITHUB_ACTIONS" = true ] || exit 0
refused=0
while read -r old new ref; do
  commit=$(git rev-parse --verify --quiet "$new^{commit}") || continue
  for file in $(git diff --name-only --no-renames --diff-filter=AM main "$commit" -- .github/workflows); do
    echo "refusing to allow a GitHub App to create or update workflow \`$file\` without \`workflows\` permission" >&2
    refused=1
  done
done
exit $refused
"""


def _quiet_git_env(home: Path) -> dict[str, str]:
    """Git with no user or system configuration, and its messages in English."""
    return {"PATH": os.environ["PATH"], "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1",
            "LC_ALL": "C"}


class Project:
    """A bare repository standing in for GitHub, holding the example plan on
    main, and a working clone to make releases from. The policy is in another
    one, the organization's .github repository, as the README sets it up."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.home = tmp / "home"
        self.home.mkdir()
        self.origin = tmp / "origin.git"
        self.seed = tmp / "seed"
        self.git("init", "--quiet", "--bare", "-b", "main", str(self.origin))
        hook = self.origin / "hooks" / "pre-receive"
        hook.write_text(GITHUB_WORKFLOW_RULE)
        hook.chmod(0o755)
        self.git("init", "--quiet", "-b", "main", str(self.seed))
        shutil.copy(ROOT / "example" / "dmp.json", self.seed / "dmp.json")
        caller = self.seed / ".github" / "workflows" / "deposit.yml"
        caller.parent.mkdir(parents=True)
        caller.write_text(CALLER)
        self.git("-C", self.seed, "add", "-A")
        self.commit("The plan")
        self.git("-C", self.seed, "remote", "add", "origin", str(self.origin))
        self.git("-C", self.seed, "push", "--quiet", "origin", "main")
        # The folder stands in for https://github.com, where the organization's
        # .github repository holds the policy.
        self.server = tmp / "github"
        self.policy_origin = self.server / "example-org" / ".github.git"
        self.policy_seed = tmp / "policy-seed"
        self.git("init", "--quiet", "--bare", "-b", "main", str(self.policy_origin))
        self.git("init", "--quiet", "-b", "main", str(self.policy_seed))
        self.git("-C", self.policy_seed, "remote", "add", "origin", str(self.policy_origin))
        self.set_policy(EXAMPLE_POLICY)
        self.jobs = 0

    def git(self, *args, check=True) -> str:
        env = {**_quiet_git_env(self.home),
               "GIT_AUTHOR_NAME": "PI", "GIT_AUTHOR_EMAIL": "pi@example.org",
               "GIT_COMMITTER_NAME": "PI", "GIT_COMMITTER_EMAIL": "pi@example.org"}
        out = subprocess.run(["git", *map(str, args)], env=env, capture_output=True,
                             text=True)
        if check and out.returncode:
            raise AssertionError(f"git {' '.join(map(str, args))}: {out.stderr}")
        return out.stdout

    def commit(self, message: str) -> None:
        self.git("-C", self.seed, "commit", "--quiet", "--allow-empty", "-m", message)

    def set_policy(self, text: str | None) -> None:
        """Commit the organization's policy, or remove it with None, and push."""
        path = self.policy_seed / ".github" / "policies" / "fair-policy.yml"
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("-C", self.policy_seed, "add", "-A")
        self.git("-C", self.policy_seed, "commit", "--quiet", "-m", "Change the policy")
        self.git("-C", self.policy_seed, "push", "--quiet", "origin", "main")

    def tag_policy(self, tag: str) -> None:
        self.git("-C", self.policy_seed, "tag", tag)
        self.git("-C", self.policy_seed, "push", "--quiet", "origin", tag)

    def change_plan(self, change) -> None:
        """Edit dmp.json on main and push it, as an author would."""
        path = self.seed / "dmp.json"
        plan = json.loads(path.read_text())
        change(plan)
        path.write_text(json.dumps(plan, indent=2))
        self.git("-C", self.seed, "commit", "--quiet", "-am", "Edit the plan")
        self.git("-C", self.seed, "push", "--quiet", "origin", "main")

    def change_workflows(self) -> None:
        """Change the project's workflow on main and push it, as the end-to-end
        test did on 30 Dec 2026 when it moved to a newer fair-publish after
        its release."""
        path = self.seed / ".github" / "workflows" / "deposit.yml"
        path.write_text(path.read_text().replace('"0.1.0"', '"0.1.1"'))
        self.git("-C", self.seed, "commit", "--quiet", "-am", "Install fair-publish 0.1.1")
        self.git("-C", self.seed, "push", "--quiet", "origin", "main")

    def release(self, tag: str) -> None:
        """What a PI does: tag main and push the tag. A first release needs no commit."""
        if tag != "v1.0.0":
            self.commit(f"Work towards {tag}")
            self.git("-C", self.seed, "push", "--quiet", "origin", "main")
        self.git("-C", self.seed, "tag", tag)
        self.git("-C", self.seed, "push", "--quiet", "origin", tag)

    # what the bare repository holds
    def rev(self, ref: str) -> str:
        return self.git("-C", self.origin, "rev-parse", ref).strip()

    def tags(self) -> list[str]:
        return self.git("-C", self.origin, "tag").split()

    def tag_message(self, tag: str) -> str:
        return self.git("-C", self.origin, "tag", "-l", "--format=%(contents)", tag)

    def files_on(self, branch: str) -> list[str]:
        return self.git("-C", self.origin, "ls-tree", "-r", "--name-only", branch).split()

    def state(self) -> dict:
        return json.loads(self.git("-C", self.origin, "show",
                                   f"{STATE_BRANCH}:zenodo_state.json"))

    def commits_on(self, branch: str) -> int:
        return int(self.git("-C", self.origin, "rev-list", "--count", branch))

    def run(self, workflow: str, *, ref: str, inputs: dict, ref_name: str | None = None,
            env: dict | None = None, secrets: dict | None = None) -> "Job":
        self.jobs += 1
        job = Job(workflow, self, self.tmp / f"job{self.jobs}", ref=ref,
                  ref_name=ref_name or ref, inputs=inputs, env=env or {},
                  secrets=secrets or {})
        job.run()
        return job


class Job:
    """One run of a reusable workflow's only job, as GitHub would run it."""

    EXPRESSION = re.compile(r"\$\{\{\s*(.*?)\s*\}\}")

    def __init__(self, workflow: str, project: Project, tmp: Path, *, ref: str,
                 ref_name: str, inputs: dict, env: dict, secrets: dict):
        doc = yaml.safe_load((WORKFLOWS / workflow).read_text())
        on = doc.get("on", doc.get(True))      # YAML 1.1 reads the key `on` as True
        declared = on["workflow_call"]["inputs"]
        self.inputs = {name: spec.get("default", "") for name, spec in declared.items()}
        unknown = set(inputs) - set(declared)
        assert not unknown, f"{workflow} declares no input {unknown}"
        self.inputs.update(inputs)
        missing = [n for n, spec in declared.items()
                   if spec.get("required") and n not in inputs]
        assert not missing, f"{workflow} requires {missing}"
        (_, self.job), = doc["jobs"].items()
        self.github = {"ref_name": ref_name, "repository": "example-org/project",
                       "repository_owner": "example-org",
                       "server_url": project.server.as_uri(), "run_id": "1"}
        self.secrets = {"zenodo_token": "not-a-token", "GITHUB_TOKEN": "not-a-token",
                        **secrets}
        self.outputs: dict[str, dict[str, str]] = {}
        self.outcomes: dict[str, str] = {}
        self.steps: list[tuple[str, int, str, str]] = []
        self.failed = False

        tmp.mkdir()
        self.tmp = tmp
        self.work = tmp / "work"
        self.log = tmp / "fair-publish.log"
        self.pip_log = tmp / "pip.log"
        self.summary = tmp / "summary.md"
        for path in (self.log, self.pip_log, self.summary):
            path.write_text("")
        (tmp / "runner").mkdir()

        # actions/checkout: every branch and tag fetched, the release checked out
        # as a tag, which leaves no branch to commit on.
        project.git("clone", "--quiet", project.origin, self.work)
        project.git("-C", self.work, "checkout", "--quiet", "--detach", ref)

        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        python = self._setup_python()
        (bin_dir / "python3").symlink_to(python)
        (bin_dir / "fair-publish").write_text(
            FAKE_FAIR_PUBLISH.replace("@PYTHON@", sys.executable))
        (bin_dir / "pip").write_text(FAKE_PIP)
        for name in ("fair-publish", "pip"):
            (bin_dir / name).chmod(0o755)

        self.env = {**_quiet_git_env(project.home),
                    "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                    "GITHUB_ACTIONS": "true",
                    "RUNNER_TEMP": str(tmp / "runner"),
                    "GITHUB_WORKSPACE": str(self.work),
                    "GITHUB_STEP_SUMMARY": str(self.summary),
                    "FAKE_LOG": str(self.log), "FAKE_PIP_LOG": str(self.pip_log),
                    "FAKE_PUBLIC": str(project.tmp / "public.txt"),
                    **env}

    def _setup_python(self) -> str:
        version = next(str(step["with"]["python-version"]) for step in self.job["steps"]
                       if str(step.get("uses", "")).startswith("actions/setup-python"))
        found = _python(version)
        if not found:
            pytest.skip(f"the workflow's steps run on Python {version}, not found here")
        return found

    # --- expressions -------------------------------------------------------

    def _value(self, ref: str):
        parts = ref.split(".")
        if parts[0] == "inputs" and len(parts) == 2:
            return self.inputs[parts[1]]
        if parts[0] in ("github", "secrets") and len(parts) == 2:
            return getattr(self, parts[0]).get(parts[1], "")
        if parts[0] == "steps" and len(parts) == 4 and parts[2] == "outputs":
            return self.outputs.get(parts[1], {}).get(parts[3], "")
        if parts[0] == "steps" and len(parts) == 3 and parts[2] == "outcome":
            return self.outcomes.get(parts[1], "skipped")
        raise AssertionError(f"this harness does not know the expression {ref!r}")

    def _text(self, value) -> str:
        return ("true" if value else "false") if isinstance(value, bool) else str(value)

    def substitute(self, text: str) -> str:
        return self.EXPRESSION.sub(lambda m: self._text(self._value(m.group(1))), text)

    def condition(self, expression) -> bool:
        if expression is None:
            return not self.failed
        text = str(expression).strip()
        if text.startswith("${{"):
            text = text[3:-2].strip()
        statuses = ("always()", "success()", "failure()", "cancelled()")
        implicit = not any(s in text for s in statuses)
        python = (text.replace("always()", "True").replace("cancelled()", "False")
                  .replace("success()", str(not self.failed))
                  .replace("failure()", str(self.failed))
                  .replace("&&", " and ").replace("||", " or "))
        python = re.sub(r"!(?!=)", " not ", python)
        python = re.sub(r"\b(?:inputs|steps|github)\.[\w.-]+",
                        lambda m: repr(self._value(m.group(0))), python)
        result = bool(eval(python, {"__builtins__": {}}, {}))  # noqa: S307 — our own YAML
        return (not self.failed and result) if implicit else result

    # --- running -------------------------------------------------------------

    def run(self) -> None:
        for n, step in enumerate(self.job["steps"]):
            if "uses" in step:
                continue
            if not self.condition(step.get("if")):
                if "id" in step:
                    self.outcomes[step["id"]] = "skipped"
                continue
            script = self.tmp / f"step{n}.sh"
            script.write_text(self.substitute(step["run"]))
            output = self.tmp / f"output{n}"
            output.write_text("")
            env = {**self.env, "GITHUB_OUTPUT": str(output),
                   **{k: self.substitute(str(v)) for k, v in (step.get("env") or {}).items()}}
            # GitHub runs a step with no `shell:` as `bash -e {0}`.
            done = subprocess.run(["bash", "-e", str(script)], cwd=self.work, env=env,
                                  capture_output=True, text=True)
            self.steps.append((step["name"], done.returncode, done.stdout, done.stderr))
            if "id" in step:
                self.outputs[step["id"]] = dict(
                    line.split("=", 1) for line in output.read_text().splitlines()
                    if "=" in line)
                self.outcomes[step["id"]] = "failure" if done.returncode else "success"
            if done.returncode:
                self.failed = True

    @property
    def succeeded(self) -> bool:
        return not self.failed

    def ran(self, name: str) -> bool:
        return any(step == name for step, *_ in self.steps)

    def events(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def report(self) -> str:
        """What each step did, for an assertion message."""
        return "\n".join(f"--- {name}: exit {code}\n{out[-1500:]}{err[-1500:]}"
                         for name, code, out, err in self.steps)


@pytest.fixture
def project(tmp_path) -> Project:
    project = Project(tmp_path)
    project.release("v1.0.0")
    return project


def deposit(project: Project, tag: str, env: dict | None = None,
            secrets: dict | None = None, **inputs) -> Job:
    return project.run("fair-deposit.yml", ref=tag,
                       inputs={"dmp_path": "dmp.json", **inputs}, env=env, secrets=secrets)


# ---------------------------------------------------------------------------
# fair-deposit.yml
# ---------------------------------------------------------------------------

def test_the_state_reaches_the_next_release(project):
    """Pushed from the tag a release checks out, the state would be refused, and
    the next release would deposit every dataset a second time."""
    main = project.rev("main")
    first = deposit(project, "v1.0.0")
    assert first.succeeded, first.report()

    state = project.state()
    (key, entry), = state.items()
    assert (entry["record_id"], entry["plan_version"]) == ("100", "v1.0.0")
    assert project.files_on(STATE_BRANCH) == ["zenodo_state.json"], "the branch holds only state"
    assert project.rev("main") == main, "nothing is pushed to the protected branch"
    assert "deposited/v1.0.0" in project.tags()

    project.release("v1.1.0")
    second = deposit(project, "v1.1.0")
    assert second.succeeded, second.report()
    assert [e["state_seen"] for e in second.events()] == [state], \
        "the second release starts from the state the first one saved"
    assert project.state() == {key: {**entry, "plan_version": "v1.1.0"}}, \
        "the same record, updated, and no second one"
    assert project.commits_on(STATE_BRANCH) == 2


def test_a_deposit_that_fails_part_way_still_saves_what_it_made(project):
    """The records made before the failure exist on the repository; without
    their state the next release would make them again."""
    job = deposit(project, "v1.0.0", env={"FAKE_FAIL": "1"})
    assert not job.succeeded
    assert project.state()[next(iter(project.state()))]["record_id"] == "100"
    assert "deposited/v1.0.0" not in project.tags(), "a failed release is not marked deposited"


def test_running_the_same_release_again_is_harmless(project):
    assert deposit(project, "v1.0.0").succeeded
    again = deposit(project, "v1.0.0")
    assert again.succeeded, again.report()
    assert project.commits_on(STATE_BRANCH) == 1, "the state did not change"


def test_the_summary_lists_the_drafts(project):
    job = deposit(project, "v1.0.0")
    assert job.succeeded, job.report()
    summary = job.summary.read_text()
    assert f"| zenodo | {next(iter(project.state()))} | 100 | " in summary
    assert f"State files: branch `{STATE_BRANCH}`" in summary


def test_the_status_tag_is_on_the_state_commit_and_names_the_release(project):
    """Not on the release commit, which GitHub may refuse to tag (next test)."""
    job = deposit(project, "v1.0.0")
    assert job.succeeded, job.report()
    assert project.rev("deposited/v1.0.0^{commit}") == project.rev(STATE_BRANCH)
    assert (f"Release commit: {project.rev('v1.0.0^{commit}')}"
            in project.tag_message("deposited/v1.0.0"))


def test_a_release_behind_a_changed_workflow_is_marked_deposited(project):
    """The release commit keeps the workflow files main has changed since, and
    GitHub refuses the job's token a tag on it: "refusing to allow a GitHub App
    to create or update workflow ... without `workflows` permission"."""
    project.change_workflows()
    job = deposit(project, "v1.0.0")
    assert job.succeeded, job.report()
    assert "deposited/v1.0.0" in project.tags()


def test_the_dataverse_collection_reaches_the_command(project):
    """Without it, every dataset would go into the installation's root collection."""
    job = deposit(project, "v1.0.0", dataverse_alias="my-lab")
    assert job.succeeded, job.report()
    assert job.events()[0]["dataverse_alias"] == "my-lab"
    publication = publish(project, "v1.0.0", dataverse_alias="my-lab")
    assert publication.succeeded, publication.report()
    assert {"checked_in": "my-lab"} in publication.events()


def test_left_unset_the_collection_is_the_adapters_default(project):
    """An empty DATAVERSE_ALIAS would name no collection at all."""
    job = deposit(project, "v1.0.0")
    assert job.succeeded, job.report()
    assert job.events()[0]["dataverse_alias"] is None


def test_a_pinned_version_is_one_requirement(project):
    """`fair-publish==0.1.0 0.1.0` would make pip look for a package named 0.1.0."""
    job = deposit(project, "v1.0.0", fair_publish_version="0.1.0")
    assert job.pip_log.read_text().split("\n")[0] == "install fair-publish==0.1.0"


# ---------------------------------------------------------------------------
# The policy, read from the organization's .github repository
# ---------------------------------------------------------------------------

def test_the_policy_comes_from_the_organization_even_if_the_project_has_one(project):
    """A project cannot replace its organization's policy with a file of its own."""
    project.set_policy(versioned("organization"))
    own = project.seed / ".github" / "policies" / "fair-policy.yml"
    own.parent.mkdir(parents=True)
    own.write_text(versioned("project"))
    project.git("-C", project.seed, "add", "-A")
    project.release("v1.1.0")
    job = deposit(project, "v1.1.0")
    assert job.succeeded, job.report()
    assert {e["policy_version"] for e in project.state().values()} == {"organization"}


def test_without_the_policy_the_job_stops_and_deposits_nothing(project):
    """The default rules are not the institution's, so they never stand in for
    a policy that is missing."""
    project.set_policy(None)
    job = deposit(project, "v1.0.0")
    assert not job.succeeded
    assert not job.ran("Deposit datasets as drafts")
    assert ("No policy at .github/policies/fair-policy.yml in example-org/.github"
            in job.report())
    assert job.events() == []


def test_a_policy_repository_that_cannot_be_read_stops_the_job(project):
    job = deposit(project, "v1.0.0", policy_repository="example-org/policies")
    assert not job.succeeded
    assert "Could not read the policy repository example-org/policies" in job.report()
    assert job.events() == []


def test_policy_ref_pins_the_version_of_the_policy(project):
    """Left unset, the default branch: the policy as the organization has it now."""
    project.set_policy(versioned("2026-a"))
    project.tag_policy("policy-2026-a")
    project.set_policy(versioned("2026-b"))
    assert deposit(project, "v1.0.0", policy_ref="policy-2026-a").succeeded
    assert {e["policy_version"] for e in project.state().values()} == {"2026-a"}
    project.release("v1.1.0")
    assert deposit(project, "v1.1.0").succeeded
    assert {e["policy_version"] for e in project.state().values()} == {"2026-b"}


def test_the_summary_names_the_policy_and_its_commit(project):
    job = deposit(project, "v1.0.0")
    commit = project.git("-C", project.policy_origin, "rev-parse", "--short=12",
                         "main").strip()
    assert (f"Policy: `.github/policies/fair-policy.yml` in `example-org/.github` "
            f"at `{commit}`") in job.summary.read_text()


def test_a_token_for_the_policy_repository_stays_out_of_the_log(project):
    """A private .github repository is read with policy_token, which is never printed."""
    job = deposit(project, "v1.0.0", secrets={"policy_token": "secret-token-1234"})
    assert job.succeeded, job.report()
    assert "secret-token-1234" not in job.report()


# ---------------------------------------------------------------------------
# fair-publish.yml
# ---------------------------------------------------------------------------

def publish(project: Project, tag: str, env: dict | None = None, **inputs) -> Job:
    """Run by hand from main, for the release it names."""
    return project.run("fair-publish.yml", ref=tag, ref_name="main",
                       inputs={"dmp_path": "dmp.json", "release_tag": tag, **inputs},
                       env=env)


def test_drafts_that_still_match_are_published_and_the_release_tagged(project):
    assert deposit(project, "v1.0.0").succeeded
    key = next(iter(project.state()))
    job = publish(project, "v1.0.0")
    assert job.succeeded, job.report()
    assert job.events() == [{"published": "100"}]
    assert "published/v1.0.0" in project.tags()
    assert json.loads(job.outputs["publish"]["published_records"]) == {
        "zenodo": {key: "10.5072/zenodo.100"}}
    assert f"| zenodo | {key} | 10.5072/zenodo.100 |" in job.summary.read_text()


def test_publication_after_main_changed_a_workflow_tags_the_release(project):
    """The end-to-end test on GitHub on 30 Dec 2026: main moved to a newer
    fair-publish after the release, the drafts were published, and the tag on
    the release commit was refused."""
    assert deposit(project, "v1.0.0").succeeded
    project.change_workflows()
    job = publish(project, "v1.0.0")
    assert job.succeeded, job.report()
    assert project.rev("published/v1.0.0^{commit}") == project.rev(STATE_BRANCH)
    assert (f"Release commit: {project.rev('v1.0.0^{commit}')}"
            in project.tag_message("published/v1.0.0"))


def test_publishing_again_once_every_draft_is_public_tags_the_release(project):
    """Run again after a run that published the drafts but did not tag the
    release, the job publishes nothing, says the records are public, and tags it."""
    assert deposit(project, "v1.0.0").succeeded
    key = next(iter(project.state()))
    assert publish(project, "v1.0.0").succeeded
    project.git("-C", project.origin, "tag", "-d", "published/v1.0.0")
    again = publish(project, "v1.0.0")
    assert again.succeeded, again.report()
    assert again.events() == [], "nothing is published twice"
    assert f"| zenodo | {key} | already public, record 100 |" in again.summary.read_text()
    assert "published/v1.0.0" in project.tags()


def test_a_changed_draft_is_held_and_the_summary_says_what_changed(project):
    """An edit made on the repository would reach the public record without
    passing the policy, so the job fails and names the change."""
    assert deposit(project, "v1.0.0").succeeded
    key = next(iter(project.state()))
    job = publish(project, "v1.0.0", env={"FAKE_HELD": key})
    assert not job.succeeded
    assert job.events() == [], "nothing is published"
    assert "published/v1.0.0" not in project.tags()
    summary = job.summary.read_text()
    assert f"- `{key}`: zenodo: the draft differs from what was deposited" in summary
    assert "  - zenodo: license: deposited 'cc-by-4.0', the draft has 'cc0-1.0'" in summary
    assert job.ran("Fail if a draft was not published")


def test_an_earlier_release_finds_its_drafts_replaced(project):
    """v1.1.0 deposited after v1.0.0 updated the same drafts: asked for
    v1.0.0, the job publishes nothing rather than v1.1.0's metadata."""
    assert deposit(project, "v1.0.0").succeeded
    project.release("v1.1.0")
    assert deposit(project, "v1.1.0").succeeded
    job = publish(project, "v1.0.0")
    assert not job.succeeded
    assert [e for e in job.events() if "published" in e] == []
    assert "no draft of it was deposited from this release" in job.summary.read_text()


def test_a_policy_tightened_after_the_deposit_applies_before_publication(project):
    """Publication reads the policy as it is now, so a rule the organization
    raised to an error since the deposit stops the drafts from becoming public."""
    assert deposit(project, "v1.0.0").succeeded
    project.set_policy(STRICT_POLICY)
    job = publish(project, "v1.0.0")
    assert not job.succeeded
    assert not [e for e in job.events() if "published" in e]
    assert "Funding/grant present" in job.report()
    assert "fair-publish stopped before writing its result." in job.summary.read_text()


def test_publishing_before_any_deposit_says_there_is_nothing_to_publish(project):
    job = publish(project, "v1.0.0")
    assert not job.succeeded
    assert "no release of this repository has been deposited" in job.report()
    assert not job.ran("Publish the drafts that still match")


# ---------------------------------------------------------------------------
# fair-validate.yml
# ---------------------------------------------------------------------------

def validate(project: Project) -> Job:
    """On a push to main."""
    return project.run("fair-validate.yml", ref="main", inputs={"dmp_path": "dmp.json"})


def test_a_plan_that_passes_the_policy_passes_the_gate(project):
    job = validate(project)
    assert job.succeeded, job.report()
    assert job.outputs["validate"]["passed"] == "true"
    assert "✅ **PASSED**" in job.summary.read_text()


def test_the_gate_applies_the_policy_of_the_organization(project):
    """A rule the organization raises to an error stops a plan that passed before."""
    assert validate(project).succeeded
    project.set_policy(STRICT_POLICY)
    job = validate(project)
    assert not job.succeeded
    assert "Funding/grant present" in job.summary.read_text()


def test_a_plan_that_fails_the_policy_is_stopped_and_the_summary_says_why(project):
    def drop_licences(plan):
        for dataset in plan["dmp"]["dataset"]:
            for distribution in dataset.get("distribution", []):
                distribution.pop("license", None)
    project.change_plan(drop_licences)
    job = validate(project)
    assert not job.succeeded
    assert job.outputs["validate"]["passed"] == "false"
    summary = job.summary.read_text()
    assert "❌ **FAILED**" in summary
    assert "| Open access has license | R1.1-01M | dataset | ✗ |" in summary
