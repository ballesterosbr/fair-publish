# Probe: a plan's funding in the Zenodo sandbox

*15 December 2026. Drafts were created in the Zenodo sandbox one at a time, read
back and deleted. No token is in any file here, and responses are saved without
the account fields (`owner`, `owners`, `owned_by`).*

## The question

The rule `Funding/grant present` reads the plan's funding
(`dmp.project[].funding`), but the Zenodo adapter did not send it. The legacy
deposit API has a `grants` field, and its documentation says it takes only grants
from Zenodo's own vocabulary, in the form `<funder DOI>::<number>`.

The probe checks two things: whether Zenodo accepts a grant as a plan writes it,
and what Zenodo keeps when it accepts one.

## What was done

1. **Read-only lookups in the award vocabulary**, without a token, on Zenodo and
   on the sandbox: [vocabulary_lookups.json](vocabulary_lookups.json).
2. **The probe plan:** [probe_plan.json](probe_plan.json). It is the plan of the
   subjects probe (creator Josiah Carberry, ORCID's fictitious identity for
   tests) with the project and funding of plan `5R01AI133749`: funder
   `10.13039/100000002` (NIH), grant `5R01AI133749`, status `granted`.
3. **Drafts in the sandbox, one at a time,** with the metadata the tool's mapping
   gives plus the `grants` field. The script that sent them is not included;
   each step left here what was sent and what came back.
   - **A:** the grant as the plan writes it, `10.13039/100000002::5R01AI133749`.
     Sent: [A_sent.json](A_sent.json). Response:
     [A_create_response.json](A_create_response.json).
   - **B:** the same grant as Zenodo's vocabulary lists it for its last budget
     year, `10.13039/100000002::5R01AI133749-05`. Sent: [B_sent.json](B_sent.json).
     Response: [B_create_response.json](B_create_response.json).
     - Read back through the legacy API:
       [B_legacy_deposition.json](B_legacy_deposition.json).
     - Read back through `/api/records/…/draft`, without an `Accept` header
       ([B_records_draft.json](B_records_draft.json)) and with
       `Accept: application/vnd.inveniordm.v1+json`
       ([B_records_draft_inveniordm.json](B_records_draft_inveniordm.json)).
     - Deletion: [B_delete.json](B_delete.json). `DELETE` returned 204, and a
       later `GET` returned 404.

## Result

**Zenodo rejects the whole deposit if the grant is not in its vocabulary.**
Draft A was never created:

```json
{"status": 400, "message": "Invalid value 01cwqze88::5R01AI133749."}
```

- Zenodo turns the funder's DOI into its ROR identifier (`01cwqze88`) and looks
  for the grant `01cwqze88::5R01AI133749`, which does not exist.
- The vocabulary lists NIH projects **by budget year**: `5R01AI133749-02` to
  `-05`, and `1R01AI133749-01`. The plan names the project, without a year.

**If the grant is in the vocabulary, Zenodo keeps all of it.** Draft B (id
661982) returns it:

- through the legacy API, as it was sent:
  `{"id": "10.13039/100000002::5R01AI133749-05"}`;
- in InvenioRDM's format, as funding with a funder and an award from the
  vocabulary:

  ```json
  {"funder": {"id": "01cwqze88", "name": "National Institutes of Health"},
   "award": {"id": "01cwqze88::5R01AI133749-05", "number": "5R01AI133749-05",
             "title": {"en": "Genetic analysis of cercarial release in schistosomes"}}}
  ```

**The grants of the three replay plans, against the vocabulary** (read-only
lookups, each grant asked for by its identifier):

| Plan | Funder | Grant in the plan | In Zenodo's vocabulary |
|---|---|---|---|
| `101003688` | European Commission | `101003688` | `00k4n6c32::101003688`: **the same** |
| `320030_149586` | SNSF | `320030_149586` | `00yjd3n13::320030_149586`: **the same** (also listed as `00yjd3n13::149586`) |
| `5R01AI133749` | NIH | `5R01AI133749` | **Not listed:** only by year, `5R01AI133749-02` … `-05` |

- **A caveat on searching:** `?q=number:320030_149586` does not find the Swiss
  grant, but the direct lookup (`/api/awards/00yjd3n13::320030_149586`) does,
  with a 200. The direct lookup is the one that counts, and the one the adapter
  uses. Both are in [vocabulary_lookups.json](vocabulary_lookups.json).

## What follows for the tool

- Zenodo can take a plan's funding, but only for grants that its vocabulary lists
  under the plan's own number. Of the three plans, that is the European
  Commission's and the SNSF's, and not the NIH's.
- A grant Zenodo does not list cannot simply be sent, because it brings down the
  whole deposit.
- Replacing the plan's number with the vocabulary's, by choosing a year or by
  dropping the `320030_` prefix, would write something that does not come from
  the plan, which requirement (iv) rules out.
- Release 0.1.0 therefore sends a grant when the vocabulary lists it under the
  plan's number, and otherwise leaves it out and says so.
