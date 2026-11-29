"""Comparison cases for one release, generated from its file inventory.

Owner tool. A case is one request and, where the release itself determines it, the answer
that request must get. Nothing here is a hand-kept list: pages, files, alternative address
forms, legacy redirects, response headers and the folders with a long cache lifetime are all
read from the release, so a new page or folder gets its cases without anyone remembering to
add them.

Two sets are produced:

- ``sweep``: every file, every page and every alternative form of every page, once. For a
  candidate that takes no visitors.
- ``sample``: a bounded, stratified selection with request variants. Small enough to run
  against production without distorting its statistics.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from maimai_intelligence.hosting_addresses import (
    PERMANENT,
    PageAddress,
    address,
    page_addresses,
    redirect_lines,
)
from maimai_intelligence.route_model import PublicRouteModel

SCHEMA = "maimai-hosting-cases/3"
SWEEP = "sweep"
SAMPLE = "sample"
# Read by the host as configuration and never served.
CONFIGURATION = ("_headers", "_redirects")
QUERY = "?source=comparison&n=1"
ENCODINGS = ("br", "gzip", "zstd", "identity")
NOT_FOUND_PAGE = "404.html"
LONG_LIFETIME_SECONDS = 3600
# Headers a static host sends only when a rule says so.
RULE_ONLY_HEADERS = ("x-robots-tag",)

Inventory = Mapping[str, Mapping[str, Any]]
HeaderRules = tuple[tuple[str, tuple[tuple[str, str], ...]], ...]


def _fingerprint(path: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
            size += len(chunk)
    return {"bytes": size, "sha256": digest.hexdigest()}


def inventory_of(public: Path) -> dict[str, dict[str, Any]]:
    """Size and SHA-256 of every file under a release's public folder."""
    paths = sorted(path for path in public.rglob("*") if path.is_file())
    # Reading tens of thousands of files is mostly waiting, so several are read at once.
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = pool.map(_fingerprint, paths)
        return {
            path.relative_to(public).as_posix(): row for path, row in zip(paths, rows, strict=True)
        }


def header_rules(headers_text: str, host: str | None = None) -> HeaderRules:
    """The rules of a ``_headers`` file that apply on one host, in file order.

    A rule written as a path applies everywhere. A rule written as a full address applies
    to that hostname only: it is included, as its path, when ``host`` is that hostname, and
    left out otherwise. With no host, only what every host must send is returned.
    """
    rules: list[tuple[str, list[tuple[str, str]]]] = []
    current: list[tuple[str, str]] | None = None
    for line in headers_text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            current = []
            pattern = line.strip()
            if pattern.startswith("/"):
                rules.append((pattern, current))
                continue
            address = urlsplit(pattern)
            # A wildcard or placeholder in the hostname would need the host's own matcher.
            if (
                address.scheme != "https"
                or not address.hostname
                or address.netloc.strip("abcdefghijklmnopqrstuvwxyz0123456789.-")
            ):
                raise ValueError(f"Unsupported _headers rule: {pattern}")
            if address.hostname == host:
                rules.append((address.path or "/", current))
            continue
        if current is None:
            raise ValueError(f"Header line before any rule: {line.strip()}")
        name, separator, value = line.strip().partition(":")
        if not separator and not name.startswith("!"):
            raise ValueError(f"Unsupported _headers line: {line.strip()}")
        current.append((name.strip().lower(), value.strip()))
    return tuple((pattern, tuple(headers)) for pattern, headers in rules)


def _matches(pattern: str, path: str) -> bool:
    parts = re.split(r"(\*|:[A-Za-z]\w*)", pattern)
    expression = "".join(
        ".*" if part == "*" else "[^/]+" if part.startswith(":") else re.escape(part)
        for part in parts
    )
    return re.fullmatch(expression, path) is not None


def expected_headers(rules: HeaderRules, path: str) -> dict[str, list[str]]:
    """The headers ``_headers`` gives one request path: every matching rule, in file order.

    Two rules that set the same header send it twice, which is how production answers
    (measured November 29, 2026 on the support return page's two policies).
    """
    out: dict[str, list[str]] = {}
    for pattern, headers in rules:
        if not _matches(pattern, path):
            continue
        for name, value in headers:
            if name.startswith("!"):
                out.pop(name[1:].strip().lower(), None)
            else:
                out.setdefault(name, []).append(value)
    return out


def ruled_headers(rules: HeaderRules, path: str) -> dict[str, list[str]]:
    """What one path must send: its rules' headers, and nothing for a rule-only header.

    A static host never sends ``X-Robots-Tag`` by itself, so on a path no rule gives it to,
    its absence is part of the expectation. (A preview or version address that adds its own
    then shows as a difference, to be accepted by name.)
    """
    sent = expected_headers(rules, path)
    for name in RULE_ONLY_HEADERS:
        sent.setdefault(name, [])
    return sent


def cached_folders(rules: HeaderRules) -> tuple[str, ...]:
    """Folders that ``_headers`` gives a long cache lifetime, at any depth."""
    folders = []
    for pattern, headers in rules:
        match = re.fullmatch(r"/([^*:]+)/\*", pattern)
        for name, value in headers:
            if not match or name != "cache-control":
                continue
            age = re.search(r"max-age=(\d+)", value.lower())
            if "immutable" in value.lower() or (age and int(age.group(1)) >= LONG_LIFETIME_SECONDS):
                folders.append(match.group(1))
    return tuple(dict.fromkeys(folders))


def _suffix(name: str) -> str:
    leaf = name.rsplit("/", 1)[-1]
    return "." + leaf.rsplit(".", 1)[-1].lower() if "." in leaf else ""


def _pick(items: Iterable[str], count: int, seed: str, stratum: str) -> list[str]:
    """A repeatable selection: the same seed always chooses the same addresses.

    Where a stratum has names that need percent-encoding (non-Latin slugs), one of them is
    always included, so that kind of address is never left to chance.
    """

    def rank(names: Iterable[str], label: str) -> list[str]:
        return sorted(
            names, key=lambda item: hashlib.sha256(f"{seed}\0{label}\0{item}".encode()).hexdigest()
        )

    listed = list(items)
    chosen = set(rank(listed, stratum)[:count])
    encoded = [name for name in listed if "%" in address(name)]
    chosen.update(rank(encoded, f"encoded\0{stratum}")[:1])
    return sorted(chosen)


def _stratum(filename: str, routes: PublicRouteModel) -> str:
    route = routes.parse_filename(filename)
    if route is not None:
        return f"{route.locale}/{route.kind}"
    return filename.split("/", 1)[0] if "/" in filename else "(root)"


class _Cases:
    def __init__(self, rules: HeaderRules) -> None:
        self.rules = rules
        self.rows: list[dict[str, Any]] = []
        self.names: set[str] = set()

    def add(
        self,
        group: str,
        label: str,
        path: str,
        sets: Iterable[str],
        *,
        method: str = "GET",
        headers: Mapping[str, str] | None = None,
        expect: Mapping[str, Any] | None = None,
        conditional: bool = False,
    ) -> None:
        name = f"{group}:{label} {method} {path}"
        if name in self.names:
            raise ValueError(f"Duplicate case name: {name}")
        self.names.add(name)
        row: dict[str, Any] = {
            "name": name,
            "group": group,
            "method": method,
            "path": path,
            "sets": sorted(set(sets)),
        }
        if headers:
            row["headers"] = dict(headers)
        if conditional:
            row["conditional"] = True
        if expect:
            # Whatever the status, the answer carries the headers _headers gives its path.
            # These are the values for a host no rule names; a check against a named host
            # works them out again from the file, keeping the forced ones.
            forced = expect.get("headers", {})
            sent = ruled_headers(self.rules, path.split("?", 1)[0])
            row["expect"] = {**expect, "headers": {**sent, **forced}}
            if forced:
                row["expect"]["forced_headers"] = dict(forced)
        self.rows.append(row)


def _legacy_lines(redirects_text: str, generated: Iterable[str]) -> list[tuple[str, str, int]]:
    known = set(generated)
    rows = []
    for raw in redirects_text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line in known:
            continue
        parts = line.split()
        if len(parts) != 3 or not parts[2].isdigit():
            raise ValueError(f"Unsupported redirect line: {raw}")
        rows.append((parts[0], parts[1], int(parts[2])))
    return rows


def _legacy_examples(
    source: str, target: str, pages: Iterable[PageAddress]
) -> list[tuple[str, str]]:
    """Concrete requests for one redirect line, using real pages for a wildcard line."""
    if "*" not in source and ":" not in source:
        return [(source, target)]
    if not source.endswith("/*") or not target.endswith("/:splat") or ":" in source:
        raise ValueError(f"Unsupported redirect pattern: {source} {target}")
    prefix = target[: -len(":splat")]
    rests = [
        page.canonical[len(prefix) :]
        for page in pages
        if page.canonical.startswith(prefix) and page.canonical != prefix
    ]
    if not rests:
        raise ValueError(f"No published page exercises the redirect line {source} {target}")
    # One plain address and one that needs percent-encoding, where the release has each.
    plain = [rest for rest in rests if "%" not in rest][:1]
    encoded = [rest for rest in rests if "%" in rest][:1]
    return [(source[:-1] + rest, prefix + rest) for rest in (*plain, *encoded)]


def build_cases(
    inventory: Inventory,
    *,
    redirects_text: str,
    headers_text: str,
    routes: PublicRouteModel,
    seed: str,
    per_stratum: int = 40,
    aliases_per_stratum: int = 10,
    variants_per_stratum: int = 4,
) -> dict[str, Any]:
    """Every comparison case for one release, as a JSON-ready document."""
    if min(per_stratum, aliases_per_stratum, variants_per_stratum) < 1 or not seed:
        raise ValueError("Sampling needs a seed and positive counts")
    pages = page_addresses(inventory, routes)
    by_file = {page.filename: page for page in pages}
    rules = header_rules(headers_text)
    cases = _Cases(rules)
    token = "zz-missing-" + hashlib.sha256(f"{seed}\0missing".encode()).hexdigest()[:10]
    if any(token in name for name in inventory):
        raise ValueError("The missing-address token names a published file")
    both = (SWEEP, SAMPLE)
    only = (SAMPLE,)

    def served(name: str) -> dict[str, Any]:
        row = inventory[name]
        return {"status": 200, "sha256": row["sha256"], "bytes": row["bytes"]}

    # A missing address answers 404 with the release's 404 page and is never stored,
    # whatever lifetime its folder gives the files that do exist.
    missing: dict[str, Any] = {"status": 404, "headers": {"cache-control": ["no-store"]}}
    missing_head = dict(missing)
    if NOT_FOUND_PAGE in inventory:
        missing = {**missing, **inventory[NOT_FOUND_PAGE]}

    strata: dict[str, list[str]] = {}
    for name in inventory:
        if name not in CONFIGURATION:
            strata.setdefault(_stratum(name, routes), []).append(name)
    absent = sorted(
        {f"{locale}/{kind}" for locale in routes.locales for kind in routes.kinds} - set(strata)
    )
    if absent:
        raise ValueError(f"No published page under {', '.join(absent)}")
    sampled: set[str] = set()
    varied: set[str] = set()
    for stratum, names in sorted(strata.items()):
        if stratum == "(root)":
            # The root holds one of everything, so it is taken whole and varied per file type.
            sampled.update(names)
            for suffix in sorted({_suffix(name) for name in names}):
                same = [name for name in names if _suffix(name) == suffix]
                varied.update(_pick(same, 1, seed, f"variants\0(root)\0{suffix}"))
            continue
        chosen = _pick(names, per_stratum, seed, stratum)
        sampled.update(chosen)
        varied.update(_pick(chosen, variants_per_stratum, seed, f"variants\0{stratum}"))

    # 1. Every file and every page once.
    for name in sorted(inventory):
        if name in CONFIGURATION:
            cases.add("special", "configuration", address(name), both, expect=missing)
            continue
        sets = both if name in sampled else (SWEEP,)
        page = by_file.get(name)
        if page is None:
            cases.add("file", "file", address(name), sets, expect=served(name))
        else:
            cases.add("page", "page", page.canonical, sets, expect=served(name))

    # 2. Alternative forms of page addresses. The sweep asks every form of every page. The
    #    sample asks every form of the unrouted pages and of a selection of routed pages per
    #    language and kind, because one set of rules answers all of those.
    in_sample = {page.filename for page in pages if not page.routed}
    full_variants = set(in_sample)
    for stratum, names in sorted(strata.items()):
        routed = [name for name in names if name in by_file and by_file[name].routed]
        chosen = _pick(routed, aliases_per_stratum, seed, f"aliases\0{stratum}")
        in_sample.update(chosen)
        full_variants.update(_pick(chosen, 2, seed, f"alias-variants\0{stratum}"))
    for page in pages:
        group = "routed-alias" if page.routed else "alias"
        sets = both if page.filename in in_sample else (SWEEP,)
        for alias in page.aliases:
            expect = {"status": PERMANENT, "location": page.canonical}
            cases.add(group, "form", alias, sets, expect=expect)
            if page.filename in full_variants:
                queried = {"status": PERMANENT, "location": page.canonical + QUERY}
                cases.add(group, "query", alias + QUERY, both, expect=queried)
                cases.add(group, "head", alias, both, method="HEAD", expect=expect)
                # Only GET and HEAD are redirected; what POST gets is the host's own answer.
                cases.add(group, "post", alias, only, method="POST")

    # 3. Redirect lines that are not alias lines: real requests, with and without a query.
    for source, target, status in _legacy_lines(redirects_text, redirect_lines(pages)):
        for request, location in _legacy_examples(source, target, pages):
            expect = {"status": status, "location": location}
            cases.add("legacy", "line", request, both, expect=expect)
            queried = {"status": status, "location": location + QUERY}
            cases.add("legacy", "query", request + QUERY, both, expect=queried)
            if request.endswith("/") and request != "/":
                cases.add("legacy", "no-slash", request[:-1], only)

    # 4. Addresses that do not exist, at each depth and under each long-lived folder, with
    #    every file type that folder really holds (hosts cache some types and not others).
    for path in (f"/{token}", f"/{token}/", f"/{token}.json", f"/{token}.html"):
        cases.add("missing", "root", path, both, expect=missing)
    cases.add("missing", "root", f"/{token}/{token}.json", both, expect=missing)
    cases.add("missing", "root-head", f"/{token}.json", both, method="HEAD", expect=missing_head)
    cases.add("missing", "root-post", f"/{token}.json", only, method="POST")
    folders = cached_folders(rules)
    for folder in folders:
        held = sorted({_suffix(name) for name in inventory if name.startswith(f"{folder}/")})
        for suffix in held or [".json"]:
            path = f"/{address(folder)[1:]}/{token}{suffix}"
            cases.add("missing", "long-lived", path, both, expect=missing)
            cases.add("missing", "long-lived-head", path, both, method="HEAD", expect=missing_head)
            cases.add("missing", "long-lived-post", path, only, method="POST")
    for locale in routes.locales:
        cases.add("missing", "locale", f"/{locale}/{token}/", both, expect=missing)
        for path in (f"/{locale}", f"/{locale}/"):
            cases.add("edge", "locale-root", path, only)
        for kind in routes.kinds:
            base = f"/{locale}/{kind}/{token}"
            cases.add("missing", "routed", f"{base}/", both, expect=missing)
            # Around a routed folder a host may redirect before it answers 404, so these
            # carry no expectation of their own and are judged against the other host.
            for label, path in (
                ("missing-no-slash", base),
                ("missing-index-html", f"{base}/index.html"),
                ("missing-index", f"{base}/index"),
                ("missing-index-slash", f"{base}/index/"),
                ("missing-nested-index-html", f"{base}/extra/index.html"),
                ("missing-nested-no-slash", f"{base}/extra"),
                ("listing", f"/{locale}/{kind}/"),
                ("listing-no-slash", f"/{locale}/{kind}"),
                ("listing-index-html", f"/{locale}/{kind}/index.html"),
                ("listing-index", f"/{locale}/{kind}/index"),
                ("listing-index-slash", f"/{locale}/{kind}/index/"),
            ):
                cases.add("edge", label, path, only)

    # 5. Request variants on a few addresses per stratum. Only in the sample.
    for name in sorted(varied):
        page = by_file.get(name)
        path = page.canonical if page else address(name)
        expect = served(name)
        cases.add("variant", "head", path, only, method="HEAD", expect={"status": 200})
        cases.add("variant", "query", path + QUERY, only, expect=expect)
        for encoding in ENCODINGS:
            headers = {"Accept-Encoding": encoding}
            cases.add("variant", f"accept-{encoding}", path, only, headers=headers, expect=expect)
        cases.add("variant", "conditional", path, only, expect=expect, conditional=True)
        cases.add("variant", "range", path, only, headers={"Range": "bytes=0-99"})
        cases.add("variant", "post", path, only, method="POST")
        if path.upper() != path:
            cases.add("variant", "upper-case", path.upper(), only)
        if page is not None and page.routed:
            cases.add("variant", "double-slash", path + "/", only)
            cases.add("variant", "double-slash-index", path + "/index.html", only)
            cases.add("variant", "html-suffix", path[:-1] + ".html", only)
            cases.add("variant", "extra-segment", f"{path}{token}/", only)
            cases.add("variant", "extra-segment-no-slash", f"{path}{token}", only)

    counts: dict[str, dict[str, int]] = {}
    for row in cases.rows:
        for name in row["sets"]:
            group = counts.setdefault(name, {})
            group[row["group"]] = group.get(row["group"], 0) + 1
    return {
        "schema": SCHEMA,
        "seed": seed,
        "parameters": {
            "per_stratum": per_stratum,
            "aliases_per_stratum": aliases_per_stratum,
            "variants_per_stratum": variants_per_stratum,
        },
        "inventory": {
            "files": len(inventory),
            "pages": len(pages),
            "routed_pages": sum(page.routed for page in pages),
            "long_lived_folders": list(folders),
            "strata": sorted(strata),
        },
        "counts": {name: dict(sorted(group.items())) for name, group in sorted(counts.items())},
        # Kept whole so a check can apply the rules written for the host it is checking.
        "headers_text": headers_text,
        "cases": cases.rows,
    }
