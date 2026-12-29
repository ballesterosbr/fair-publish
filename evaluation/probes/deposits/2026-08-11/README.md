# The deposits of August 2026

On 11 August 2026 the 57 datasets of the three plans were deposited under policy
I1 twice: once in the Zenodo sandbox and once in demo.dataverse.org. They were
metadata-only drafts, made with an earlier version of the tool, a version of
`madmpy` older than 0.2.0, and earlier versions of the plans.

The two files here are the state files the tool wrote. For each dataset of a
plan, they record the record that was created: `record_id` in Zenodo and
`persistent_id` in Dataverse.

No other evidence is left. Since September 2026 the records cannot be seen: the
sandbox answers 404 and Dataverse 401, and both installations are cleared from
time to time. The files were moved here from `plans/`, where the tool looks for
its state, so that the later deposit would not try to update drafts that no
longer exist.

The paper does not use these deposits. It reports those of 16 December 2026, in
[../2026-12-16/](../2026-12-16/), which keep every request and every response.
