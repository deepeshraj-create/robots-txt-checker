"""Lossless JSON codec for the domain's frozen dataclasses.

The domain is pure data: frozen dataclasses of enums, datetimes, bytes and
tuples. The deep evidence on an attempt — the timing breakdown, the TLS summary,
the content validation — is read as a whole and never filtered on a single
field, so it is stored as one JSON document per column rather than spread across
columns that nothing queries.

This module is the only place that conversion happens, and it is strict on
purpose. Anything it cannot represent exactly raises ``CodecError`` at the point
of conversion, rather than silently storing a string where a structure was
meant. Round-tripping is a property test, not a hope
(``tests/unit/test_codec.py``).

What it supports, and nothing else:

* frozen or mutable dataclasses, including ``slots=True``;
* ``Enum`` and ``StrEnum`` (stored as the member *value*, so a renamed member
  with the same value still loads);
* ``datetime`` — timezone-aware only, stored as ISO 8601 with offset;
* ``bytes`` — base64, so raw robots.txt bytes survive untouched;
* ``str``, ``int``, ``float``, ``bool``, ``None``;
* ``tuple[X, ...]``, ``list[X]``, ``frozenset[X]``, ``set[X]``, fixed-length
  ``tuple[A, B]``, ``dict[str, X]``;
* ``X | None``.

A union of two value types is deliberately *not* supported: decoding it would
have to guess, and a guess in stored evidence is worse than a failure.
"""

from __future__ import annotations

import base64
import dataclasses
import types
from datetime import datetime
from enum import Enum
from typing import Any, Union, get_args, get_origin, get_type_hints

__all__ = ["CodecError", "from_jsonable", "to_jsonable"]


class CodecError(TypeError):
    """A value or annotation this codec will not represent."""


_SCALARS = (str, int, float, bool)

_HINT_CACHE: dict[type, dict[str, Any]] = {}


def _hints(cls: type) -> dict[str, Any]:
    """Resolved annotations for a dataclass.

    Every module here uses ``from __future__ import annotations``, so the raw
    ``__annotations__`` are strings; they have to be resolved against the
    defining module's globals.
    """
    cached = _HINT_CACHE.get(cls)
    if cached is None:
        try:
            cached = get_type_hints(cls)
        except Exception as exc:  # pragma: no cover - a broken annotation is a bug
            msg = f"cannot resolve annotations of {cls.__qualname__}: {exc}"
            raise CodecError(msg) from exc
        _HINT_CACHE[cls] = cached
    return cached


def _unwrap_optional(annotation: Any) -> tuple[Any, bool]:
    """Return ``(inner, is_optional)`` for ``X | None``, else ``(annotation, False)``."""
    origin = get_origin(annotation)
    if origin is not Union and origin is not types.UnionType:
        return annotation, False
    args = [arg for arg in get_args(annotation) if arg is not type(None)]
    if len(args) != 1:
        msg = (
            f"unions of more than one value type are not supported: {annotation!r}. "
            "Decoding would have to guess which member was stored."
        )
        raise CodecError(msg)
    return args[0], True


# --------------------------------------------------------------------------- #
# Encoding
# --------------------------------------------------------------------------- #


def to_jsonable(value: object) -> Any:  # noqa: PLR0911 - a type dispatch table, flat by design
    """Convert a domain value to something ``json.dumps`` accepts.

    Driven by the runtime value, not by annotations, so it also handles the
    plain collections that appear inside already-built structures.
    """
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if isinstance(value, (str, int, float)):
        return value
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, datetime):
        if value.tzinfo is None:
            msg = "naive datetimes are not stored: attach a timezone before persisting."
            raise CodecError(msg)
        return value.isoformat()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: to_jsonable(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                msg = f"only string-keyed mappings are stored, got a {type(key).__name__} key."
                raise CodecError(msg)
            out[key] = to_jsonable(item)
        return out
    if isinstance(value, (tuple, list, set, frozenset)):
        return [to_jsonable(item) for item in value]
    msg = f"no JSON representation for {type(value).__qualname__}."
    raise CodecError(msg)


# --------------------------------------------------------------------------- #
# Decoding
# --------------------------------------------------------------------------- #


def from_jsonable[T](target: type[T], data: Any) -> T:
    """Rebuild a value of ``target`` from what ``to_jsonable`` produced."""
    return _decode(target, data)  # type: ignore[no-any-return]


def _decode(annotation: Any, data: Any) -> Any:
    inner, optional = _unwrap_optional(annotation)
    if data is None:
        if not optional and inner is not type(None):
            msg = f"got null for non-optional {annotation!r}."
            raise CodecError(msg)
        return None
    annotation = inner

    origin = get_origin(annotation)
    if origin is not None:
        return _decode_generic(annotation, origin, data)

    if isinstance(annotation, type):
        return _decode_concrete(annotation, data)

    if annotation is Any:
        return data

    msg = f"cannot decode annotation {annotation!r}."
    raise CodecError(msg)


def _decode_generic(annotation: Any, origin: Any, data: Any) -> Any:
    args = get_args(annotation)

    if origin is dict:
        if not isinstance(data, dict):
            msg = f"expected an object for {annotation!r}, got {type(data).__name__}."
            raise CodecError(msg)
        value_type = args[1] if len(args) > 1 else Any
        return {key: _decode(value_type, item) for key, item in data.items()}

    if origin in (tuple, list, set, frozenset):
        if not isinstance(data, list):
            msg = f"expected a list for {annotation!r}, got {type(data).__name__}."
            raise CodecError(msg)
        if origin is tuple and args[-1:] != (Ellipsis,):
            if len(args) != len(data):
                msg = f"expected {len(args)} items for {annotation!r}, got {len(data)}."
                raise CodecError(msg)
            return tuple(_decode(arg, item) for arg, item in zip(args, data, strict=True))
        item_type = args[0] if args else Any
        decoded = [_decode(item_type, item) for item in data]
        if origin is list:
            return decoded
        if origin is set:
            return set(decoded)
        if origin is frozenset:
            return frozenset(decoded)
        return tuple(decoded)

    msg = f"unsupported generic type {annotation!r}."
    raise CodecError(msg)


def _decode_concrete(  # noqa: PLR0911, PLR0912 - a type dispatch table, flat by design
    annotation: type, data: Any
) -> Any:
    if issubclass(annotation, Enum):
        return annotation(data)
    if annotation is datetime:
        if not isinstance(data, str):
            msg = f"expected an ISO 8601 string for a datetime, got {type(data).__name__}."
            raise CodecError(msg)
        parsed = datetime.fromisoformat(data)
        if parsed.tzinfo is None:
            msg = f"stored datetime {data!r} has no timezone."
            raise CodecError(msg)
        return parsed
    if annotation is bytes:
        if not isinstance(data, str):
            msg = f"expected a base64 string for bytes, got {type(data).__name__}."
            raise CodecError(msg)
        return base64.b64decode(data, validate=True)
    if annotation is bool:
        if not isinstance(data, bool):
            msg = f"expected a boolean, got {type(data).__name__}."
            raise CodecError(msg)
        return data
    if annotation is float:
        if isinstance(data, bool) or not isinstance(data, (int, float)):
            msg = f"expected a number, got {type(data).__name__}."
            raise CodecError(msg)
        return float(data)
    if annotation in _SCALARS:
        if isinstance(data, bool) and annotation is not bool:
            msg = f"expected {annotation.__name__}, got a boolean."
            raise CodecError(msg)
        if not isinstance(data, annotation):
            msg = f"expected {annotation.__name__}, got {type(data).__name__}."
            raise CodecError(msg)
        return data
    if dataclasses.is_dataclass(annotation):
        return _decode_dataclass(annotation, data)
    if annotation is type(None):
        return None
    msg = f"no decoder for {annotation.__qualname__}."
    raise CodecError(msg)


def _decode_dataclass(cls: type, data: Any) -> Any:
    if not isinstance(data, dict):
        msg = f"expected an object for {cls.__qualname__}, got {type(data).__name__}."
        raise CodecError(msg)
    hints = _hints(cls)
    kwargs: dict[str, Any] = {}
    for field in dataclasses.fields(cls):
        if not field.init:
            continue
        if field.name not in data:
            has_default = field.default is not dataclasses.MISSING
            has_factory = field.default_factory is not dataclasses.MISSING
            if has_default or has_factory:
                continue
            msg = f"{cls.__qualname__} is missing required field {field.name!r}."
            raise CodecError(msg)
        kwargs[field.name] = _decode(hints[field.name], data[field.name])
    unknown = set(data) - {field.name for field in dataclasses.fields(cls)}
    if unknown:
        msg = (
            f"{cls.__qualname__} has no field(s) {sorted(unknown)!r}. "
            "Stored evidence was written by a different version of this model."
        )
        raise CodecError(msg)
    return cls(**kwargs)
