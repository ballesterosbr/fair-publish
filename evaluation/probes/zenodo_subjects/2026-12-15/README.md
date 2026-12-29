# Probe: coded subjects and related identifiers in the Zenodo sandbox

*15 December 2026. One draft was created in the Zenodo sandbox, read back
through two APIs and deleted. No token is in any file here.*

## The question

Zenodo's legacy deposit API, the one the tool's Zenodo adapter uses, documents
a `subjects` field. Whether a draft created through that API keeps coded
subjects decides whether a policy can require a term from a controlled
vocabulary in a Zenodo record (indicator I2-01M in Table 4). The probe checks
that. It also checks how Zenodo stores the related identifiers the adapter
sends, with the `relation` and `scheme` values the adapter uses.

## What was done

1. A one-dataset plan in version 1.3 of the RDA DMP Common Standard:
   [probe_plan.json](probe_plan.json).
   - The creator is Josiah Carberry, ORCID's fictitious identity for tests
     (0000-0002-1825-0097).
   - `keyword` holds one free term and the URIs of two controlled terms: MeSH
     descriptor D012555 and SNOMED CT concept 73211009.
   - `related_identifier` holds an `IsSupplementTo` relation to the DOI
     10.1371/journal.pbio.3000125.
2. A deposit with the tool, from `evaluation/`:

   ```
   uv run --project .. fair-publish publish <plan> \
     --policy policies/I1_permissive.yml --sandbox \
     --release-tag v0.0.0-a4probe --state <temporary file>
   ```

   - The command that creates drafts was called `publish` at the time. In
     release 0.1.0 it is `deposit`, and `publish` is the command that makes
     drafts public.
   - It created draft 661250 and did not publish it. Its output is in
     [tool_stdout.txt](tool_stdout.txt) and [tool_stderr.txt](tool_stderr.txt).
     The summary line "Published 1 dataset(s)" is wrong: only a draft was
     created. Release 0.1.0 reports drafts as drafts.
3. The draft was read back through two routes of the API. The answers are saved
   without the account fields (`owner`, `owners`, `owned_by`):
   - `GET /api/deposit/depositions/661250`, the legacy deposit API:
     [legacy_deposition.json](legacy_deposition.json);
   - `GET /api/records/661250/draft`, InvenioRDM's records API:
     [records_draft.json](records_draft.json).
4. Deletion: `DELETE /api/deposit/depositions/661250` returned 204, and a later
   `GET` returned 404.

## Result

**The legacy API accepts and keeps `subjects`.** Both readings return the two
terms as they were sent:

```json
[{"term": "http://id.nlm.nih.gov/mesh/D012555",
  "identifier": "http://id.nlm.nih.gov/mesh/D012555", "scheme": "mesh"},
 {"term": "http://snomed.info/id/73211009",
  "identifier": "http://snomed.info/id/73211009", "scheme": "snomed-ct"}]
```

- `keywords` keeps only the free term ("deposit probe"). The controlled terms are
  not mixed with it.
- **Related identifier:** stored as `{"identifier": "10.1371/journal.pbio.3000125",
  "relation": "isSupplementTo", "scheme": "doi"}`. Zenodo strips the
  `https://doi.org/` prefix from the DOI.
- Zenodo therefore takes the vocabulary indicator through the legacy API, and
  Table 4 counts it as accepted there.

## Limit of the probe

The second reading did not come in InvenioRDM's own format. Without an `Accept`
header, Zenodo answers on `/api/records/` with a serialization compatible with
the legacy one: flat creators with `name`, `affiliation` and `orcid`, and
`resource_type` as `{title, type}`.

- That answer is generated from the record once converted to InvenioRDM's model,
  and the `subjects` are still there, with their identifier and scheme.
- What was not seen is how InvenioRDM stores them internally: as terms of a
  vocabulary or as free text. Seeing it would take repeating the probe with
  `Accept: application/vnd.inveniordm.v1+json`.
