# Schemas shipped with this package

The package contains two JSON Schema files. One is the schema of an external
standard, copied into the package. The other defines the policy file format used
by this tool. The tool reads the standard's schema named by `SPEC_VERSION` in
`rda_standard.py`, and the policy schema, at run time; both must be present in
the wheel, and `tests/test_packaging.py` checks that they are.

## maDMP-schema-1.3.json

The JSON Schema of the RDA DMP Common Standard v1.3, the version the tool
validates against. Retrieved 2026-12-13 from the release tag `v1.3` (commit
`76452a5`, 2026-09-29):

    https://raw.githubusercontent.com/RDA-DMP-Common/RDA-DMP-Common-Standard/
    v1.3/examples/JSON/JSON-schema/1.3/maDMP-schema-1.3.json

    sha256: 254ef2d9e2c6e53998ff081f87dcb4d089734166aac7c2a54daefe67203678a5

It declares JSON Schema draft 2020-12, where 1.1 declared draft-07, and the
validator follows whichever draft the schema declares.

## Earlier versions

Before its first release from this repository the tool validated against v1.1,
and the package shipped that schema. It reads no version but the one named by `SPEC_VERSION`, so
no other is shipped. The evaluation scripts of the accompanying paper compare
v1.1, v1.2 and v1.3, and keep their own copies of the three schemas, with their
provenance, in `evaluation/schemas/`.

## Why the standard's schema is copied

Each file is copied into the package rather than fetched at run time. Validation
is then reproducible, works without network access, and does not change under a
released version of the tool. Before moving to a later version of the standard,
compare the hash with the upstream file. A change upstream would otherwise
modify what the tool accepts without any release recording it.

The schema is applied directly, not through a library that implements the
standard. A library may diverge from the standard, and results obtained through
it would describe the library rather than the standard.

## fair-policy-schema-1.json

The format of the policy file. To the best of our knowledge, no standard
defines such a format.

The schema reports errors in a policy file when the file is read. A misspelled
key or an invalid severity value is named at that point, instead of appearing
later as a rule that did not load.

The version number is part of the filename. A change that would reject a policy
file that previously loaded requires a new file, not an edit to this one.
