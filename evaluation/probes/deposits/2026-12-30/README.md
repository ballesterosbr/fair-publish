# The publication on Dataverse of 30 December 2026

*Made with the depositor's token for demo.dataverse.org. No token is in any file
here, and responses are saved without the account fields (`owner`, `owners`,
`owned_by`).*

## What was done

The synthetic plan of the end-to-end test of the workflows was deposited on
demo.dataverse.org and then published there. It is
[dmp.json](dmp.json), the plan of
<https://github.com/ballesterosbr/fair-publish-e2e>, whose only person is Josiah
Carberry, the fictitious researcher of ORCID's examples. The run took four steps
of [record_deposits.py](../../../record_deposits.py), each with its own folder:

1. [1-deposit/](1-deposit/): `fair-publish deposit`, for the release tag `v1.0.0`.
   It created two drafts, `doi:10.70122/FK2/QIAJC4` (series A, CC BY 4.0) and
   `doi:10.70122/FK2/CYER5F` (series B, CC0 1.0).
2. [2-readback/](2-readback/): `--check`, the readback `fair-publish publish`
   makes before publishing. Both drafts match what was sent.
3. [3-publish/](3-publish/): `--publish`, which runs `fair-publish publish`. It
   read both drafts again, found both unchanged and asked Dataverse to publish
   each as a major version.
4. [4-readback/](4-readback/): `--check` again, about five minutes later. Both
   datasets read as published.

[policy.yml](policy.yml) is the policy the workflows of the test repository read
from <https://github.com/ballesterosbr/.github>, with two changes, its version
(`e2e-dv-1`) and its target (`dataverse`). Its opening comment is the
original's. The test repository deposits in the Zenodo sandbox, and Dataverse has
no sandbox, so this publication was made from the command line.

The commands, from `evaluation/`:

```bash
export DATAVERSE_URL=https://demo.dataverse.org DATAVERSE_ALIAS=<collection>
D=probes/deposits/2026-12-30
uv run --project .. python record_deposits.py --policy $D/policy.yml \
    --release-tag v1.0.0 --token-file <token file> --out $D/1-deposit $D/dmp.json
```

and the same with `--check --out $D/2-readback`, `--publish --out $D/3-publish`
and `--check --out $D/4-readback` in place of `--out $D/1-deposit`.

Versions:

- fair-publish as it stood at commit `dffc2e6` of
  <https://github.com/ballesterosbr/fair-publish>;
- `madmpy` 0.3.0;
- Dataverse 6.13.1.

## What each folder holds

- `dmp.http.json`, `dmp.check.http.json` and `dmp.publish.http.json`: every
  request of the step, with the method, the URL, the status, the JSON sent and
  the JSON received.
- `dmp.stdout.json` and `dmp.publish.stdout.json`: the tool's result, in JSON.
- `dmp.stderr.txt` and `dmp.publish.stderr.txt`: the notices, one per draft
  created.
- `dmp.check.json`: the verdict of each readback.

[1-deposit/dataverse_state.json](1-deposit/dataverse_state.json) is the state
file the deposit wrote beside the plan, with the persistent identifier of each
dataset. The readbacks and the publication read it there. It is kept only in
`1-deposit/`, as for the deposits of 16 December, since a deposit made from this
folder with another account would otherwise try to update these datasets. To
run the readback again, copy it beside the plan.

## Result

- **Deposit:** 3 requests, the list of licenses the installation accepts and one
  POST per dataset, both `201`.
- **Readback:** both drafts `matches`. As on 16 December, Dataverse added the
  license's name and `fileAccessRequest: true`, which the comparison leaves
  aside (see [the deposits of 16 December](../2026-12-16/)).
- **Publication:** 5 requests, the license list, a read of each draft and one
  POST `:publish` per dataset. Dataverse answered each POST with `202` and
  `WORKFLOW_IN_PROGRESS`. It accepts the publication and finishes it in the
  background.
- **The datasets were released** at 11:26:56 and 11:26:57 UTC, about 8 seconds
  after each request. Both read as `RELEASED`, version 1.0, and their pages open
  without an account:
  - <https://demo.dataverse.org/dataset.xhtml?persistentId=doi:10.70122/FK2/QIAJC4>
  - <https://demo.dataverse.org/dataset.xhtml?persistentId=doi:10.70122/FK2/CYER5F>
- **The tool reported both as published on the `202`**, before Dataverse had
  finished. Here both were released. Had the background step failed, they would
  have stayed drafts while the report, and the summary of the publication
  workflow, listed them as public. Release 0.1.0 waits instead. After a `202` it
  reads the dataset back until it is released, for up to two minutes, and only
  then reports it as published. Its tests answer with the form of the `202`
  recorded here.

## What this does not show

- The records carry metadata only. No file was uploaded.
- The publication was made from the command line. The path from the workflows
  to Dataverse, with their `dataverse_alias` input, is covered by tests only.
- The demonstration server is cleared from time to time, and its identifiers
  (`10.70122/FK2/…`) do not resolve at doi.org. That is why the responses are
  kept here.
