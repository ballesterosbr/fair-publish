# fair-publish

Policy-enforced FAIR metadata validation and deposit pipeline for Zenodo and Dataverse.

Treats dataset metadata publication as a software release process: a
machine-actionable DMP (RDA maDMP schema) is the versioned source of truth;
a GitHub Actions pipeline validates it against institutional policy and, on
every release, deposits each dataset's metadata on Zenodo or Dataverse as a
draft. A draft is published only while it still says what was deposited.

## How it works

```
Push dmp.json to main  →  fair-validate.yml  →  pass?
                                                    ↓ yes
PI creates GitHub release  →  fair-deposit.yml  →  deposit each dataset as a draft
                                                    →  save zenodo_state.json on branch fair-publish-state
                                                    →  create deposited/<tag> git tag
                                                    ↓ someone looks at the drafts
Run by hand for the release  →  fair-publish.yml  →  publish each draft that still matches the deposit
                                                    →  create published/<tag> git tag
```

Three workflows keep validation, deposit and publication apart:

| Workflow | Trigger | Purpose |
|---|---|---|
| `fair-validate.yml` | push / pull_request to main | Validate maDMP against institutional policy; blocks merge if it fails |
| `fair-deposit.yml` | release published | Deposit each dataset in the DMP as a draft record on the policy's targets; update state; tag |
| `fair-publish.yml` | run by hand, for a release | Publish each draft that still says what was deposited; hold, and report, any that changed; tag |

## Institutional adoption

**Step 1 — Set up the org-level policy (once)**

In your organization's `ORG/.github` repository:

```
.github/
  workflows/
    fair-validate.yml     ← copy from this repo
    fair-deposit.yml      ← copy from this repo
    fair-publish.yml      ← copy from this repo
  policies/
    fair-policy.yml       ← copy and edit example/policy.yml
```

The three workflows read the policy from this repository, at its default
branch, whichever project calls them. They never read it from the project, and
if it is not there the job stops instead of applying the default rules. A
project can pin a version of the policy with `policy_ref` (a branch, tag or
commit), or read it from another repository with `policy_repository`. The
publish workflow reads the policy again, so a change made to it after a deposit
applies before anything becomes public. If the `.github` repository is private,
pass a token that can read it as the `policy_token` secret.

Store the Zenodo personal access token as an organization secret named
`ZENODO_TOKEN`.

If the policy names `dataverse` as a target, store its API token and the
address of the installation, such as `https://demo.dataverse.org`, as
organization secrets too, and pass them to the deposit and publish workflows
as `dataverse_token` and `dataverse_url`. The input `dataverse_alias` names the
collection that receives the datasets, by its alias, and left unset it is the
installation's root collection. For example, in both callers:

```yaml
    with:
      dmp_path: dmp.json
      dataverse_alias: my-lab
    secrets:
      dataverse_token: ${{ secrets.DATAVERSE_TOKEN }}
      dataverse_url: ${{ secrets.DATAVERSE_URL }}
```

The command line reads the same three values from the environment, as
`DATAVERSE_TOKEN`, `DATAVERSE_URL` and `DATAVERSE_ALIAS`.

**Step 2 — Configure each project repository**

Add three workflow files that call the reusable org workflows:

`.github/workflows/validate.yml`
```yaml
on:
  push:
    branches: [main]
    paths: ["dmp.json"]
  pull_request:
    paths: ["dmp.json"]
jobs:
  validate:
    uses: MY-ORG/.github/.github/workflows/fair-validate.yml@v1
    with:
      dmp_path: dmp.json
```

`.github/workflows/deposit.yml`
```yaml
on:
  release:
    types: [published]
permissions:
  contents: write
jobs:
  deposit:
    uses: MY-ORG/.github/.github/workflows/fair-deposit.yml@v1
    with:
      dmp_path: dmp.json
    secrets:
      zenodo_token: ${{ secrets.ZENODO_TOKEN }}
```

`.github/workflows/publish.yml`, run by hand once the drafts of a release have
been looked at (Actions → the workflow → Run workflow):
```yaml
on:
  workflow_dispatch:
    inputs:
      release_tag:
        description: "Release whose drafts to publish, e.g. v1.2.0"
        required: true
permissions:
  contents: write
jobs:
  publish:
    uses: MY-ORG/.github/.github/workflows/fair-publish.yml@v1
    with:
      dmp_path: dmp.json
      release_tag: ${{ inputs.release_tag }}
    secrets:
      zenodo_token: ${{ secrets.ZENODO_TOKEN }}
```

The deposit and publish workflows push a branch and tags to the project, so
their callers grant `contents: write`. A workflow that another one calls cannot
have more permissions than its caller.

Commit `dmp.json` (your RDA maDMP) to the repository root. The first release
creates `zenodo_state.json`, which records the record each dataset received, so
that later releases update it rather than create another. The pipeline keeps it
on a branch of its own, `fair-publish-state`, which holds nothing else: a
release runs on a tag, not on a branch, and `main` is protected (step 3).

The tags `deposited/<tag>` and `published/<tag>` are on that branch's commits,
and their message names the release commit. GitHub does not let a workflow tag
a commit whose workflow files differ from those on `main`, as a release's do
once `main` has changed one of them.

**Step 3 — Configure branch protection (required)**

> **This step is essential.** Without it, a PI can create a release from a
> branch where validation failed or never ran, bypassing the quality gate
> entirely.

In each project repository go to **Settings → Branches → Branch protection
rules** and add a rule for `main`:

- ✅ Require status checks to pass before merging
  - Add status check: `validate / Validate maDMP`. GitHub names the check
    after the job in `validate.yml` above, `validate`, and the job it calls in
    `fair-validate.yml`, `Validate maDMP`.
- ✅ Require branches to be up to date before merging

At organization level, you can enforce this automatically using a GitHub
Organization Ruleset (Settings → Rules → Rulesets) so all new repositories
inherit it without manual configuration.

Leave the `fair-publish-state` branch out of these rules: the deposit workflow
pushes the state files to it.

## CLI usage

Install locally:
```bash
pip install fair-publish
```

Validate before pushing:
```bash
fair-publish validate dmp.json --policy example/policy.yml
```

See the record that would be deposited, without depositing it:
```bash
fair-publish deposit example/dmp.json --policy example/policy.yml --dry-run
```

Simulate a full release cycle against the Zenodo sandbox (needs a token):
```bash
python simulate_release.py --dmp example/dmp.json \
                           --policy example/policy.yml \
                           --release-tag v1.0.0
```

### Trying it without an account

`validate`, `report` and `deposit --dry-run` touch no network and need no token,
so the three of them run on a fresh checkout in about a minute:

```bash
git clone https://github.com/ballesterosbr/fair-publish && cd fair-publish
uv sync
uv run fair-publish validate example/dmp.json --policy example/policy.yml
uv run fair-publish deposit  example/dmp.json --policy example/policy.yml --dry-run
```

`--dry-run` is the one worth reading closely. It prints the metadata each
configured target would receive, which is where a plan's declarations become the
fields of a record. Each deposit is a draft, but once it is published the record
cannot be withdrawn. The mapping is therefore the part of the tool to
review in a pull request rather than discover afterwards.

A few fields of a record do not come from the plan, and the dry-run says so
beside each record, as the deposit does in its summary:

| Target | Field | Where the value comes from |
|---|---|---|
| Zenodo | `upload_type` | `dataset` on every record: the plan's `dataset.type` has no counterpart among Zenodo's upload types |
| Zenodo | `version` | the release tag the deposit is made for (`--release-tag`); without one, no version is sent. The standard defines no version for a dataset |
| Dataverse | `subject` | `Other` on every record: Dataverse requires a subject from its own list, and the plan has no element for it |
| both | a person's affiliation | the policy's `organization.affiliation`, only for a person the plan gives none, and reported each time |

No rule checks any of them. A test derives the first three from the adapters'
own mapping (the fields no element of the plan changes) and fails if one is not
declared, so a field cannot be added to a record without being listed here.

### Publishing the drafts

`deposit` leaves every record as a draft, so that someone can look at it on the
repository before it becomes public. Publishing cannot be undone, and until then
anyone with access to a draft can edit it there. An edit made on the repository
would reach the public record without having passed the policy. `publish` closes
that gap:

```bash
fair-publish publish dmp.json --policy policy.yml --release-tag v1.2.0
```

It validates the plan again and works out what the deposit of that release sent.
Then it reads each draft back from its repository and compares the two, leaving
aside what the repository rewrites by itself (Zenodo, for instance, keeps a
license id in lower case). A draft that still matches is published. One that
differs is held, and the command says what differs. Here a collaborator changed
the license of the example plan's draft on Zenodo:

```
zenodo:
  [held] metabolic-biomarker-cohort-wave1-5: the draft differs from what was deposited
      license: deposited 'cc-by-4.0', the draft has 'cc0-1.0'

Aborting: under atomic admission nothing is published while a draft is held (1 dataset(s)).
```

A dataset held on one target is held on all of them, so the targets publish the
same datasets. Under atomic admission nothing is published while any draft is
held. In the pattern above, the publish workflow runs this command for the
release it is given and writes the same result into its job summary. To change a draft, change the plan and make a new release: its deposit
replaces the metadata of a draft that is not public yet. The command exits
non-zero while anything is held, and `--format json` gives the same result for a
script to read.

Some Dataverse installations finish a publication in the background, as
demo.dataverse.org does. The server accepts the request and releases the dataset
a few seconds later. `publish` reads such a dataset back until it is released,
for up to two minutes, and only then reports it as published. A dataset still
unreleased by then is reported as not published, with the reason, and running
the command again later reports it as already public once it is.

## The rule catalog

A policy selects rules **by name** from this catalog; the names below are what
goes in `rules:`. "Indicators" are those of the [RDA FAIR Data Maturity
Model](https://doi.org/10.15497/rda00050) whose evidence the rule checks; a dash
means no indicator asks for it and the requirement is the organization's own.
"Level" is whether the rule reads the plan once or each dataset separately, which
decides how its verdict aggregates. The report prints both beside each verdict,
for example `⚠ [I3-01M] Funding/grant present (plan)`.

| Rule | Indicators | Level | In default policy |
|---|---|---|---|
| `Creator ORCID present` | I3-01M, I3-03M | dataset | yes |
| `ORCID format valid` | I3-01M | dataset | yes |
| `Title length` | F2-01M | dataset | yes |
| `Description length` | F2-01M, R1-01M | dataset | yes |
| `At least one subject keyword` | F2-01M | dataset | yes |
| `License present` | R1.1-01M | dataset | yes |
| `License recognized (SPDX)` | R1.1-02M | dataset | yes |
| `Access rights stated` | A1-01M | dataset | yes |
| `Distribution present` | A1-01M | dataset | yes |
| `Non-proprietary file formats` | I1-01D | dataset | yes |
| `Funding/grant present` | I3-01M | plan | yes |
| `Open access has license` | R1.1-01M | dataset | yes |
| `Version string present` | — | dataset | **no** — not a standard element |
| `Dataset identifier present` | F3-01M | dataset | **no** — cannot fail on a plan that loads |

Two rules stay out of the default policy. `Version string present` reads an
element the standard does not define, so it cannot pass. `Dataset identifier
present` cannot fail: the standard requires each dataset's identifier and the
loader refuses an empty one, so the rule repeats what loading the plan already
enforces. Both remain selectable, and the loader says so when a policy selects
one. `Non-proprietary file formats` names I1-01D, an indicator of the data
files, and checks the format the plan says the data will have.

`Creator ORCID present` reads each dataset's own creators (`dataset.creator`,
defined since v1.2 of the standard), so the plan's contact no longer stands in
for the people who made a dataset. `ORCID format valid` checks the ORCIDs the
deposited record will carry: the dataset's creators, or the plan's contact and
contributors when the dataset names none, which is who the adapters then credit.
Both accept an ORCID written as an `https://orcid.org/` URL, the form the
standard's examples use.

`Version string present` ships in the catalog but not in the default policy,
and selecting it makes the loader warn: the standard (v1.3, like v1.1 and v1.2)
defines no `dataset.version`, so a plan can carry one only as a non-standard
extension that no conforming consumer is required to read. It is kept
addressable so that a policy naming it gets a warning rather than an "unknown
rule" error.

### What the loader checks about each rule

When a policy is read, every rule it selects, built-in or your own, is run on
six *probe plans* built from the standard ([fair_publish/probes.py](https://github.com/ballesterosbr/fair-publish/blob/main/fair_publish/probes.py)):
two plans, one with only the required elements and one with an identified
contact and a funded project, each with an empty, a good and a bad dataset. The
loader warns when a rule

- passes on none of them, as `Version string present` does;
- fails on none of them, so that its pass carries no information;
- is declared `dataset` but its verdict follows the plan (the same for every
  dataset of a plan, different between plans), or is declared `plan` but its
  verdict differs between the datasets of one plan;
- raises an exception, or returns something other than a verdict.

The probes are evidence, not proof: a rule of yours that needs a value none of
them uses (a keyword from your own list, say) is reported as unable to pass,
and the warning names the element it read so you can tell. Rules that read a
declared document besides the plan are not probed.

It then checks, for each target the policy names, whether what a rule checks
reaches the record ([fair_publish/delivery.py](https://github.com/ballesterosbr/fair-publish/blob/main/fair_publish/delivery.py)). Each
element of the plan is varied on its own: a rule *reads* the element if its
verdict changes, and a target *writes* it if the metadata its adapter would send
changes. A rule that reads an element its target does not write can pass while
the evidence never reaches the deposited record, and the loader says so, naming
the element and any target that does write it. With the default policy that is
the declared file format, which neither adapter sends. It also reports an
element a target writes only on a condition checked at deposit: Zenodo takes a
grant only if its award vocabulary lists it under the number the plan gives,
so the Zenodo adapter looks each grant up first and leaves out, and reports,
one it does not list. A deposit naming such a grant would be rejected whole,
and rewriting the number (an NIH project is listed by budget year, as
`5R01AI133749-05`) would send what the plan does not say. Dataverse receives
every grant, as `grantNumber`.

Requirements outside the catalog go through `extra_rules`; see *Adding custom
rules* below.

## Validation against the RDA standard

`schema-check`, and the first step of `validate`, check the document against the
**normative JSON Schema** of the RDA DMP Common Standard **v1.3**, vendored under
`fair_publish/schemas/` with its provenance recorded beside it. The schema is
applied directly rather than through a library's model, because a library may
diverge from the standard it implements and introspecting one would report that
library's interpretation as a property of the standard. The plan is then loaded
into madmpy's model of the same version, which the rules read.

The two do admit different documents, and where they differ the tool says so:
after loading, any key the model does not define is reported by name. A plan
declaring `dataset.version` is the case to know about: it validates cleanly,
because the schema admits extra keys, and a rule can read it, but only as an
extension the standard does not define.

## Checking against something other than the plan

A plan is not the only place a project's metadata lives. Units, code lists and
terminology bindings are usually produced later, by the systems that collect the
data, and the RDA DMP Common Standard (v1.3) has no element for any of them.

A policy can name the documents its rules read:

```yaml
inputs:
  - name: dictionary
    path: redcap_dictionary.yml     # resolved beside the plan
    required: true                  # false -> rules receive None when absent
```

and a rule states which of them it needs:

```python
class VariableUnitsDeclared:
    name = "Variable units declared"
    reads = ("dictionary",)         # must be declared in the policy, or loading fails

    def __call__(self, dmp, dataset):
        doc = self.inputs["dictionary"]
        ...
```

A rule from `extra_rules` is ordinary Python and could open that file by itself.
Declaring it changes three things: the policy says what the check is run
against, a missing document is a policy error at load time rather than an
exception part-way through a release, and a rule can only read what its own
policy declared.

What this does **not** do is get the evidence into the deposited record. A rule
can establish that every variable declares its units; neither Zenodo nor
Dataverse has a field to put that in. Checking and enforcing are different
things, and satisfying the second condition does not satisfy the third.

Worked example: `example/policy-with-inputs.yml` with
`example/redcap_dictionary.yml` and `example/dictionary_rules.py`.

## Three policy settings worth knowing about

These exist because the plan format cannot express what they cover, and leaving
them implicit meant the tool decided by omission. Full reference in
`fair_publish/policy.py`.

```yaml
admission: atomic          # or per-dataset
organization:
  affiliation: University of Alcala
link_to_plan: false
```

**`admission`** decides what happens when some datasets in a plan pass and
others fail. Under `atomic` (the default) nothing is deposited unless every
dataset passes; under `per-dataset` the passing ones are deposited and the rest
are held back, and the report names which. Both are defensible, they differ in
governance, so the policy states which one it means.

**`organization.affiliation`** is the creator affiliation for a person the plan
gives none. Since v1.2 the standard defines affiliation on every creator,
contact and contributor, and a value in the plan always wins. The policy's value
applies to everyone else, collaborators from other institutions included, so a
plan that credits them should declare their affiliations.

**`link_to_plan`** adds a related-identifier link from each record back to the
plan. It is off by default: switched on for every record, it leaves a populated
related-identifier field with no related resource behind it, which reads as
satisfying a FAIR requirement that nobody declared.

## Running the tests

```bash
uv sync --all-extras --dev
uv run pytest
```

Each of the ten defects found in the first version of the tool has a
regression test, tagged `# DEFECT-n`, and `tests/test_defect_coverage.py` checks
that none is missing.

## The paper's evaluation

[evaluation/](https://github.com/ballesterosbr/fair-publish/tree/main/evaluation) holds the scripts, inputs and results behind the
paper *FAIR metadata as code: enforcing institutional policy from data management
plans before deposit*:
the capability analysis of Table 4, the corpus counts of Table 5, the policy
replay of Table 6, the three plans it replays, and the evidence of the live
deposits. Its [README](https://github.com/ballesterosbr/fair-publish/blob/main/evaluation/README.md) says which script gives each
result, and how to fetch the third-party corpus, which is not distributed here,
by record identifier. The folder is part of this repository and of its archived
releases, but not of the package published on PyPI.

## Assumptions

- **Institutional GitHub repositories.** DMPs are pushed to GitHub repositories
  owned by the institution, not by individual PIs. This ensures the institution
  retains control and prevents accidental state corruption (forking, deletion).

- **External DMP authoring tool.** The maDMP JSON is produced by an external
  tool with a researcher-friendly interface (e.g. ARGOS, DMPTool, or an
  institutional system). This pipeline is the back-end; the authoring front-end
  is out of scope and assumed to exist or be developed separately.

- **Branch protection is configured.** The two-workflow design only prevents
  non-compliant releases if branch protection rules require the validation
  workflow to pass before a release is allowed. See Step 3 above.

- **Metadata only.** Data file upload is out of scope. Zenodo records are
  created with rich validated metadata; data files must be attached separately
  if required.

## Adding custom rules

Implement the `Rule` protocol from `fair_publish.rules` and register it in
your `policy.yml`. A rule declares its `level` (`"dataset"` if its verdict can
differ between the datasets of a plan, `"plan"` if it reads only the plan) and
the `indicators` it checks evidence for, or `()` for a requirement of your own.
The loader refuses a rule that leaves either out, or that names an indicator the
FAIR Data Maturity Model does not define. The `result` helper copies the rule's
name, severity, level and indicators into each verdict:

```python
# biomedical_rules.py, beside the policy file
from fair_publish.rules import RuleResult, result

class SnomedCtKeyword:
    name = "SNOMED CT keyword present"
    severity = "error"
    indicators = ("I2-01M",)   # a term from a controlled vocabulary
    level = "dataset"

    def __call__(self, dmp, dataset) -> RuleResult:
        keywords = getattr(dataset, "keyword", []) or []
        has_snomed = any(k.startswith("http://snomed.info/id/") for k in keywords)
        return result(self, "dataset.keyword", has_snomed,
                      "No SNOMED CT keyword found.")
```

[example/biomedical_rules.py](https://github.com/ballesterosbr/fair-publish/blob/main/example/biomedical_rules.py) has a fuller version,
which also accepts MeSH terms.

```yaml
# fair-policy.yml
extra_rules:
  - module: biomedical_rules.py
    class: SnomedCtKeyword
    severity: error
```

A module given as a file is looked for beside the policy file first, so a
project cannot replace it with a file of the same name. A dotted name, such as
`myorg_rules.biomedical`, is imported instead, and must be installed where the
command runs.
