# The deposits of 16 December 2026

*Made with the depositor's tokens for the Zenodo sandbox and for
demo.dataverse.org. No token is in any file here, and responses are saved
without the account fields (`owner`, `owners`, `owned_by`).*

## What was done

The 57 datasets of the three reconstructed plans (`evaluation/plans/`) were
deposited under policy I1 (`policies/I1_permissive.yml`) with the release tag
`v1.0.0`:

- **Zenodo:** in the sandbox, in [zenodo/](zenodo/).
- **Dataverse:** in demo.dataverse.org, in an unpublished collection of the
  depositor's, in [dataverse/](dataverse/). The policy is
  `policies/live_dataverse.yml`: the rules of I1 with Dataverse as the target.

Versions:

- fair-publish as it stood just before release 0.1.0. Release 0.1.0 sends the
  same metadata: its dry-run gives, dataset by dataset, the bodies recorded here
  for all 57 datasets in Dataverse and for 45 in Zenodo. The other 12, those of
  the NIH plan, differ only in the grant: the deposit asked Zenodo for it, got
  `404` and left it out (see below), while a dry-run asks nothing. The second
  Dataverse readback used the corrected comparison described below, which is
  part of 0.1.0;
- `madmpy` 0.3.0;
- the plans exactly as they are in `plans/`, with the principal investigator as
  the creator of each dataset.

The command was `fair-publish deposit`, the one a release's workflow runs,
launched by [record_deposits.py](../../../record_deposits.py). The script records
every request made to the repository and the response to it.

## What each folder holds

For each plan (`<code>`):

- `<code>.http.json`: every request of the deposit, with the method, the URL, the
  status, the JSON sent and the JSON received. A file upload is recorded by its
  size.
- `<code>.stdout.json`: the tool's summary, in JSON. It includes the drafts and
  what does not come from the plan (`injected`).
- `<code>.stderr.txt`: the notices, one per draft created, and the one for the
  grant that is not sent.
- `<code>.check.json` and `<code>.check.http.json`: the readback of each draft
  and its comparison with what was sent, the same comparison that
  `fair-publish publish` makes before publishing. Nothing was published.

`zenodo_state.json` and `dataverse_state.json` are the state files the tool
wrote: the record of each dataset (`record_id` in Zenodo, `persistent_id` in
Dataverse).

`dataverse/second_readback/` holds the second Dataverse readback, made with the
corrected comparison.

## Result in Zenodo

- **57 drafts, 0 errors.** Ids 663134 to 663250. None is published.
- **All 57 match what was sent:** `check.json` gives `matches` for every one.
- **What Zenodo stores**, for example in 663134 (European Commission):
  - creator `Hens, Niel`, with ORCID `0000-0003-1881-0637` and affiliation
    `Hasselt University`;
  - license `cc-by-4.0`, access `open`, the five keywords of the plan;
  - grant `10.13039/501100000780::101003688`;
  - `version` `v1.0.0`, which does not come from the plan. The tool declares it.
  - Zenodo adds the DOI it reserves (`10.5281/zenodo.663134`) and the
    publication date (`2026-12-16`) on its own account.
- **The NIH grant is not sent.** The notice is in `5R01AI133749.stderr.txt`:
  Zenodo's vocabulary lists only `5R01AI133749-02` to `-05`. The grants of the
  European Commission and the SNSF are sent (see
  [the grants probe](../../zenodo_grants/2026-12-15/)).
- **Requests:** 178 in the deposit and 64 in the readback.

## Result in Dataverse

- **57 drafts, 0 errors.** From `doi:10.70122/FK2/018DNW` to
  `doi:10.70122/FK2/ZJWNDQ` (the demonstration server does not number them in
  sequence). None is published, and neither is the collection.
- **Requests:** 60 in the deposit (one read of the licenses the installation
  accepts per plan, and one POST per dataset, all `201`) and 60 in each readback.
- **What Dataverse stores**, for example in `doi:10.70122/FK2/U7V2CO` (European
  Commission):
  - author `Hens, Niel`, with ORCID and affiliation `Hasselt University`;
  - contact `pi-101003688@example.org`, the fictitious address of the plans;
  - the keywords of the plan, without a vocabulary: all 15 keywords in the plans
    are free text;
  - a grant with agency `10.13039/501100000780` and number `101003688`. The
    agency is the funder's identifier, because the standard does not give the
    funder's name;
  - subject `Other`, which does not come from the plan. The tool declares it.
- **The first readback found the 57 drafts changed**, with the same two
  differences in all of them ([dataverse/*.check.json](dataverse/)):
  - `license.name`: the tool sends only the license's address
    (`http://creativecommons.org/licenses/by/4.0`), and Dataverse adds the name
    from its own list, `CC BY 4.0`;
  - `fileAccessRequest`: the 57 datasets declare `open` access, so the tool sends
    no access conditions, and Dataverse sets `true` on its own account (access to
    the files can be requested).

  Every field that was sent came back unchanged. With that comparison,
  `fair-publish publish` would have held back all 57 drafts as changed, although
  no one had touched them. It would have published nothing it should not have,
  but it would have published nothing at all. This readback is what calibrated
  the comparison against a live installation.
- **The correction**, part of release 0.1.0: the license is compared by its
  address, and access conditions that were not sent count only if they differ
  from the ones the server sets (Dataverse 6.12.1). A curator who changes the
  license, turns off access requests or writes conditions still causes the draft
  to be held back. Four tests check it.
- **Checks:**
  - passed through the new comparison, without the network, the responses
    recorded in the first readback give 57 `matches`; through the old one, the
    57 differences above;
  - the second readback on the server ([dataverse/second_readback/](dataverse/second_readback/))
    gives `matches` for all 57.
- In the second readback, the URL of each read includes the dataset it asks for
  (`?persistentId=…`). In the deposit and the first readback it does not,
  because `record_deposits.py` then saved URLs without their query string (since
  corrected). The dataset can be seen in the response, in `datasetPersistentId`.

## What this does not show

- The drafts carry metadata only, with a placeholder `README.txt` in Zenodo. No
  data was uploaded.
- In Dataverse the deposit uploads no file: the record is metadata only.
- The sandbox and the demonstration server are cleared from time to time, and a
  draft is visible only to its owner. That is why the responses are kept: what
  Zenodo and Dataverse returned stays here after the records are gone.
