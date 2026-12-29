# Probes and deposits

These folders hold the evidence from tests against two live installations: the
Zenodo sandbox (sandbox.zenodo.org) and the Dataverse demonstration server
(demo.dataverse.org). Both installations clear their contents from time to time,
and a draft is visible only to its owner. Every request and every response is
therefore kept here. No token is kept, and responses are saved without the
fields that describe the depositor's account (`owner`, `owners`, `owned_by`).

| Folder | What it tests | Where the paper uses it |
|---|---|---|
| [zenodo_subjects/2026-12-15/](zenodo_subjects/2026-12-15/) | Whether a draft created through Zenodo's legacy deposit API keeps coded subjects and related identifiers | Table 4 (Zenodo column) and "Two metadata models in Zenodo" |
| [zenodo_grants/2026-12-15/](zenodo_grants/2026-12-15/) | Whether Zenodo accepts a grant as a plan writes it | Requirement (iv): why the NIH grant is not sent to Zenodo |
| [deposits/2026-12-16/](deposits/2026-12-16/) | The 57 datasets of the three plans, deposited as drafts in both installations and read back | "Policy replay and live deposits": the deposits of 16 December 2026 |
| [deposits/2026-08-11/](deposits/2026-08-11/) | The state files of an earlier deposit, of August 2026 | Not used; kept as a record |

Nothing here was published. The drafts of the two probes were deleted once they
had been read back, and the drafts of the deposits were left unpublished.
