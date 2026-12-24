"""Shared decisions for resource previews. Parsers run in the download worker."""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import math
import re
from typing import Callable

log = logging.getLogger(__name__)
MODES = ("audit", "basic", "strict")
RESOURCE_MODE = "ckan.resource_proxy.response_mode"
INSPECTION_SECONDS = 5
INSPECTION_MEMORY = 768 * 1024 * 1024
PROTECTION_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox; default-src 'none'; base-uri 'none'; form-action 'none'",
    "Cache-Control": "no-store",
}


@dataclass(frozen=True)
class Content:
    kind: str
    mime: str = ""
    aliases: tuple[str, ...] = ()


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _finite_number(token):
    number = float(token)
    if not math.isfinite(number):
        raise ValueError("Invalid JSON number")
    return number


def read_json(body):
    return json.loads(body.decode("utf-8-sig"), object_pairs_hook=_unique_keys,
                      parse_float=_finite_number, parse_constant=_finite_number)


def _positions(value, depth):
    if not isinstance(value, list):
        return False
    if depth == 0:
        return len(value) >= 2 and all(type(n) in (float, int) for n in value)
    return all(_positions(child, depth - 1) for child in value)


def _geometry(value, depth=0):
    if depth > 32 or not isinstance(value, dict):
        return False
    kind = value.get("type")
    if kind == "GeometryCollection":
        items = value.get("geometries")
        return isinstance(items, list) and all(_geometry(g, depth + 1) for g in items)
    levels = {"Point": 0, "MultiPoint": 1, "LineString": 1, "MultiLineString": 2,
              "Polygon": 2, "MultiPolygon": 3}
    return (isinstance(kind, str) and kind in levels
            and _positions(value.get("coordinates"), levels[kind]))


def _feature(value):
    return (isinstance(value, dict) and value.get("type") == "Feature"
            and "geometry" in value and (value["geometry"] is None or _geometry(value["geometry"]))
            and "properties" in value and isinstance(value["properties"], (dict, type(None))))


def inspect_geojson(body):
    if body[:256].removeprefix(b"\xef\xbb\xbf").lstrip().lower().startswith((b"<html", b"<!doctype html")):
        return Content("html")
    try:
        value = read_json(body)
    except (ValueError, RecursionError):
        return Content("invalid_json")
    if not isinstance(value, dict):
        return Content("unexpected_json")
    if value.get("type") == "FeatureCollection":
        features = value.get("features")
        valid = isinstance(features, list) and all(_feature(f) for f in features)
    else:
        valid = _feature(value) or _geometry(value)
    if not valid:
        return Content("invalid_geojson")
    return Content("geojson", "application/geo+json", ("application/json", "application/vnd.geo+json"))


def _media_type(value):
    mime = value.split(";", 1)[0].strip().lower()
    return mime if re.fullmatch(r"[a-z0-9.+_-]{1,60}/[a-z0-9.+_-]{1,100}", mime) else "unknown"


@dataclass
class Inspection:
    """Only the small classification result crosses back after the body."""
    proxy: str
    operation: str
    expected: tuple[str, ...]
    classify: Callable[[bytes], Content]
    stage: str = "GET"
    status: int | None = None
    host: str | None = None
    content: Content = Content("inspection_failed")
    report: Callable | None = None
    resource_format: str = ""

    def upstream(self, stage, status=None):
        self.stage, self.status = stage, status
        if self.report:
            self.report(("upstream", stage, status))

    def send_result(self, writer, body):
        # The response has already been sent to the parent. An exhausted
        # inspection budget must never turn an audit preview into a timeout.
        try:
            import resource
            soft, hard = resource.getrlimit(resource.RLIMIT_AS)
            if soft == resource.RLIM_INFINITY or soft > INSPECTION_MEMORY:
                resource.setrlimit(resource.RLIMIT_AS, (INSPECTION_MEMORY, hard))
        except (ImportError, OSError, ValueError):
            pass
        try:
            result = self.classify(body)
        except Exception:
            result = Content("inspection_failed")
        writer.send(result)

    def receive_result(self, reader, remaining):
        try:
            if reader.poll(min(remaining, INSPECTION_SECONDS)):
                result = reader.recv()
                if isinstance(result, Content):
                    self.content = result
            else:
                self.content = Content("inspection_timeout")
        except (EOFError, OSError):
            self.content = Content("inspection_failed")

    def decisions(self, mime):
        if self.status != 200:
            reason = "upstream_status" if self.status else "missing_status"
            return reason, reason
        if not self.content.mime:
            return self.content.kind, self.content.kind
        if self.content.kind not in self.expected:
            return "allow", "unexpected_content" if self.expected else "unknown_operation"
        if mime not in (self.content.mime, *self.content.aliases):
            return "allow", "mime_mismatch"
        return "allow", "allow"

    def record(self, resource_id, mode, mime, status, basic, strict):
        # One event per request, so totals and rejection rates can be grouped
        # by proxy/operation without per-worker counters.
        level = logging.INFO if strict == "allow" else logging.WARNING
        log.log(level, "preview_policy proxy=%s resource=%s host=%s operation=%s stage=%s "
                "mode=%s upstream=%s status=%s format=%s mime=%s content=%s basic=%s strict=%s",
                self.proxy, re.sub(r"[^a-zA-Z0-9_-]", "_", str(resource_id)[:100]),
                self.host or "-", self.operation, self.stage, mode,
                self.status or "-", status,
                re.sub(r"[^a-z0-9._-]", "_", self.resource_format.lower()[:40]) or "-",
                mime, self.content.kind, basic, strict)

    def respond(self, resource_id, mode, response, declared_type):
        mime = _media_type(declared_type)
        basic, strict = self.decisions(mime)
        if mode == "audit":
            response.content_type = declared_type
        else:
            decision = basic if mode == "basic" else strict
            if decision == "allow":
                response.content_type = self.content.mime
                response.headers.update(PROTECTION_HEADERS)
            else:
                response = local_error(502)
        self.record(resource_id, mode, mime, response.status_code, basic, strict)
        return response

    def transport_error(self, resource_id, mode, error):
        self.host = error.host
        status = error.status
        if status == 504:
            reason = "fetch_timeout"
        elif self.status and self.status >= 400:
            reason = "upstream_status"
            if mode != "audit":
                status = 502
        else:
            reason = "fetch_failed"
        self.content = Content("unavailable")
        self.record(resource_id, mode, "-", status, reason, reason)
        if mode != "audit":
            return local_error(status)


def local_error(status):
    from flask import Response
    from ckan.common import _
    message = _("Η προεπισκόπηση δεν είναι διαθέσιμη. Δοκιμάστε ξανά αργότερα.")
    return Response(str(message), status=status, mimetype="text/plain", headers=PROTECTION_HEADERS)
