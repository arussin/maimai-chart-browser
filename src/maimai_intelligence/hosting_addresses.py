"""Address forms one static release answers, derived from its file list.

A static host serves each page at one canonical address and redirects the other forms of
that address to it: ``/x.html`` and ``/x/`` for a flat page, and ``/dir``, ``/dir/index.html``,
``/dir/index`` and ``/dir/index/`` for a folder page. Cloudflare Pages redirects them
permanently (308). A Worker with static assets redirects them temporarily (307) unless a line
in ``_redirects`` or a zone redirect rule answers first.

Everything here is derived from the release's file list, so the redirect lines, the zone rules
and the comparison cases cannot drift from the files that are published.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote

from .route_model import PublicRouteModel

# Cloudflare's documented limits for one _redirects file.
MAX_STATIC_REDIRECTS = 2000
MAX_REDIRECT_LINE_CHARACTERS = 1000
PERMANENT = 308


def address(filename: str) -> str:
    """The request path that names a release file exactly."""
    return "/" + quote(filename, safe="/")


@dataclass(frozen=True)
class PageAddress:
    """One published page: its file, its canonical address and the forms that redirect to it."""

    filename: str
    canonical: str
    aliases: tuple[str, ...]
    # True for a locale/kind page. There are thousands of these, so their aliases are
    # answered by zone rules, not by one line each.
    routed: bool


def page_addresses(filenames: Iterable[str], routes: PublicRouteModel) -> tuple[PageAddress, ...]:
    """Every HTML page in a release with the alternative forms a static host redirects.

    Raises ValueError where two files would claim the same address, because the host's
    answer for that address is then not determined by this model.
    """
    names = sorted(set(filenames))
    routed_folders = tuple(
        f"{locale}/{kind}/" for locale in routes.locales for kind in routes.kinds
    )
    # Every address a request can name, and the file that answers it. A second claim on
    # any of them means the host's answer is no longer decided by this model.
    claims = {address(name): name for name in names if not name.endswith(".html")}
    pages: list[PageAddress] = []
    for name in names:
        if not name.endswith(".html"):
            continue
        folder, _, leaf = name.rpartition("/")
        if leaf == ".html":
            raise ValueError(f"{name} has no page name")
        prefix = address(folder) + "/" if folder else "/"
        if leaf == "index.html":
            canonical = prefix
            aliases = [f"{prefix}index.html", f"{prefix}index", f"{prefix}index/"]
            if folder:
                aliases.insert(0, prefix[:-1])
        else:
            canonical = address(name[: -len(".html")])
            aliases = [address(name), canonical + "/"]
        routed = routes.parse_filename(name) is not None
        if not routed and name.startswith(routed_folders):
            # The zone rules answer every address under these folders as a routed page.
            raise ValueError(f"{name} is not a routed page but sits in a routed folder")
        for claim in (canonical, *aliases):
            if claim in claims:
                raise ValueError(f"{name} and {claims[claim]} claim the same address: {claim}")
            claims[claim] = name
        pages.append(PageAddress(name, canonical, tuple(aliases), routed))
    return tuple(pages)


def alias_lines(pages: Iterable[PageAddress]) -> tuple[str, ...]:
    """One permanent redirect for each alternative form of every unrouted page."""
    return tuple(
        f"{alias} {page.canonical} {PERMANENT}"
        for page in pages
        if not page.routed
        for alias in page.aliases
    )


def redirect_lines(pages: Iterable[PageAddress]) -> tuple[str, ...]:
    """Exact ``_redirects`` lines that keep the aliases of unrouted pages permanent."""
    lines = alias_lines(pages)
    if len(lines) > MAX_STATIC_REDIRECTS:
        raise ValueError(f"{len(lines)} redirect lines exceed the limit of {MAX_STATIC_REDIRECTS}")
    for line in lines:
        if len(line) > MAX_REDIRECT_LINE_CHARACTERS or len(line.split(" ")) != 3:
            raise ValueError(f"Redirect line cannot be written safely: {line[:120]}")
    return lines


# The generated lines sit between these two comment lines at the top of _redirects, so they
# can be told apart from the hand-kept lines and replaced as a whole. Cloudflare reads a
# line starting with # as a comment, and asks for static lines before wildcard ones.
ALIAS_BLOCK_START = "# Alternative page addresses, generated from the file list. Do not edit."
ALIAS_BLOCK_END = "# End of generated alternative page addresses."
MAX_DYNAMIC_REDIRECTS = 100
_DAMAGED = "The generated block in _redirects is damaged"


def split_redirects(text: str) -> tuple[tuple[str, ...] | None, str]:
    """The generated block of a ``_redirects`` file, if it has one, and the rest of it.

    The markers must be exact lines with LF endings, the first of them the file's first
    line. Anything that only resembles them is refused, not read as "no block".
    """
    lines = text.split("\n")
    loose = [line.strip() for line in lines]
    if ALIAS_BLOCK_START not in loose and ALIAS_BLOCK_END not in loose:
        return None, text
    exact = (lines.count(ALIAS_BLOCK_START), lines.count(ALIAS_BLOCK_END))
    resembling = (loose.count(ALIAS_BLOCK_START), loose.count(ALIAS_BLOCK_END))
    if exact != (1, 1) or resembling != (1, 1) or lines[0] != ALIAS_BLOCK_START or "\r" in text:
        raise ValueError(_DAMAGED)
    end = lines.index(ALIAS_BLOCK_END)
    return tuple(lines[1:end]), "\n".join(lines[end + 1 :])


def _source_matches(pattern: str, path: str) -> bool:
    """Whether a wildcard or placeholder source in ``_redirects`` would match a path."""
    parts = re.split(r"(\*|:[A-Za-z]\w*)", pattern)
    expression = "".join(
        ".*" if part == "*" else "[^/]+" if part.startswith(":") else re.escape(part)
        for part in parts
    )
    return re.fullmatch(expression, path) is not None


def compose_redirects(rest: str, generated: Iterable[str] | None) -> str:
    """A ``_redirects`` file: the generated block first, when there is one, then the rest.

    With no block the rest is returned exactly as given. With one, the whole file is held
    to the host's rules: LF endings, the limits on lines, no source written twice, and no
    generated line that would answer before a wildcard line that answers its address today.
    """
    if split_redirects(rest)[0] is not None:
        raise ValueError("The hand-kept part of _redirects already holds a generated block")
    if generated is None:
        return rest
    if "\r" in rest:
        raise ValueError("_redirects must use LF line endings")
    block = tuple(generated)
    for line in block:
        parts = line.split(" ")
        if (
            len(parts) != 3
            or not all(parts)
            or any(char in line for char in "\r\n\t#*")
            or not parts[0].startswith("/")
            or ":" in parts[0]
            or not parts[2].isdigit()
        ):
            raise ValueError(f"Not a generated redirect line: {line[:80]!r}")
    written = [line.split("#", 1)[0] for line in rest.split("\n")]
    kept = [line.split() for line in written if line.strip()]
    sources = [line.split(" ", 1)[0] for line in block]
    repeated = {source for source in sources if sources.count(source) > 1}
    repeated |= set(sources) & {parts[0] for parts in kept}
    if repeated:
        raise ValueError(f"A redirect source is written twice: {sorted(repeated)[:3]}")
    wildcards = [parts[0] for parts in kept if "*" in parts[0] or ":" in parts[0]]
    for source in sources:
        for pattern in wildcards:
            if _source_matches(pattern, source):
                raise ValueError(f"{source} would answer before the wildcard line {pattern}")
    static = len(block) + len(kept) - len(wildcards)
    if static > MAX_STATIC_REDIRECTS or len(wildcards) > MAX_DYNAMIC_REDIRECTS:
        raise ValueError("_redirects would exceed the limits on redirect lines")
    if any(len(line.strip()) > MAX_REDIRECT_LINE_CHARACTERS for line in (*block, *written)):
        raise ValueError("A redirect line is longer than the host accepts")
    # The hand-kept part follows the block byte for byte.
    return "\n".join((ALIAS_BLOCK_START, *block, ALIAS_BLOCK_END)) + "\n" + rest


def _require_rule_host(host: str) -> None:
    # http.host is lower case and carries no port, so anything else would never match.
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", host):
        raise ValueError("Invalid host for zone rules")


@dataclass(frozen=True)
class ZoneHeaderRule:
    """One response-header rule for the zone: a header set on the answers that match."""

    ref: str
    description: str
    expression: str
    header: str
    value: str


def missing_address_header_rule(host: str) -> ZoneHeaderRule:
    """The rule that keeps a missing address from being stored by a browser.

    A Worker with static assets gives a missing address the cache lifetime of its folder, so
    a file asked for before it is published answers 404 with a one-year lifetime, and that
    browser keeps the 404 after the file exists. Pages answers ``no-store``. This rule gives
    every 404 on the hostname ``no-store``, whichever part of the site answered it.
    """
    _require_rule_host(host)
    return ZoneHeaderRule(
        "missing_address_no_store",
        "A missing address is never stored",
        f'(http.host eq "{host}" and http.response.code eq 404)',
        "Cache-Control",
        "no-store",
    )


@dataclass(frozen=True)
class ZoneRedirectRule:
    """One single-redirect rule for the zone, in Cloudflare's rules language."""

    ref: str
    description: str
    expression: str
    target: str
    status_code: int = PERMANENT
    preserve_query_string: bool = True


def zone_redirect_rules(host: str, routes: PublicRouteModel) -> tuple[ZoneRedirectRule, ...]:
    """Rules that keep the aliases of locale/kind pages permanent.

    Order matters: the first rule that matches answers. Only GET and HEAD are redirected so
    that other methods keep the static host's own answer. The rules rely on two facts the
    release checks hold: a published slug never contains a dot, and is never ``index``.
    """
    _require_rule_host(host)
    path = "http.request.uri.path"
    folders = " or ".join(
        f'starts_with({path}, "/{locale}/{kind}/")'
        for locale in routes.locales
        for kind in routes.kinds
    )
    scope = f'http.host eq "{host}" and http.request.method in {{"GET" "HEAD"}} and ({folders})'

    def rule(ref: str, description: str, condition: str, target_path: str) -> ZoneRedirectRule:
        return ZoneRedirectRule(
            ref,
            description,
            f"({scope} and {condition})",
            f'concat("https://", http.host, {target_path})',
        )

    return (
        rule(
            "page_index_html",
            "Page address ending /index.html to its folder",
            f'ends_with({path}, "/index.html")',
            f"substring({path}, 0, -10)",
        ),
        rule(
            "page_index_slash",
            "Page address ending /index/ to its folder",
            f'ends_with({path}, "/index/")',
            f"substring({path}, 0, -6)",
        ),
        rule(
            "page_index",
            "Page address ending /index to its folder",
            f'ends_with({path}, "/index")',
            f"substring({path}, 0, -5)",
        ),
        rule(
            "page_trailing_slash",
            "Page address without its trailing slash",
            f'not ends_with({path}, "/") and not {path} contains "."',
            f'{path}, "/"',
        ),
    )
