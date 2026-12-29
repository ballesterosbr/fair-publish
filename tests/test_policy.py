"""
The policy loader, the whole of an organization's configuration.

A policy that loads with a silently wrong meaning is worse than one that
refuses. ``extra_rules`` runs Python named in the policy file, so the loader
fails clearly when the module or class is missing, not part-way through
validation.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from fair_publish.policy import load
from fair_publish.rules import ALL_RULES, DEFAULT_RULES


def write(tmp_path, body: str):
    p = tmp_path / "policy.yml"
    p.write_text(textwrap.dedent(body))
    return p


def test_a_missing_policy_falls_back_to_the_shipped_default(tmp_path):
    cfg = load(tmp_path / "absent.yml")
    assert [r.name for r in cfg.rules] == [r.name for r in DEFAULT_RULES]


def test_an_empty_rule_list_falls_back_rather_than_enforcing_nothing(tmp_path):
    """A policy with no rules would deposit everything unchecked in silence."""
    cfg = load(write(tmp_path, "targets: [zenodo]\n"))
    assert cfg.rules, "an empty policy must not mean an empty rule set"


def test_severity_override(tmp_path):
    cfg = load(write(tmp_path, """
        rules:
          - name: Creator ORCID present
            severity: error
        """))
    assert [(r.name, r.severity) for r in cfg.rules] == [("Creator ORCID present", "error")]


def test_config_reaches_the_rule(tmp_path):
    cfg = load(write(tmp_path, """
        rules:
          - name: Description length
            severity: warning
            config:
              min_chars: 250
        """))
    assert cfg.rules[0].min_chars == 250


@pytest.mark.parametrize("body,needle", [
    ("rules:\n  - severity: error\n", "name"),
    ("rules:\n  - name: Creator ORCID present\n    severity: fatal\n", "severity"),
    ("rules:\n  - name: No Such Rule\n", "No Such Rule"),
    ("admission: whenever\n", "admission"),
    ("rules: [\n", "YAML"),
])
def test_a_bad_policy_says_what_is_wrong(tmp_path, body, needle):
    """Each message must name the offending element, not just report failure."""
    with pytest.raises(ValueError) as exc:
        load(write(tmp_path, body))
    assert needle.lower() in str(exc.value).lower()


def test_a_rule_can_be_selected_even_when_it_is_not_a_default(tmp_path):
    """A rule left out of the default policy, such as 'Version string present',
    can still be selected by name."""
    assert not any(r.name == "Version string present" for r in DEFAULT_RULES)
    assert any(r.name == "Version string present" for r in ALL_RULES)
    cfg = load(write(tmp_path, """
        rules:
          - name: Version string present
            severity: warning
        """))
    assert cfg.rules[0].name == "Version string present"


def test_the_organisational_settings_are_read(tmp_path):
    cfg = load(write(tmp_path, """
        admission: per-dataset
        link_to_plan: true
        organization:
          affiliation: University of Alcala
        rules:
          - name: Creator ORCID present
        """))
    assert cfg.admission == "per-dataset"
    assert cfg.link_to_plan is True
    assert cfg.organization["affiliation"] == "University of Alcala"


def test_the_defaults_are_the_conservative_ones(tmp_path):
    """Left unsaid, admission is atomic and no link is emitted."""
    cfg = load(write(tmp_path, "rules:\n  - name: Creator ORCID present\n"))
    assert cfg.admission == "atomic"
    assert cfg.link_to_plan is False
    assert cfg.organization == {}


def test_an_external_rule_module_that_is_absent_is_reported(tmp_path):
    with pytest.raises(ValueError) as exc:
        load(write(tmp_path, """
            extra_rules:
              - module: no_such_module.py
                class: Whatever
            """))
    assert "no_such_module" in str(exc.value)


def test_an_external_module_without_the_named_class_is_reported(tmp_path):
    (tmp_path / "mod.py").write_text("class Present:\n    pass\n")
    with pytest.raises(ValueError) as exc:
        load(write(tmp_path, """
            extra_rules:
              - module: mod.py
                class: Absent
            """))
    assert "Absent" in str(exc.value)


def test_an_external_rule_is_loaded_relative_to_the_policy_file(tmp_path):
    """An organization ships its module beside its policy, not beside the CWD."""
    (tmp_path / "mod.py").write_text(
        "class MyRule:\n"
        "    name = 'Mine'\n    severity = 'warning'\n    indicators = ('R1-01M',)\n"
        "    level = 'dataset'\n"
        "    def __call__(self, dmp, dataset): ...\n")
    cfg = load(write(tmp_path, """
        extra_rules:
          - module: mod.py
            class: MyRule
            severity: error
        """))
    assert cfg.rules[0].name == "Mine"
    assert cfg.rules[0].severity == "error"


def test_a_rule_module_beside_the_policy_wins_over_one_in_the_project(tmp_path,
                                                                     monkeypatch):
    """A project cannot replace a rule module its organization keeps with the
    policy by adding a file of the same name where the command runs."""
    org, project = tmp_path / "org", tmp_path / "project"
    org.mkdir()
    project.mkdir()
    rule = ("class MyRule:\n"
            "    name = {name!r}\n    severity = 'warning'\n    indicators = ('R1-01M',)\n"
            "    level = 'dataset'\n"
            "    def __call__(self, dmp, dataset): ...\n")
    (org / "mod.py").write_text(rule.format(name="The organization's"))
    (project / "mod.py").write_text(rule.format(name="The project's"))
    monkeypatch.chdir(project)
    cfg = load(write(org, """
        extra_rules:
          - module: mod.py
            class: MyRule
        """))
    assert cfg.rules[0].name == "The organization's"


# ── what an organization's own rule must declare ────────────────────────────
#
# The report prints each verdict's level and indicators. A rule that leaves them
# out would have the report state something nobody declared, so the loader
# refuses it, as it refuses an unknown severity.

def _own_rule(tmp_path, declarations: str, config: str = ""):
    (tmp_path / "org_rules.py").write_text(
        "class Mine:\n"
        "    name = 'Mine'\n"
        "    severity = 'error'\n"
        + declarations +
        "    def __call__(self, dmp, dataset): ...\n")
    return write(tmp_path, ("extra_rules:\n"
                            "  - module: org_rules.py\n"
                            "    class: Mine\n") + config)


@pytest.mark.parametrize("declarations, needle", [
    ("    indicators = ()\n", "level"),
    ("    indicators = ()\n    level = 'project'\n", "level"),
    ("    level = 'dataset'\n", "indicators"),
    ("    level = 'dataset'\n    indicators = 'I2-01M'\n", "tuple"),
    ("    level = 'dataset'\n    indicators = ('I2',)\n", "Maturity Model"),
])
def test_an_own_rule_must_declare_its_level_and_indicators(tmp_path, declarations, needle):
    with pytest.raises(ValueError) as exc:
        load(_own_rule(tmp_path, declarations))
    assert needle in str(exc.value)


def test_an_own_rule_may_name_no_indicator(tmp_path):
    """A requirement of the organization's own, such as a statement about personal data."""
    cfg = load(_own_rule(tmp_path, "    level = 'dataset'\n    indicators = ()\n"))
    assert cfg.rules[0].indicators == ()


def test_a_policy_cannot_restate_what_a_rule_declares(tmp_path):
    """``config`` tunes thresholds. Were it to set the level, the report would
    print the policy's claim about the rule in place of the rule's own: here,
    that one plan's grant is evidence about each of its datasets."""
    with pytest.raises(ValueError) as exc:
        load(write(tmp_path, """
            rules:
              - name: Funding/grant present
                config:
                  level: dataset
            """))
    assert "level" in str(exc.value)


def test_a_misspelled_setting_is_named_rather_than_ignored(tmp_path):
    """Otherwise the default threshold stays in force and nobody is told."""
    with pytest.raises(ValueError) as exc:
        load(write(tmp_path, """
            rules:
              - name: Description length
                config:
                  min_char: 150
            """))
    assert "min_chars" in str(exc.value), "the message must name the setting that exists"


# ---------------------------------------------------------------------------
# The policy schema, applied before anything else in the loader
# ---------------------------------------------------------------------------

def test_the_shipped_examples_conform_to_the_schema():
    """Whatever else changes, the files we hand people must validate."""
    import yaml as _yaml
    from fair_publish.policy import check_policy_document
    for path in ("example/policy.yml", "example/biomedical_policy.yml"):
        check_policy_document(_yaml.safe_load(open(path)), path)


def test_a_misspelled_key_is_named_rather_than_ignored(tmp_path):
    """The failure this prevents is silent: a key nothing reads changes nothing,
    so an organization believes it enforced something it did not."""
    with pytest.raises(ValueError) as exc:
        load(write(tmp_path, """
            admision: per-dataset
            rules:
              - name: Creator ORCID present
            """))
    assert "admision" in str(exc.value)


@pytest.mark.parametrize("body,needle", [
    ("rules:\n  - name: X\n    severity: fatal\n", "severity"),
    ("admission: whenever\nrules:\n  - name: X\n", "admission"),
    ("targets: [figshare]\nrules:\n  - name: X\n", "targets"),
    ("link_to_plan: yes please\nrules:\n  - name: X\n", "link_to_plan"),
    ("organization:\n  budget: 10\nrules:\n  - name: X\n", "organization"),
    ("rules:\n  - severity: error\n", "name"),
    ("extra_rules:\n  - module: m.py\n", "class"),
])
def test_the_schema_names_where_the_policy_is_wrong(tmp_path, body, needle):
    with pytest.raises(ValueError) as exc:
        load(write(tmp_path, body))
    assert needle in str(exc.value), str(exc.value)


def test_every_property_the_schema_allows_is_one_the_loader_reads():
    """A schema that permits a key nothing acts on is worse than none: it tells
    an organization the key is meaningful."""
    from dataclasses import fields as dataclass_fields
    from fair_publish.policy import PolicyConfig, policy_schema
    allowed = set(policy_schema()["properties"])
    read = {f.name for f in dataclass_fields(PolicyConfig)} | {"extra_rules"}
    assert allowed <= read, f"schema allows keys the loader ignores: {allowed - read}"


# ---------------------------------------------------------------------------
# Declared inputs
#
# A rule from extra_rules can open any file in the checkout. A declared input
# differs in three ways: the policy says what the check reads, a missing
# document is a policy error and not an exception mid-release, and a rule sees
# only what was declared for it.
# ---------------------------------------------------------------------------

def _project(tmp_path, dictionary: str | None = "variables:\n  - name: a\n    units: kg\n"):
    (tmp_path / "rules_mod.py").write_text(textwrap.dedent('''
        from fair_publish.rules import result
        class NeedsDictionary:
            name = "Needs dictionary"; severity = "error"; indicators = ("R1-01M",)
            level = "plan"
            reads = ("dictionary",)
            def __call__(self, dmp, dataset):
                doc = (self.inputs or {}).get("dictionary")
                return result(self, "inputs.dictionary", bool(doc), "absent")
        '''))
    if dictionary is not None:
        (tmp_path / "dict.yml").write_text(dictionary)
    return write(tmp_path, """
        inputs:
          - name: dictionary
            path: dict.yml
        extra_rules:
          - module: rules_mod.py
            class: NeedsDictionary
        """)


def test_a_declared_document_reaches_the_rule_that_asked_for_it(tmp_path):
    cfg = load(_project(tmp_path), inputs_root=tmp_path)
    assert cfg.inputs["dictionary"]["variables"][0]["units"] == "kg"
    assert cfg.rules[0].inputs["dictionary"] == cfg.inputs["dictionary"]


def test_a_missing_required_document_is_a_policy_error(tmp_path):
    """Not an exception from inside a rule, halfway through a release."""
    with pytest.raises(ValueError) as exc:
        load(_project(tmp_path, dictionary=None), inputs_root=tmp_path)
    assert "dictionary" in str(exc.value)
    assert "required: false" in str(exc.value), "the message must offer the fix"


def test_an_optional_document_may_be_absent(tmp_path):
    """Projects do not all produce the same artifacts, and a policy covers many."""
    (tmp_path / "rules_mod.py").write_text("")
    cfg = load(write(tmp_path, """
        inputs:
          - name: dictionary
            path: absent.yml
            required: false
        rules:
          - name: Creator ORCID present
        """), inputs_root=tmp_path)
    assert cfg.inputs["dictionary"] is None


def test_a_rule_cannot_read_what_the_policy_did_not_declare(tmp_path):
    """Otherwise the declaration is back in the code, where the policy's reader
    cannot see it, which is the thing this mechanism exists to prevent."""
    (tmp_path / "rules_mod.py").write_text(textwrap.dedent('''
        class Sneaky:
            name = "Sneaky"; severity = "error"; indicators = ()
            level = "plan"
            reads = ("undeclared",)
            def __call__(self, dmp, dataset): ...
        '''))
    with pytest.raises(ValueError) as exc:
        load(write(tmp_path, """
            extra_rules:
              - module: rules_mod.py
                class: Sneaky
            """), inputs_root=tmp_path)
    assert "undeclared" in str(exc.value)


def test_rules_that_declare_nothing_get_nothing(tmp_path):
    """A rule is handed what it asked for, not the whole set."""
    cfg = load(write(tmp_path, "rules:\n  - name: Creator ORCID present\n"),
               inputs_root=tmp_path)
    assert cfg.rules[0].inputs == {}


def test_the_shipped_inputs_example_works(tmp_path):
    """The example we hand people must load and check what it claims to."""
    from fair_publish.validator import validate_file
    report = validate_file(Path("example/dmp.json"),
                           Path("example/policy-with-inputs.yml"))
    names = [r["rule"] for r in report.to_dict()["datasets"][0]["results"]]
    assert "Variable units declared" in names
    assert report.passed


# ── delivery, checked where the policy is written ───────────────────────────
#
# A rule can be reachable and still enforce nothing, because the adapter never
# writes its evidence to the record. This depends on the target, so it is judged
# against what each adapter maps (delivery.py, pinned in test_delivery.py);
# these tests check that the loader reports it.

def _policy(tmp_path, targets: str, rules: str, extra: str = "") -> Path:
    path = tmp_path / "policy.yml"
    path.write_text(f"targets: [{targets}]\nrules:\n{rules}{extra}")
    return path


def test_a_rule_whose_evidence_the_target_does_not_write_is_reported(tmp_path, capsys):
    from fair_publish import policy as policy_mod
    policy_mod._WARNED_UNDELIVERED.clear()
    policy_mod.load(_policy(tmp_path, "zenodo",
                            "  - name: Non-proprietary file formats\n"))
    err = capsys.readouterr().err
    assert "Non-proprietary file formats" in err
    assert "dataset.distribution[].format" in err, "it names the element"
    assert "zenodo adapter does not write" in err


def test_the_warning_names_a_target_that_does_write_it(tmp_path, capsys):
    """Or the reader cannot tell a hopeless requirement from one that is
    deposited to the wrong place."""
    from fair_publish import policy as policy_mod
    policy_mod._WARNED_UNDELIVERED.clear()
    (tmp_path / "org_rules.py").write_text(
        "from fair_publish.rules import result\n"
        "class RelatedWork:\n"
        "    name = 'Related work declared'\n"
        "    severity = 'error'\n"
        "    indicators = ('I3-02M',)\n"
        "    level = 'dataset'\n"
        "    def __call__(self, dmp, dataset):\n"
        "        return result(self, 'dataset.related_identifier',\n"
        "                      bool(getattr(dataset, 'related_identifier', None)))\n")
    policy_mod.load(_policy(tmp_path, "dataverse", "  - name: License present\n",
                            "extra_rules:\n  - module: org_rules.py\n"
                            "    class: RelatedWork\n"))
    err = capsys.readouterr().err
    assert "dataset.related_identifier" in err
    assert "The zenodo adapter writes it." in err


def test_no_warning_when_the_target_writes_the_evidence(tmp_path, capsys):
    from fair_publish import policy as policy_mod
    policy_mod._WARNED_UNDELIVERED.clear()
    policy_mod.load(_policy(tmp_path, "zenodo, dataverse",
                            "  - name: At least one subject keyword\n"
                            "  - name: License present\n"))
    assert "does not write" not in capsys.readouterr().err
