"""The one approved build-time Web Analytics tag and its publication boundary."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable
from html.parser import HTMLParser
from typing import Any

from .public_routes import ROUTE_MODEL

BEACON = "https://static.cloudflareinsights.com/beacon.min.js"


def analytics_csp(policy: str, *, add_permissions: bool = False) -> str:
    """Validate the same directive boundary for both public-page entry points."""
    directives = [part.split() for part in policy.split(";") if part.strip()]
    for name, permission in (
        ("script-src", BEACON.rsplit("/", 1)[0]),
        ("connect-src", "https://cloudflareinsights.com/cdn-cgi/rum"),
    ):
        matches = [part for part in directives if part[0].lower() == name]
        if len(matches) != 1 or "'none'" in [word.lower() for word in matches[0]]:
            raise ValueError("Expected one compatible public analytics CSP directive")
        if permission not in matches[0]:
            if not add_permissions:
                raise ValueError("Web Analytics token requires the production browser CSP")
            matches[0].append(permission)
    return "; ".join(" ".join(part) for part in directives)


def validate_token(token: str) -> str:
    if not isinstance(token, str) or re.fullmatch(r"[0-9a-f]{32}", token) is None:
        raise ValueError("Web Analytics token must be exactly 32 lowercase hexadecimal characters")
    return token


def beacon_tag(token: str) -> bytes:
    return (
        "<script defer src='"
        + BEACON
        + "' data-cf-beacon='"
        + json.dumps({"token": validate_token(token)})
        + "'></script>"
    ).encode()


def approved_attributes(tag: str, items: list[tuple[str, str | None]]) -> str | None:
    """Recognize only the reviewed attributes, with no duplicate attributes or JSON keys."""
    attrs = dict(items)
    if (
        tag != "script"
        or len(items) != 3
        or set(attrs) != {"defer", "src", "data-cf-beacon"}
        or attrs["defer"] is not None
        or attrs["src"] != BEACON
    ):
        return None

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate beacon JSON key")
        return dict(pairs)

    try:
        value = json.loads(attrs["data-cf-beacon"] or "", object_pairs_hook=unique)
        if not isinstance(value, dict) or set(value) != {"token"}:
            return None
        return validate_token(value["token"])
    except (ValueError, TypeError):
        return None


def insert_beacon(raw: bytes, token: str | None) -> bytes:
    if token is None:
        return raw
    tag = beacon_tag(token)
    if b"beacon.min.js" in raw or raw.count(b"</body>") != 1:
        raise ValueError("Web Analytics needs an untagged page with exactly one </body>")
    return raw.replace(b"</body>", tag + b"</body>")


def page_token(raw: bytes) -> str | None:
    """Read a generated tag, rejecting malformed, doubled or misplaced beacon markup."""

    class Tags(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.tokens: list[str] = []
            self.beacons = 0
            self.stack: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            values = dict(attrs)
            if tag == "script" and (
                "beacon.min.js" in (values.get("src") or "").lower() or "data-cf-beacon" in values
            ):
                self.beacons += 1
            token = approved_attributes(tag, attrs)
            if token is not None:
                if not self.stack or self.stack[-1] != "body":
                    raise ValueError("Web Analytics tag must be directly under body")
                self.tokens.append(token)
            if tag not in {
                "area",
                "base",
                "br",
                "col",
                "embed",
                "hr",
                "img",
                "input",
                "link",
                "meta",
                "param",
                "source",
                "track",
                "wbr",
            }:
                self.stack.append(tag)

        def handle_endtag(self, tag: str) -> None:
            if tag in self.stack:
                del self.stack[len(self.stack) - 1 - self.stack[::-1].index(tag) :]

        def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            values = dict(attrs)
            if tag == "script" and (
                "beacon.min.js" in (values.get("src") or "").lower() or "data-cf-beacon" in values
            ):
                raise ValueError("Self-closing script is not an approved Web Analytics form")
            super().handle_startendtag(tag, attrs)

    parser = Tags()
    parser.feed(raw.decode("utf-8"))
    parser.close()
    if b"beacon.min.js" not in raw.lower() and not parser.beacons:
        return None
    if len(parser.tokens) != 1 or parser.beacons != 1:
        raise ValueError("Expected exactly one approved Web Analytics tag")
    token = parser.tokens[0]
    tag = beacon_tag(token)
    if (
        raw.lower().count(b"beacon.min.js") != 1
        or raw.count(b"</body>") != 1
        or tag + b"</body>" not in raw
    ):
        raise ValueError("Web Analytics tag differs from the approved generated form")
    return token


def verify_pages(
    names: Iterable[str],
    read: Callable[[str], bytes],
    token: str | None,
    *,
    regenerated: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Check the complete HTML inventory, including retained and strictly excluded pages."""
    if token is not None:
        validate_token(token)
    approved = []
    generated = None if regenerated is None else set(regenerated)
    kept = []
    untagged = chosen = other = tagged = 0
    for name in sorted(names):
        if not name.endswith(".html"):
            continue
        allowed = name == "index.html" or ROUTE_MODEL.parse_filename(name) is not None
        if allowed:
            approved.append(name)
        actual = page_token(read(name))
        # The home page is never a kept page: the release's choice is read from it, so
        # it always carries exactly that choice.
        if allowed and name != "index.html" and generated is not None and name not in generated:
            kept.append(name)
            if actual is None:
                untagged += 1
            elif actual == token:
                chosen += 1
            else:
                other += 1
        elif actual != (token if allowed else None):
            raise ValueError("Web Analytics page scope or token mismatch: " + name)
        if actual is not None and actual == token:
            tagged += 1
    if token is not None and "index.html" not in approved:
        raise ValueError("Web Analytics release has no index.html")
    return {
        "enabled": token is not None,
        "token_sha256": hashlib.sha256(token.encode()).hexdigest() if token else None,
        "tagged_pages": tagged,
        "kept_approved_pages": kept,
        "kept_approved_untagged": untagged,
        "kept_approved_chosen_token": chosen,
        "kept_approved_other_token": other,
        "approved_pages_sha256": hashlib.sha256("\n".join(approved).encode()).hexdigest(),
    }
