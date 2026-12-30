"""
The command line, which is what continuous integration runs.

A workflow step gates on exit codes, so a command that prints a failure and
exits zero does not stop a release. Each test asserts the code, not just the
message. Deposits use a stub adapter, since what this layer decides is that
nothing reaches an adapter when validation failed, and that a partial failure
reaches the disk before the process exits.
"""

from __future__ import annotations

import json
import textwrap

import pytest
from click.testing import CliRunner

from fair_publish.adapters import DraftCheck
from fair_publish.cli import cli

EXAMPLE = "example/dmp.json"
POLICY = "example/policy.yml"


@pytest.fixture
def runner():
    return CliRunner()


def _plan(tmp_path, mutate=None):
    doc = json.loads(open(EXAMPLE).read())
    if mutate:
        mutate(doc["dmp"])
    p = tmp_path / "dmp.json"
    p.write_text(json.dumps(doc))
    return str(p)


# ---------------------------------------------------------------------------
# --policy
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("command", ["validate", "report", "deposit", "publish"])
def test_a_policy_file_that_does_not_exist_is_refused(runner, tmp_path, command):
    """A mistyped path is an error, not a policy-free run under the default rules."""
    result = runner.invoke(cli, [command, _plan(tmp_path),
                                 "--policy", str(tmp_path / "no-such-policy.yml")])
    assert result.exit_code == 2
    assert "no-such-policy.yml" in result.output


def test_without_a_policy_the_default_rules_apply_and_the_command_says_so(
        runner, tmp_path, monkeypatch):
    plan = _plan(tmp_path)
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(cli, ["validate", plan])
    assert "No --policy given and no policy.yml here: the default rules apply." \
        in result.output


# ---------------------------------------------------------------------------
# schema-check
# ---------------------------------------------------------------------------

def test_schema_check_passes_a_conforming_plan(runner, tmp_path):
    result = runner.invoke(cli, ["schema-check", _plan(tmp_path)])
    assert result.exit_code == 0


def test_schema_check_fails_a_non_conforming_plan(runner, tmp_path):
    """Exit 1, not a printed complaint: a CI step reads the code."""
    path = _plan(tmp_path, lambda d: [dist.pop("data_access", None)
                                      for ds in d["dataset"]
                                      for dist in ds["distribution"]])
    result = runner.invoke(cli, ["schema-check", path])
    assert result.exit_code == 1
    assert "data_access" in result.output


# ---------------------------------------------------------------------------
# validate and report
# ---------------------------------------------------------------------------

def test_validate_passes_the_shipped_example(runner, tmp_path):
    result = runner.invoke(cli, ["validate", _plan(tmp_path), "--policy", POLICY])
    assert result.exit_code == 0
    assert "PASSED" in result.output


def test_validate_fails_on_an_error_severity_rule(runner, tmp_path):
    """An open distribution with no license must stop the release."""
    path = _plan(tmp_path, lambda d: [dist.update(license=[])
                                      for ds in d["dataset"]
                                      for dist in ds["distribution"]])
    result = runner.invoke(cli, ["validate", path, "--policy", POLICY])
    assert result.exit_code == 1
    assert "FAILED" in result.output


def test_report_emits_parseable_json(runner, tmp_path):
    """The JSON form is what a workflow step summarises, so it must parse."""
    result = runner.invoke(cli, ["report", _plan(tmp_path),
                                 "--policy", POLICY, "--format", "json"])
    payload = json.loads(result.stdout)
    assert payload["admission"] == "atomic"
    assert isinstance(payload["datasets"], list)
    assert {"rule", "passed", "severity", "indicators", "level"} <= set(
        payload["datasets"][0]["results"][0])


def test_report_records_the_admission_mode_it_used(runner, tmp_path):
    policy = tmp_path / "p.yml"
    policy.write_text(textwrap.dedent("""
        admission: per-dataset
        rules:
          - name: Creator ORCID present
        """))
    result = runner.invoke(cli, ["report", _plan(tmp_path),
                                 "--policy", str(policy), "--format", "json"])
    assert json.loads(result.stdout)["admission"] == "per-dataset"


def test_a_broken_policy_does_not_pass_silently(runner, tmp_path):
    """A policy the loader cannot read must not degrade into checking nothing."""
    policy = tmp_path / "p.yml"
    policy.write_text("rules:\n  - name: No Such Rule\n")
    result = runner.invoke(cli, ["validate", _plan(tmp_path), "--policy", str(policy)])
    assert result.exit_code != 0


def test_help_lists_every_command(runner):
    out = runner.invoke(cli, ["--help"]).output
    for command in ("schema-check", "validate", "report", "deposit", "publish"):
        assert command in out


# ---------------------------------------------------------------------------
# publish — the network is stood in for, the state file is real
# ---------------------------------------------------------------------------

class _StubAdapter:
    """An adapter that reports what it was handed, and can be told to fail."""

    def __init__(self, result=None, error=None, refused=None):
        self.result, self.error = result, error
        self.refused = refused or {}
        self.seen = None

    def refusals(self, dmp, *, only_datasets=None):
        return {k: v for k, v in self.refused.items()
                if only_datasets is None or k in only_datasets}

    def deposit_dmp(self, dmp, state, version_tag, policy_version="unversioned",
                    **kw):
        self.seen = dict(version_tag=version_tag, policy_version=policy_version,
                         state=state, **kw)
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def stub_target(monkeypatch):
    """Install a stub in place of whatever adapter the policy names."""
    import fair_publish.adapters as adapters

    def install(adapter):
        monkeypatch.setattr(adapters, "build_adapter",
                            lambda target, *, sandbox=False: adapter)
        return adapter
    return install


def test_deposit_writes_the_state_file_the_adapter_returns(runner, tmp_path, stub_target):
    entry = {"record_id": "999", "policy_version": "1.0", "plan_version": "v1.2.0"}
    stub_target(_StubAdapter(result={"ds-1": entry}))

    result = runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", POLICY,
                                 "--release-tag", "v1.2.0", "--sandbox"])
    assert result.exit_code == 0
    assert json.loads((tmp_path / "zenodo_state.json").read_text()) == {"ds-1": entry}


def test_the_deposit_says_what_the_records_carry_from_outside_the_plan(
        runner, tmp_path, stub_target):
    """The release tag Zenodo receives as the version is declared as injected,
    and without a tag no version is sent."""
    key = "metabolic-biomarker-cohort-wave1-5"
    entry = {"record_id": "999", "policy_version": "1.0", "plan_version": "v1.2.0"}
    adapter = stub_target(_StubAdapter(result={key: entry}))

    result = runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", POLICY,
                                 "--release-tag", "v1.2.0", "--sandbox"])
    notes = [line for line in result.stdout.splitlines()
             if line.startswith("  [not from the plan]")]
    assert [n.split()[4] for n in notes] == ["upload_type", "version"], notes
    assert "version 'v1.2.0' does not come from the plan" in result.stdout

    (tmp_path / "zenodo_state.json").unlink()
    result = runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", POLICY,
                                 "--sandbox", "--format", "json"])
    assert adapter.seen["version_tag"] == ""
    injected = json.loads(result.stdout)["targets"]["zenodo"]["injected"]
    assert [n.split()[0] for n in injected] == ["upload_type"]


def test_deposit_saves_what_survived_a_partial_failure(runner, tmp_path, stub_target):
    """The records already created must be on disk before the process exits.

    Without this the next run does not recognize them and deposits a second
    copy, and neither copy can be withdrawn.
    """
    from fair_publish.adapters import PublishError
    done = {"ds-1": {"record_id": "111", "policy_version": "1.0",
                     "plan_version": "v1.0.0"}}
    stub_target(_StubAdapter(error=PublishError("connection reset", done)))

    result = runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", POLICY,
                                 "--sandbox"])
    assert result.exit_code == 1
    assert json.loads((tmp_path / "zenodo_state.json").read_text()) == done


def test_deposit_refuses_a_plan_that_fails_policy(runner, tmp_path, stub_target):
    """Nothing may be deposited when validation fails — that is the whole point."""
    adapter = stub_target(_StubAdapter(result={}))
    path = _plan(tmp_path, lambda d: [dist.update(license=[])
                                      for ds in d["dataset"]
                                      for dist in ds["distribution"]])
    result = runner.invoke(cli, ["deposit", path, "--policy", POLICY, "--sandbox"])
    assert result.exit_code == 1
    assert adapter.seen is None, "the adapter must not be reached at all"
    assert not (tmp_path / "zenodo_state.json").exists()


def test_a_dataset_a_target_refuses_stops_an_atomic_release(runner, tmp_path, stub_target):
    """Fail closed before any deposit: under atomic admission, nothing at all."""
    adapter = stub_target(_StubAdapter(result={}, refused={
        "metabolic-biomarker-cohort-wave1-5": "the installation does not list its licence"}))
    result = runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", POLICY,
                                 "--sandbox"])
    assert result.exit_code == 1
    assert "Aborting" in result.output
    assert adapter.seen is None, "no deposit is attempted"


def test_a_dataset_a_target_refuses_is_held_back_per_dataset(runner, tmp_path, stub_target):
    """Under per-dataset admission the refused dataset stays out, everywhere."""
    policy = tmp_path / "p.yml"
    policy.write_text("admission: per-dataset\nrules:\n  - name: License present\n")
    adapter = stub_target(_StubAdapter(result={}, refused={
        "metabolic-biomarker-cohort-wave1-5": "the installation does not list its licence"}))
    result = runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", str(policy),
                                 "--sandbox"])
    assert result.exit_code == 0, result.output
    assert "Holding back 1 dataset" in result.output
    assert "metabolic-biomarker-cohort-wave1-5" not in adapter.seen["only_datasets"]


def test_deposit_passes_the_policy_settings_through(runner, tmp_path, stub_target):
    """Affiliation and admission live in the policy; the adapter cannot guess them."""
    policy = tmp_path / "p.yml"
    policy.write_text(textwrap.dedent("""
        version: "7.0"
        admission: per-dataset
        organization:
          affiliation: University of Alcala
        rules:
          - name: Creator ORCID present
        """))
    adapter = stub_target(_StubAdapter(result={}))

    runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", str(policy),
                        "--sandbox"])
    assert adapter.seen["policy_version"] == "7.0"
    assert adapter.seen["organization"]["affiliation"] == "University of Alcala"
    assert adapter.seen["only_datasets"] is not None, "per-dataset admission filters"


def test_deposit_json_output_is_parseable(runner, tmp_path, stub_target):
    """A workflow step reads this to summarize the release."""
    key = "metabolic-biomarker-cohort-wave1-5"
    entry = {"record_id": "999", "policy_version": "1.0", "plan_version": "v1.0.0"}
    stub_target(_StubAdapter(result={key: entry}))
    result = runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", POLICY,
                                 "--sandbox", "--format", "json"])
    payload = json.loads(result.stdout)
    assert payload["targets"]["zenodo"]["drafts"] == {key: entry}
    assert payload["targets"]["zenodo"]["new"] == {key: entry}


def _two_datasets(failing):
    """The example plan with a second dataset, ``failing``, that has no license."""
    def mutate(d):
        second = json.loads(json.dumps(d["dataset"][0]))
        second["dataset_id"]["identifier"] = failing
        for dist in second["distribution"]:
            dist["license"] = []
        d["dataset"].append(second)
    return mutate


def test_the_summary_names_only_what_this_release_deposited(runner, tmp_path, stub_target):
    """The state file keeps every record ever made; the summary is about this run.

    A dataset an earlier release deposited and this one holds back keeps its
    entry in the state file. It was not deposited again, and listing it as a
    draft would tell the PI that a dataset which failed policy went out.
    """
    sent, held = "metabolic-biomarker-cohort-wave1-5", "wave2-no-licence"
    old = {"record_id": "111", "policy_version": "1.0", "plan_version": "v1.0.0"}
    new = {"record_id": "222", "policy_version": "1.0", "plan_version": "v1.1.0"}
    (tmp_path / "zenodo_state.json").write_text(json.dumps({held: old}))
    policy = tmp_path / "p.yml"
    policy.write_text("admission: per-dataset\nrules:\n  - name: License present\n")
    # What an adapter returns: the state it was given, plus what it deposited.
    adapter = stub_target(_StubAdapter(result={held: old, sent: new}))
    plan = _plan(tmp_path, _two_datasets(held))

    result = runner.invoke(cli, ["deposit", plan, "--policy", str(policy),
                                 "--release-tag", "v1.1.0", "--sandbox",
                                 "--format", "json"])
    assert result.exit_code == 0, result.output
    assert adapter.seen["only_datasets"] == {sent}
    summary = json.loads(result.stdout)["targets"]["zenodo"]
    assert {k: summary[k] for k in ("drafts", "new", "updated")} == {
        "drafts": {sent: new}, "new": {sent: new}, "updated": {}}
    assert json.loads((tmp_path / "zenodo_state.json").read_text()) == {
        held: old, sent: new}, "the state file still keeps both records"

    result = runner.invoke(cli, ["deposit", plan, "--policy", str(policy),
                                 "--release-tag", "v1.1.0", "--sandbox"])
    listed = [line for line in result.stdout.splitlines()
              if line.startswith(("  [new draft]", "  [draft updated]"))]
    assert "Deposited 1 dataset(s) to zenodo as drafts." in result.stdout
    assert len(listed) == 1 and sent in listed[0]


def test_atomic_admission_passes_no_dataset_filter(runner, tmp_path, stub_target):
    """Under atomic admission the release already passed, so nothing is held back."""
    adapter = stub_target(_StubAdapter(result={}))
    runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", POLICY, "--sandbox"])
    assert adapter.seen["only_datasets"] is None


# ---------------------------------------------------------------------------
# publish --dry-run: the path a reviewer takes before trusting the tool
# ---------------------------------------------------------------------------

def test_dry_run_needs_no_token_and_deposits_nothing(runner, tmp_path,
                                                     monkeypatch, stub_target):
    """No credentials, no adapter, no state file, exit 0, so that an evaluator
    can run it against a repository of permanent records without consequences."""
    monkeypatch.delenv("ZENODO_TOKEN", raising=False)
    adapter = stub_target(_StubAdapter(result={}))
    result = runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", POLICY,
                                 "--dry-run"])
    assert result.exit_code == 0
    assert adapter.seen is None, "no adapter may be built for a dry run"
    assert not (tmp_path / "zenodo_state.json").exists()


def test_dry_run_prints_the_record_that_would_be_deposited(runner, tmp_path):
    result = runner.invoke(cli, ["deposit", _plan(tmp_path), "--policy", POLICY,
                                 "--dry-run", "--format", "json"])
    payload = json.loads(result.stdout)
    assert payload["dry_run"] is True
    record = payload["records"][0]
    assert record["target"] == "zenodo"
    assert record["metadata"]["upload_type"] == "dataset"
    assert record["metadata"]["access_right"], "access right is what fails closed"


def test_dry_run_still_refuses_a_plan_that_fails_policy(runner, tmp_path):
    """Previewing must not become a way to see output for a blocked release."""
    path = _plan(tmp_path, lambda d: [dist.update(license=[])
                                      for ds in d["dataset"]
                                      for dist in ds["distribution"]])
    result = runner.invoke(cli, ["deposit", path, "--policy", POLICY, "--dry-run"])
    assert result.exit_code == 1


def test_dry_run_honours_per_dataset_admission(runner, tmp_path):
    """A held-back dataset must not appear in the preview either. In the
    multi-dataset example the third dataset has no keywords and a 29-character
    description, so it fails a rule the other two pass."""
    doc = json.loads(open("example/dmp_multi.json").read())
    plan = tmp_path / "dmp.json"
    plan.write_text(json.dumps(doc))
    policy = tmp_path / "p.yml"
    policy.write_text(textwrap.dedent("""
        admission: per-dataset
        rules:
          - name: At least one subject keyword
            severity: error
        """))
    result = runner.invoke(cli, ["deposit", str(plan), "--policy", str(policy),
                                 "--dry-run", "--format", "json"])
    assert result.exit_code == 0
    previewed = {r["dataset_id"] for r in json.loads(result.stdout)["records"]}
    assert "metabolic-analysis-code" not in previewed, "no keywords, so held back"
    assert len(previewed) == 2, previewed


# ---------------------------------------------------------------------------
# Configuration errors, reported the way a workflow step can act on
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("command", ["validate", "report", "deposit", "publish"])
def test_a_broken_policy_is_reported_without_a_traceback(runner, tmp_path, command):
    """Exit 2 and a message naming the file, not a traceback: whoever reads this
    log wrote the policy, and the tool's frames tell them nothing."""
    policy = tmp_path / "p.yml"
    policy.write_text("admision: per-dataset\nrules:\n  - name: Creator ORCID present\n")
    result = runner.invoke(cli, [command, _plan(tmp_path), "--policy", str(policy)])
    assert result.exit_code == 2
    assert "Traceback" not in result.output
    assert "admision" in result.output, "the message must name the offending key"


@pytest.mark.parametrize("command", ["deposit", "publish"])
def test_a_missing_token_is_reported_without_a_traceback(runner, tmp_path, monkeypatch,
                                                         command):
    """The workflows do not require zenodo_token, since a policy may name
    Dataverse alone, so the command is where a missing one is reported."""
    monkeypatch.delenv("ZENODO_TOKEN", raising=False)
    result = runner.invoke(cli, [command, _plan(tmp_path), "--policy", POLICY, "--sandbox"])
    assert result.exit_code == 2, result.exception
    assert "ZENODO_TOKEN environment variable is not set." in result.output


def test_dry_run_says_a_grant_is_checked_at_deposit(runner, tmp_path):
    """Previewing makes no request, so it cannot ask Zenodo's award vocabulary;
    it shows the grant and says it is checked, rather than promise it."""
    def funded(d):
        d["project"] = [{"title": "A project", "funding": [{
            "funder_id": {"identifier": "10.13039/100000002", "type": "fundref"},
            "grant_id": {"identifier": "5R01AI133749", "type": "other"},
            "funding_status": "granted"}]}]
    result = runner.invoke(cli, ["deposit", _plan(tmp_path, funded), "--policy", POLICY,
                                 "--dry-run"])
    assert result.exit_code == 0, result.output
    assert '"id": "10.13039/100000002::5R01AI133749"' in result.stdout
    assert "Note: Zenodo takes a grant only if its award vocabulary lists it" in result.stdout


# ---------------------------------------------------------------------------
# publish — every draft is read back and compared before any is made public
# ---------------------------------------------------------------------------

KEY = "metabolic-biomarker-cohort-wave1-5"


class _DraftStub(_StubAdapter):
    """A target whose drafts compare as the test says, recording what it publishes."""

    def __init__(self, *checks: DraftCheck, refused=None):
        super().__init__(refused=refused)
        self.checks = list(checks)
        self.published: list[str] = []

    def check_drafts(self, dmp, state, version_tag, **kw):
        self.seen = dict(version_tag=version_tag, state=state, **kw)
        only = kw.get("only_datasets")
        return [c for c in self.checks if only is None or c.key in only]

    def publish_draft(self, record):
        self.published.append(record)
        return f"10.5072/zenodo.{record}"


def _second_dataset(d):
    second = json.loads(json.dumps(d["dataset"][0]))
    second["dataset_id"]["identifier"] = "second"
    d["dataset"].append(second)


def _publish(runner, plan, policy=POLICY, *extra):
    return runner.invoke(cli, ["publish", plan, "--policy", str(policy),
                               "--release-tag", "v1.0.0", "--sandbox", *extra])


def test_publish_publishes_a_draft_that_still_matches(runner, tmp_path, stub_target):
    target = stub_target(_DraftStub(DraftCheck(KEY, "999", "matches")))
    result = _publish(runner, _plan(tmp_path))
    assert result.exit_code == 0, result.output
    assert target.published == ["999"]
    assert target.seen["version_tag"] == "v1.0.0"
    assert f"[published] {KEY} → 10.5072/zenodo.999" in result.stdout


def test_publish_holds_a_draft_edited_by_hand_and_says_what_changed(runner, tmp_path,
                                                                     stub_target):
    """An edit made in the repository would reach the public record without
    passing the check, and publishing cannot be undone."""
    target = stub_target(_DraftStub(DraftCheck(
        KEY, "999", "differs", ["license: deposited 'cc-by-4.0', the draft has none"])))
    result = _publish(runner, _plan(tmp_path))
    assert result.exit_code == 1
    assert target.published == []
    assert "the draft differs from what was deposited" in result.stdout
    assert "license: deposited 'cc-by-4.0', the draft has none" in result.stdout


def test_under_atomic_admission_one_held_draft_holds_them_all(runner, tmp_path,
                                                              stub_target):
    target = stub_target(_DraftStub(DraftCheck(KEY, "1", "matches"),
                                    DraftCheck("second", "2", "differs", ["title: ..."])))
    result = _publish(runner, _plan(tmp_path, _second_dataset))
    assert result.exit_code == 1
    assert target.published == []
    assert "under atomic admission nothing is published" in result.output


def test_under_per_dataset_admission_the_matching_drafts_are_published(runner, tmp_path,
                                                                       stub_target):
    policy = tmp_path / "p.yml"
    policy.write_text("admission: per-dataset\nrules:\n  - name: License present\n")
    target = stub_target(_DraftStub(DraftCheck(KEY, "1", "matches"),
                                    DraftCheck("second", "2", "missing", [])))
    result = _publish(runner, _plan(tmp_path, _second_dataset), policy)
    assert result.exit_code == 1, "a held draft still needs someone to look"
    assert target.published == ["1"]
    assert "[held] second: no draft of it was deposited from this release" in result.stdout


def test_a_dataset_held_on_one_target_is_published_on_none(runner, tmp_path, monkeypatch):
    """So that the targets publish the same datasets, as they receive the same."""
    import fair_publish.adapters as adapters
    stubs = {"zenodo": _DraftStub(DraftCheck(KEY, "1", "matches")),
             "dataverse": _DraftStub(DraftCheck(KEY, "doi:10.5072/X", "differs",
                                                ["keyword: deposited [...], the draft has none"]))}
    monkeypatch.setattr(adapters, "build_adapter", lambda target, *, sandbox=False: stubs[target])
    policy = tmp_path / "p.yml"
    policy.write_text("admission: per-dataset\ntargets: [zenodo, dataverse]\n"
                      "rules:\n  - name: License present\n")
    result = _publish(runner, _plan(tmp_path), policy)
    assert result.exit_code == 1
    assert stubs["zenodo"].published == [] and stubs["dataverse"].published == []
    assert "matches here, held because dataverse: the draft differs" in result.stdout


def test_publish_refuses_a_plan_that_no_longer_passes(runner, tmp_path, stub_target):
    target = stub_target(_DraftStub(DraftCheck(KEY, "999", "matches")))
    path = _plan(tmp_path, lambda d: [dist.update(license=[])
                                      for ds in d["dataset"]
                                      for dist in ds["distribution"]])
    result = _publish(runner, path)
    assert result.exit_code == 1
    assert target.seen is None and target.published == []


def test_publish_looks_only_for_the_drafts_deposit_made(runner, tmp_path, stub_target):
    """deposit held back a dataset a target refused, so it has no draft; publish
    holds it back too instead of reporting its draft missing."""
    policy = tmp_path / "p.yml"
    policy.write_text("admission: per-dataset\nrules:\n  - name: License present\n")
    target = stub_target(_DraftStub(DraftCheck(KEY, "1", "matches"),
                                    DraftCheck("second", "", "missing", []),
                                    refused={"second": "the installation does not "
                                                       "list its licence"}))
    result = _publish(runner, _plan(tmp_path, _second_dataset), policy)
    assert result.exit_code == 0, result.output
    assert "second" not in target.seen["only_datasets"]
    assert target.published == ["1"]
    assert "Holding back 1 dataset" in result.output


def test_under_atomic_admission_a_refused_dataset_means_nothing_to_publish(
        runner, tmp_path, stub_target):
    target = stub_target(_DraftStub(DraftCheck(KEY, "1", "matches"),
                                    refused={KEY: "the installation does not list "
                                                  "its licence"}))
    result = _publish(runner, _plan(tmp_path))
    assert result.exit_code == 1
    assert "nothing was deposited, so nothing is published" in result.output
    assert target.seen is None and target.published == []


def test_publish_json_output_is_parseable(runner, tmp_path, stub_target):
    stub_target(_DraftStub(DraftCheck(KEY, "999", "matches")))
    result = _publish(runner, _plan(tmp_path), POLICY, "--format", "json")
    payload = json.loads(result.stdout)
    assert payload["published"] == {"zenodo": {KEY: "10.5072/zenodo.999"}}
    assert payload["held"] == {} and payload["stopped"] is False
