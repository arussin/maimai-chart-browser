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


def redirect_lines(pages: Iterable[PageAddress]) -> tuple[str, ...]:
    """Exact ``_redirects`` lines that keep the aliases of unrouted pages permanent."""
    lines = tuple(
        f"{alias} {page.canonical} {PERMANENT}"
        for page in pages
        if not page.routed
        for alias in page.aliases
    )
    if len(lines) > MAX_STATIC_REDIRECTS:
        raise ValueError(f"{len(lines)} redirect lines exceed the limit of {MAX_STATIC_REDIRECTS}")
    for line in lines:
        if len(line) > MAX_REDIRECT_LINE_CHARACTERS or len(line.split(" ")) != 3:
            raise ValueError(f"Redirect line cannot be written safely: {line[:120]}")
    return lines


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
    # http.host is lower case and carries no port, so anything else would never match.
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", host):
        raise ValueError("Invalid host for zone rules")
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
