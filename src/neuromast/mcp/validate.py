"""JSON Schema checks with a reason an agent can act on."""
# jsonschema ships no type information, hence the relaxed rules for this one module.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError, best_match


def first_problem(validator: Draft202012Validator, instance: Any) -> str | None:
    """The most relevant way `instance` fails the validator's schema, or None when it conforms."""
    error: ValidationError | None = best_match(validator.iter_errors(instance))
    if error is None:
        return None
    where = "/".join(str(part) for part in error.absolute_path) or "the top level"
    return f"{where}: {error.message}"
