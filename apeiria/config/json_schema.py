"""Build native JSON Schema with source attribute docstrings as descriptions."""

from typing import Any

from pydantic import AliasChoices, BaseModel


def schema(model: type[BaseModel]) -> dict[str, Any]:
    """Build native JSON Schema with source attribute docstrings as descriptions.

    Explicit Pydantic descriptions take precedence. Source lookup is optional;
    inherited and nested model descriptions are added without changing models.
    """
    from pydantic.json_schema import models_json_schema

    models = _model_types(model)
    references, document = models_json_schema([(item, "validation") for item in models])
    definitions = document["$defs"]
    for item in models:
        reference = references[(item, "validation")]["$ref"]
        key = reference.rsplit("/", 1)[1].replace("~1", "/").replace("~0", "~")
        properties = definitions[key].get("properties", {})
        for name, description in _descriptions(item).items():
            field = item.model_fields[name]
            aliases = [name, field.alias, field.validation_alias]
            if isinstance(field.validation_alias, AliasChoices):
                aliases.extend(field.validation_alias.choices)
            for alias in aliases:
                if isinstance(alias, str) and alias in properties:
                    properties[alias].setdefault("description", description)
    root_ref = references[(model, "validation")]["$ref"]
    root_key = root_ref.rsplit("/", 1)[1].replace("~1", "/").replace("~0", "~")
    return {**definitions[root_key], "$defs": definitions}


def _model_types(model: type[BaseModel]) -> list[type[BaseModel]]:
    """Find model annotations through containers while bounding recursive models."""
    from typing import get_args

    result = []
    seen: set[type[BaseModel]] = set()
    pending: list[Any] = [model]
    while pending:
        annotation = pending.pop()
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            if annotation in seen:
                continue
            seen.add(annotation)
            result.append(annotation)
            pending.extend(
                field.annotation for field in annotation.model_fields.values()
            )
        else:
            pending.extend(get_args(annotation))
    return result


def _descriptions(model: type[BaseModel]) -> dict[str, str]:
    """Read adjacent field string literals without importing or evaluating source."""
    import ast
    import inspect
    import textwrap

    result: dict[str, str] = {}
    for ancestor in model.__mro__:
        if ancestor is BaseModel or not issubclass(ancestor, BaseModel):
            continue
        try:
            source = ast.parse(textwrap.dedent(inspect.getsource(ancestor)))
        except OSError, TypeError, SyntaxError, IndentationError:
            continue
        definition = next(
            (node for node in source.body if isinstance(node, ast.ClassDef)), None
        )
        if definition is None:
            continue
        for index, node in enumerate(definition.body[:-1]):
            if not isinstance(node, ast.AnnAssign) or not isinstance(
                node.target, ast.Name
            ):
                continue
            following = definition.body[index + 1]
            if (
                node.target.id in model.model_fields
                and isinstance(following, ast.Expr)
                and isinstance(following.value, ast.Constant)
                and isinstance(following.value.value, str)
            ):
                result.setdefault(
                    node.target.id, inspect.cleandoc(following.value.value)
                )
    return result
