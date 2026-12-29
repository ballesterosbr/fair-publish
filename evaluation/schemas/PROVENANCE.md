# Schemas read by the evaluation scripts

These are the JSON Schemas of three versions of the RDA DMP Common Standard.
`intersection.py` walks them to decide, version by version, whether the plan
format has an element for each piece of evidence (Table 4 and Figure 4 of the
paper). They are copied here so that the analysis does not depend on the
schemas the tool happens to ship: the tool validates against one version only,
and the paper compares three.

Each file is byte-identical to the file of the same name at the standard's
release tag, in the repository

    https://github.com/RDA-DMP-Common/RDA-DMP-Common-Standard
    path: examples/JSON/JSON-schema/<version>/maDMP-schema-<version>.json

| File | Release tag | Tag commit | sha256 |
|---|---|---|---|
| `maDMP-schema-1.1.json` | `v1.1` | `f51a95b` (2020-11-11) | `d49e9da6b0ed05e558b6c5bd7fcb73f913e1cf3fffa6dd46df104ed81f5cc0cb` |
| `maDMP-schema-1.2.json` | `v1.2` | `08f531a` (2025-11-23) | `474211028a990f57d079f1b5f74bc3addc1d14c28dfd4c4a6e18ff8a81fcf77a` |
| `maDMP-schema-1.3.json` | `v1.3` | `76452a5` (2026-09-29) | `254ef2d9e2c6e53998ff081f87dcb4d089734166aac7c2a54daefe67203678a5` |

Copied on 2026-12-15. The 1.1 and 1.3 files are the copies shipped with
fair-publish (`fair_publish/schemas/`), which carry the same hashes; the 1.2
file was taken from the tag. To check a copy against upstream:

    sha256sum maDMP-schema-*.json

Versions 1.2 and 1.3 declare JSON Schema draft 2020-12 and share definitions
through `$ref` into `$defs`; version 1.1 declares draft-07 and nests every
definition in place. `intersection.py` follows `$ref`, `oneOf` and arrays when
it walks a path, so the three are compared on the same terms.
