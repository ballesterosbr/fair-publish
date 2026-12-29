"""Validation against the RDA DMP Common Standard.

A plan is checked against the normative JSON Schema of ``SPEC_VERSION``,
vendored in ``schemas/``, before madmpy loads it into the model the rules read.
A difference between madmpy and the standard would be absorbed by
``normalise_for_madmpy``, which runs only on plans that already conform.
"""

from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema

#: The version of the standard this package targets. It selects both the schema
#: a plan is validated against and the madmpy model it is loaded into, which
#: must be the same version.
SPEC_VERSION = "1.3"

SCHEMA_PATH = (Path(__file__).parent / "schemas"
               / f"maDMP-schema-{SPEC_VERSION}.json")


class SchemaError(Exception):
    """A maDMP failed structural validation against the RDA Common Standard."""


@lru_cache(maxsize=1)
def schema() -> dict:
    """The normative schema of ``SPEC_VERSION`` (see schemas/PROVENANCE.md)."""
    return json.loads(SCHEMA_PATH.read_text())


def validate_document(doc: dict, *, source: str = "<document>") -> None:
    """Check a parsed maDMP against the standard, raising SchemaError if it fails."""
    # Use the draft the schema declares (draft-07 for 1.1, 2020-12 since 1.2).
    normative = schema()
    validator_class = jsonschema.validators.validator_for(
        normative, default=jsonschema.Draft202012Validator)
    validator = validator_class(normative)
    errors = sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path))
    if not errors:
        return
    detail = "\n".join(
        f"  {'.'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
        for e in errors[:10])
    more = f"\n  ... and {len(errors) - 10} more" if len(errors) > 10 else ""
    raise SchemaError(f"{source} does not conform to the RDA DMP Common Standard "
                      f"v{SPEC_VERSION}:\n{detail}{more}")


# ---------------------------------------------------------------------------
# Differences between madmpy and the standard
# ---------------------------------------------------------------------------

#: Functions that make a conforming plan loadable by madmpy, one per difference.
#: Each returns the paths it changed, which the caller reports. The versions of
#: madmpy this package accepts need none.
NORMALISATIONS: tuple = ()


def normalise_for_madmpy(dmp: dict) -> tuple[dict, list[str]]:
    """Return a copy of a *conforming* plan that madmpy will also accept.

    Call only after ``validate_document``. The input is not mutated.
    """
    out = copy.deepcopy(dmp)
    touched: list[str] = []
    for fn in NORMALISATIONS:
        touched += fn(out)
    return out, touched
