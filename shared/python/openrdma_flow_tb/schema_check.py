"""Small, dependency-free validator for the JSON Schema subset used here.

This is deliberately not advertised as a general JSON Schema implementation.
It supports the keywords in experiment-design/schema/*.json and rejects
unsupported validation keywords instead of silently ignoring them.
"""
from __future__ import annotations

import json
import math
import re


def validate(instance, schema: dict, path: str = "$") -> list[str]:
    errors: list[str] = []
    if "$ref" in schema:
        raise ValueError("resolve local $ref before calling validate")
    if "oneOf" in schema:
        branch_errors = []
        matches = 0
        for branch in schema["oneOf"]:
            current = validate(instance, branch, path)
            if not current:
                matches += 1
            else:
                branch_errors.append(current)
        if matches != 1:
            errors.append(f"{path}: oneOf matched {matches} branches")
            if matches == 0:
                errors.extend(branch_errors[0] if branch_errors else [])
        return errors
    # JSON Schema numeric comparison is mathematical, not Python type equality:
    # True == 1 must not satisfy const: 1, and 1 == 1.0 is a valid match.
    def json_equal(left, right):
        if isinstance(left, bool) or isinstance(right, bool):
            return type(left) is type(right) and left == right
        return left == right
    if "const" in schema and not json_equal(instance, schema["const"]):
        errors.append(f"{path}: expected const {schema['const']!r}")
    if "enum" in schema and not any(json_equal(instance, choice) for choice in schema["enum"]):
        errors.append(f"{path}: value {instance!r} not in enum")
    kind = schema.get("type")
    type_checks = {
        "object": lambda value: isinstance(value, dict),
        "array": lambda value: isinstance(value, list),
        "string": lambda value: isinstance(value, str),
        "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
        "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
        "boolean": lambda value: isinstance(value, bool),
        "null": lambda value: value is None,
    }
    if kind is not None:
        if not type_checks[kind](instance):
            return errors + [f"{path}: expected {kind}, got {type(instance).__name__}"]
    if kind == "number" and isinstance(instance, float) and not math.isfinite(instance):
        errors.append(f"{path}: number must be finite JSON")
    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required property {key}")
        properties = schema.get("properties", {})
        for key, value in instance.items():
            if key in properties:
                errors.extend(validate(value, properties[key], f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property {key}")
            elif isinstance(schema.get("additionalProperties"), dict):
                errors.extend(validate(value, schema["additionalProperties"], f"{path}.{key}"))
        if len(instance) < schema.get("minProperties", 0):
            errors.append(f"{path}: fewer than minProperties")
    if isinstance(instance, list):
        if len(instance) < schema.get("minItems", 0):
            errors.append(f"{path}: fewer than minItems")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, value in enumerate(instance):
                errors.extend(validate(value, item_schema, f"{path}[{index}]"))
    if isinstance(instance, str):
        if len(instance) < schema.get("minLength", 0):
            errors.append(f"{path}: shorter than minLength")
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            errors.append(f"{path}: does not match pattern {schema['pattern']}")
        if schema.get("format") == "date-time" and re.fullmatch(r"\d{4}-\d\d-\d\dT.*(?:Z|[+-]\d\d:\d\d)", instance) is None:
            errors.append(f"{path}: expected date-time")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            errors.append(f"{path}: not above exclusiveMinimum")
    # allOf/if/then are used by the event schema for conditional cycle time.
    for branch in schema.get("allOf", []):
        errors.extend(validate(instance, branch, path))
    if "if" in schema:
        condition_errors = validate(instance, schema["if"], path)
        if not condition_errors and "then" in schema:
            errors.extend(validate(instance, schema["then"], path))
    supported = {"$schema", "$id", "$defs", "$ref", "title", "description", "type",
                 "required", "properties", "additionalProperties", "items", "minItems",
                 "minProperties", "minLength", "pattern", "format", "minimum",
                 "exclusiveMinimum", "enum", "const", "oneOf", "allOf", "if", "then"}
    unsupported = set(schema) - supported
    if unsupported:
        raise ValueError(f"unsupported schema keywords at {path}: {sorted(unsupported)}")
    return errors


def resolve_refs(schema: dict, root: dict | None = None) -> dict:
    root = schema if root is None else root
    if isinstance(schema, dict):
        if "$ref" in schema and schema["$ref"].startswith("#/"):
            target = root
            for part in schema["$ref"][2:].split("/"):
                target = target[part]
            return resolve_refs(target, root)
        return {key: resolve_refs(value, root) for key, value in schema.items()}
    if isinstance(schema, list):
        return [resolve_refs(value, root) for value in schema]
    return schema
