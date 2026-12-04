"""Assemble an interface-only maimai.party release over the previous release.

Derived from the reviewed ``prepare-publication.py`` that assembled the release
uploaded on October 20, 2026 (commit 2e56402). The assembly steps and the byte
checks are the same. What changed, at Adam's decision on November 22, 2026:

* The hand-gathered capacity review, hosting readback and storage survey are
  replaced by automated checks: a hosting check read from the Cloudflare API,
  the 100,000-file and 25 MiB limits, the live manifest, and free disk space.
* The complete tree is written once, to ``public``, instead of a review copy
  followed by a second assembled copy.
* Authored shell templates must be unchanged since the previous release. A
  release that changes them needs the maintained shell preparation instead.

Both interface and data releases retain a one-default-catalog ``planner-input``.
Catalog bytes and the complete production manifest come from the verified base
``public`` tree, which may advertise many catalogs. Intermediate one-catalog
resource snapshots are not published when sealing to that complete manifest.

Header changes require --allow-headers-change; a changed _redirects requires
--allow-redirects-change, which is also how the generated block of alternative page
addresses is first added; sitemap changes require an explicit --release-date. Dates
are finalized against the preceding public tree after the production reseal.
Receipts have no generation timestamp; the clock is used only to enforce the real
hosting evidence's existing one-hour freshness gate.

It never uploads, deploys, changes an account or deletes anything. It refuses to
write into an existing release folder. Run with ``-B``.
"""

from __future__ import annotations

import argparse
import difflib
import gzip
import hashlib
import json
import os
import shutil
import stat
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

MAX_FILE = 25 * 1024**2
PAID_FILES = 100_000
DEFAULT_FILES = 20_000
WORKER_CONFIGURATION_FILES = 2
HOSTING_SCHEMAS = ("maimai-hosting-check-1", "maimai-hosting-check-2")
# Past these shares of a limit, a release says so. A release over a limit is refused.
FILES_WARNING, FILE_BYTES_WARNING = 0.8, 0.9
# A Worker with static assets publishes whatever is in the folder. Pages leaves some of
# these out of an upload by itself (node_modules, .git, .DS_Store) and treats others as
# code or routing (_worker.js, _routes.json), so one release would behave differently on
# the two hosts. The one dot folder with a public purpose is allowed, at the top only.
UNPUBLISHABLE = ("node_modules",)
PUBLISHABLE_DOT_FOLDERS = (".well-known",)
PAGES_ONLY_FILES = ("_worker.js", "_routes.json")
FREE_RESERVE = 30 * 1024**3
LIVE_MANIFEST = "https://maimai.party/manifest.json"
DATA = (
    "catalog-parts/",
    "catalog-index/",
    "catalog-index-parts/",
    "chart-details/",
    "song-catalog/",
    "song-catalog-index/",
    "integration/",
    "media/",
)
IMMUTABLE = (*DATA, "browser/", "browser-resources/")
# _redirects is guarded separately: its hand-kept lines are preserved by release_redirects,
# and any change to the file needs --allow-redirects-change.
PRESERVED = ("manifest.json", "permalinks.json", "robots.txt")
# What marks a staging site (``prepare_staging_site.py``): the staging browser build's
# own receipt in its planner input, and the schema of its record.
STAGING_BROWSER_RECEIPT = "staging-build.json"
STAGING_SITE_SCHEMA = "maimai-staging-site-1"
BRAND_INPUTS = ("favicon.ico", "og-image.png")
SHELL_INPUTS = (
    "challenge-review.html",
    "settings-menu.html",
    "site-brand.html",
    "creator-support.html",
    "analytics-controls.html",
    "support-footer.html",
    "favicon.html",
)
STYLE_INPUTS = (
    "challenge-review.css",
    "localization.css",
    "chart-visuals.css",
    "pattern-lessons.css",
    "chart-overview.css",
    "chart-filters.css",
    "support-footer.css",
    "support-checkout.css",
    "site-brand.css",
    "analytics.css",
    "player-data.css",
    "player-artwork.css",
)
GIT = "git"
SOURCE = Path()


def require(value, message):
    if not value:
        raise ValueError(message)


def now():
    return datetime.now(UTC)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def fingerprint(raw):
    return {"bytes": len(raw), "sha256": sha(raw)}


_PLAIN_DIRECTORIES: set[str] = set()


def checked(path):
    path = Path(os.path.abspath(path))
    require(not str(path).startswith("\\\\"), "Use an ordinary local path")
    for part in (path, *path.parents):
        key = str(part)
        # A directory already seen to be an ordinary directory in this run is not
        # re-examined for every file beneath it. Files are always examined.
        if key in _PLAIN_DIRECTORIES:
            break
        if not part.exists() and not part.is_symlink():
            continue
        info = part.lstat()
        require(
            not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_reparse_tag", 0) & 0x20000000,
            "Filesystem redirects are not permitted: " + str(part),
        )
        if stat.S_ISDIR(info.st_mode):
            _PLAIN_DIRECTORIES.add(key)
    return path.resolve()


def relative(name):
    require(
        isinstance(name, str) and bool(name) and not any(c in name for c in '\\:%?#*"<>|'),
        "Invalid artifact path",
    )
    require(
        all(p and p not in (".", "..") and not p.endswith((" ", ".")) for p in name.split("/")),
        "Invalid artifact path",
    )
    return name


def raw_file(path, limit=MAX_FILE):
    path = checked(path)
    require(path.is_file(), "Expected a regular file: " + str(path))
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, "Input exceeds its read limit: " + str(path))
    return raw


def read(path, limit=MAX_FILE):
    return json.loads(raw_file(path, limit).decode("utf-8-sig"))


def save(path, value):
    path = checked(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def files(root):
    root = checked(root)
    require(root.is_dir(), "Expected an artifact directory: " + str(root))
    result = {}
    for folder, directories, names in os.walk(root, followlinks=False):
        for name in directories:
            checked(Path(folder) / name)
        for name in names:
            path = checked(Path(folder) / name)
            require(path.is_relative_to(root), "Artifact path escaped its root")
            result[relative(path.relative_to(root).as_posix())] = path
    return result


def inventory(root):
    return {name: fingerprint(raw_file(path)) for name, path in files(root).items()}


def verify(root, expected):
    actual = files(root)
    require(set(actual) == set(expected), "Artifact file set changed: " + str(root))
    for name, path in actual.items():
        require(fingerprint(raw_file(path)) == expected[name], "Artifact bytes changed: " + name)


def git(*args):
    # Fixed read-only Git commands against the named checkout.
    return subprocess.check_output([GIT, "-C", str(SOURCE), *args])  # noqa: S603


def bind_source(expected_commit):
    require(
        git("rev-parse", "HEAD").decode().strip() == expected_commit,
        "Source HEAD is not the expected commit",
    )
    require(not git("status", "--porcelain=v1").strip(), "Release source is not clean")
    # Git reports a file as unmodified even when its working copy has CRLF line
    # endings and the committed bytes have LF. Packaged files are copied raw, so
    # such a copy changes checksums and every page that links the file. Found on
    # November 22, 2026: one CRLF stylesheet changed 8,610 song pages.
    for line in git("ls-files", "--eol", "--", "src").decode().splitlines():
        info, _, name = line.partition("\t")
        index, working = info.split()[:2]
        require(
            index.removeprefix("i/") == working.removeprefix("w/"),
            "Working copy line endings differ from the committed bytes: " + name,
        )


def is_staging_site(base):
    """Whether a release folder is a staging site. Either mark is enough, so a folder
    that has lost one of them is still known for what it is."""
    marker = base / "planner-input" / STAGING_BROWSER_RECEIPT
    if marker.exists() or marker.is_symlink():
        return True
    record = base / "preparation.json"
    if not record.exists() and not record.is_symlink():
        return False
    value = read(record)
    return isinstance(value, dict) and value.get("schema") == STAGING_SITE_SCHEMA


def baseline(base, *, staging=False):
    """The previous release's full inventory, verified against its files on disk. A
    staging site (``prepare_staging_site.py``) is a base for another staging site only:
    its pages, browser files and ``_headers`` are not production's."""
    require(
        staging or not is_staging_site(base),
        "The base is a staging site; a production release is built on a production release",
    )
    for candidate in (base / "inventory.json.gz", base / "review" / "inventory.json.gz"):
        if candidate.is_file():
            with gzip.open(candidate, "rb") as stream:
                raw = stream.read(16 * 1024**2 + 1)
            break
    else:
        raise ValueError("Previous release has no recorded inventory")
    require(len(raw) <= 16 * 1024**2, "Recorded inventory is too large")
    rows = json.loads(raw)
    verify(base / "public", rows)
    preparation = base / "preparation.json"
    receipt = read(preparation) if preparation.is_file() else {}
    recorded = receipt.get("web_analytics", {}) if isinstance(receipt, dict) else None
    require(isinstance(recorded, dict), "Invalid Web Analytics preparation record")
    kept = recorded.get("kept_approved_pages", [])
    require(
        isinstance(kept, list) and all(isinstance(name, str) for name in kept),
        "Invalid kept Web Analytics page list",
    )
    # Which pages were kept from the base is known here only from the record, and the
    # record is a file like any other. The sitemaps were written by the same source
    # and list every page it generated, so a page they list was never a kept one.
    require(
        not set(kept) & sitemap_pages(base / "public", rows),
        "A page the Web Analytics record calls kept is listed in the release's sitemaps",
    )
    analytics = analytics_record(base / "public", rows, regenerated=rows.keys() - set(kept))
    if "web_analytics" in receipt or analytics["enabled"] or analytics["kept_approved_other_token"]:
        require(
            analytics == receipt.get("web_analytics"),
            "Web Analytics preparation record differs from the release",
        )
    return rows, sha(raw), read(base / "public" / "manifest.json"), analytics


def sitemap_pages(public, names):
    """The file of every page a release's own sitemaps list."""
    from urllib.parse import unquote, urlsplit

    namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    pages = set()
    for name in names:
        if not (name.startswith("sitemap") and name.endswith(".xml")):
            continue
        tree = ET.fromstring(raw_file(public / name))  # noqa: S314 -- a verified release's own
        for node in tree.findall(namespace + "url"):
            path = unquote(urlsplit(node.findtext(namespace + "loc") or "").path).lstrip("/")
            pages.add(path + "index.html" if path == "" or path.endswith("/") else path)
    return pages


def analytics_record(public, names, *, regenerated=None):
    from maimai_intelligence.web_analytics import page_token, verify_pages

    index = raw_file(public / "index.html")
    token = page_token(index)
    return verify_pages(
        names,
        lambda name: index if name == "index.html" else raw_file(public / name),
        token,
        regenerated=regenerated,
    )


def analytics_choice(args, base, current):
    """Omission inherits the verified base; enable/rotate/disable is always explicit."""
    from maimai_intelligence.web_analytics import page_token, validate_token

    receipt = read(base / "preparation.json") if (base / "preparation.json").is_file() else {}
    require(
        not current["enabled"] or receipt.get("web_analytics") == current,
        "Tagged base has no matching Web Analytics preparation record; cannot inherit it",
    )
    token = getattr(args, "web_analytics_token", None)
    disable = getattr(args, "without_web_analytics", False)
    require(type(disable) is bool, "without_web_analytics must be a boolean")
    require(not (disable and token is not None), "Choose a token or --without-web-analytics")
    if token is not None:
        return validate_token(token)
    return None if disable else page_token(raw_file(base / "public" / "index.html"))


def analytics_arguments(parser):
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument(
        "--web-analytics-token", help="Explicit 32 lowercase hex token; omission inherits the base"
    )
    choice.add_argument(
        "--without-web-analytics", action="store_true", help="Explicitly remove build-time tags"
    )


def live_manifest():
    request = urllib.request.Request(
        LIVE_MANIFEST,
        headers={
            "User-Agent": "Maimai-Verification/1 (owner release check)",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(request, timeout=40) as response:  # noqa: S310 -- fixed HTTPS URL
        return response.read(8 * 1024**2)


def hosting_check(path, base_deployment):
    """Validate the supplied Pages observation; this does not read the account."""
    from scripts import site_worker

    check = read(path)
    # The second form also reads the site Worker; the driver checks that part.
    require(check.get("schema") in HOSTING_SCHEMAS, "Unexpected hosting check")
    require(site_worker.release_context(check)[0] == "both-hosts", "Unexpected hosting mode")
    observed = site_worker.moment(check.get("observed_at"))
    require(
        0 <= (now() - observed).total_seconds() <= 3600,
        "Refresh the hosting check; maximum age is one hour",
    )
    require(
        check["project"] == "maimai-party" and check["source"] == "direct-upload",
        "Unexpected Pages project",
    )
    require(
        check["zone_plan"] == "Pro Website",
        "The zone is no longer on the plan that permits this many files",
    )
    require(
        check["pages_wrangler_major_version"] == "4",
        "The Pages upload setting for large releases differs",
    )
    require(
        check["production_deployment"] == base_deployment,
        "Production is not the release this candidate is built on",
    )
    return check


def preparation_hosting(args, base):
    """Keep legacy preparation unchanged; Worker-only gates apply even without a driver."""
    from scripts import site_worker

    mode, _ = site_worker.release_context(vars(args))
    if mode == "both-hosts":
        require(getattr(args, "base_deployment", None), "both-hosts requires base_deployment")
        require(
            getattr(args, "transition_acceptance", None) is None,
            "Transition acceptance is only for worker-only preparation",
        )
        return hosting_check(args.hosting_check, args.base_deployment), None
    require(
        all(getattr(args, name, None) is None for name in ("base_deployment", "preview_branch")),
        "worker-only rejects Pages inputs: base_deployment and preview_branch",
    )
    require(
        getattr(args, "observed_manifest", None) is not None,
        "worker-only requires observed_manifest",
    )
    require(
        getattr(args, "transition_acceptance", None) is not None,
        "worker-only requires transition_acceptance",
    )
    worker = getattr(args, "worker", None)
    if isinstance(worker, (str, Path)):
        worker, _ = site_worker.read_once(checked(worker), closed=True)
    hosting = site_worker.worker_only_hosting(checked(args.hosting_check), worker, now())
    preparation, rows = site_worker.worker_base(base, worker)
    acceptance = site_worker.transition_acceptance(
        checked(args.transition_acceptance), base, worker, preparation, now()
    )
    return hosting, {
        "worker": worker,
        "transition_acceptance_sha256": acceptance,
        "files": len(rows),
    }


def worker_only_receipt(receipt, context):
    if context is not None:
        receipt["schema"] = receipt["schema"].removesuffix("1") + "2"
        del receipt["base_deployment"]
        receipt.update(
            base_version=context["worker"]["base_version"],
            release_mode="worker-only",
            environment="production",
            worker=context["worker"],
            transition_acceptance_sha256=context["transition_acceptance_sha256"],
            remaining_gates=[
                "Worker version upload and checks",
                "Adam's approval before production",
                "Worker deployment and checks",
                "Worker-only retention",
            ],
        )


def preparation_arguments(parser):
    parser.add_argument(
        "--release-mode", choices=("both-hosts", "worker-only"), default="both-hosts"
    )
    parser.add_argument("--environment", choices=("production",), default="production")
    parser.add_argument(
        "--worker",
        type=Path,
        help="Worker-only target JSON: name, account_id, zone_id, base_version",
    )
    parser.add_argument("--transition-acceptance", type=Path)


def parse_preparation_arguments(parser):
    args = parser.parse_args()
    if args.release_mode == "both-hosts" and (
        args.worker is not None or args.transition_acceptance is not None
    ):
        parser.error("--worker and --transition-acceptance require --release-mode worker-only")
    if args.release_mode == "both-hosts" and args.base_deployment is None:
        parser.error("the following arguments are required: --base-deployment")
    return args


def observed_manifest(args, hosting):
    """Use an explicitly supplied observation offline, or the legacy live read."""
    path = getattr(args, "observed_manifest", None)
    require(
        hosting.get("schema") != "maimai-hosting-check-3" or path is not None,
        "worker-only requires observed_manifest; no network fallback",
    )
    if path is None:
        return live_manifest()
    raw = raw_file(path, 8 * 1024**2)
    require(
        hosting.get("live_manifest_sha256") == sha(raw),
        "Saved manifest must be bound by live_manifest_sha256 in the fresh hosting check",
    )
    return raw


def require_publishable(names):
    """No dependency folder, no file or folder that begins with a dot other than a top-level
    ``.well-known`` folder, and none of the files Pages treats as code. Pages skips
    ``.git``, ``.DS_Store`` and ``node_modules`` when it uploads; a Worker would publish
    them, and they would count toward its file limit."""
    for name in names:
        parts = name.split("/")
        # At the top only, as a file or as a folder: Pages gives the name no meaning deeper.
        require(
            parts[0].lower() not in PAGES_ONLY_FILES,
            "Pages would run or obey this file and a Worker would publish it: " + name,
        )
        for index, part in enumerate(parts):
            allowed = index == 0 and len(parts) > 1 and part in PUBLISHABLE_DOT_FOLDERS
            require(
                part.lower() not in UNPUBLISHABLE and (not part.startswith(".") or allowed),
                "A release may not hold this path; a Worker would publish it as it is: " + name,
            )


def headroom(rows):
    """How much of each hosting limit a release uses, with a warning near a limit. The
    limits are the same on Pages and on a Worker: 100,000 files, 25 MiB for one file."""
    largest = max(rows, key=lambda name: (rows[name]["bytes"], name))
    files_used = len(rows) / PAID_FILES
    bytes_used = rows[largest]["bytes"] / MAX_FILE
    warnings = []
    if files_used >= FILES_WARNING:
        warnings.append(
            f"{len(rows):,} files is {files_used:.1%} of the {PAID_FILES:,} a release may hold"
        )
    if bytes_used >= FILE_BYTES_WARNING:
        warnings.append(
            f"{largest} is {bytes_used:.1%} of the {MAX_FILE // 1024**2} MiB one file may be"
        )
    return {
        "files_used": round(files_used, 4),
        "largest_file": largest,
        "largest_file_used": round(bytes_used, 4),
        "warnings": warnings,
    }


def configuration_changes(previous, current, *, allow_invitation_change=False):
    """Messages may refresh; only support.invitation has a separate opt-in."""
    old = {k: v for k, v in previous.items() if k != "messages"}
    new = {k: v for k, v in current.items() if k != "messages"}
    old_support, new_support = old.get("support", {}), new.get("support", {})
    before, after = old_support.get("invitation"), new_support.get("invitation")
    change = None
    if before != after:
        require(
            allow_invitation_change, "Support invitation changed; pass --allow-invitation-change"
        )
        require(
            isinstance(before, str) and isinstance(after, str),
            "Invitation opt-in permits only replacement text",
        )
        change = {"old": before, "new": after}
        new = {**new, "support": {**new_support, "invitation": before}}
    require(old == new, "Unrequested feature, payment or analytics configuration change")
    return change


def planner_refresh_preflight(planner, base_commit, *, allow_invitation_change=False):
    """Resolve and validate every shell/configuration seam before allocation."""
    from maimai_intelligence.browser_bundle import (
        STATIC_RESOURCES,
        browser_assets,
        browser_configuration,
    )
    from maimai_intelligence.localization import localization_script

    assets = SOURCE / "src/maimai_intelligence/assets"
    for name in SHELL_INPUTS:
        old = git("show", base_commit + ":src/maimai_intelligence/assets/" + name).replace(
            b"\r\n", b"\n"
        )
        current = raw_file(assets / name).replace(b"\r\n", b"\n")
        require(old == current, "Authored shell changed; use maintained shell preparation: " + name)
    styles = raw_file(planner / "challenge-review.css").decode("utf-8").replace("\r\n", "\n")
    changed_styles = []
    for name in STYLE_INPUTS:
        old = (
            git("show", base_commit + ":src/maimai_intelligence/assets/" + name)
            .decode()
            .replace("\r\n", "\n")
        )
        new = raw_file(assets / name).decode("utf-8").replace("\r\n", "\n")
        require(styles.count(old) == 1, "Expected one complete baseline stylesheet: " + name)
        styles = styles.replace(old, new, 1)
        if old != new:
            changed_styles.append(name)
    replacements = {"challenge-review.css": styles.encode("utf-8")}
    previous = read(planner / "browser-config.json")
    current = browser_configuration(
        player_pilot=previous["pilot"], player_maishift=previous["features"]["maishift"]
    )
    invitation = configuration_changes(
        previous, current, allow_invitation_change=allow_invitation_change
    )
    browser_assets()  # Verifies the generated dependency graph and every copied source.
    for name in (*STATIC_RESOURCES, *BRAND_INPUTS, "support.html", "support-return.html"):
        if name not in ("challenge-review.css", "localization.js"):
            replacements[name] = raw_file(assets / name)
    replacements["localization.js"] = localization_script().encode()
    return {
        "replacements": replacements,
        "previous_configuration": previous,
        "expected_configuration": current,
        "receipt": {
            "unchanged_shell_templates": list(SHELL_INPUTS),
            "changed_stylesheets": changed_styles,
            "stylesheet_matches_per_input": 1,
            "validated_before_allocation": True,
            "invitation_change": invitation,
        },
    }


def refresh_planner(planner, prepared):
    from maimai_intelligence.browser_bundle import write_browser_assets
    from maimai_intelligence.player_help import build_player_help

    previous = prepared["previous_configuration"]
    require(
        read(planner / "browser-config.json") == previous, "Copied planner configuration changed"
    )
    write_browser_assets(
        planner, player_pilot=previous["pilot"], player_maishift=previous["features"]["maishift"]
    )
    require(
        read(planner / "browser-config.json") == prepared["expected_configuration"],
        "Prepared browser configuration changed",
    )
    for name, body in prepared["replacements"].items():
        (planner / name).write_bytes(body)
    build_player_help(planner)


def materialize(target, rows, delta, base_public):
    target.mkdir()
    for name, row in sorted(rows.items(), key=lambda item: (item[0] == "manifest.json", item[0])):
        destination = checked(target / name)
        require(destination.is_relative_to(target), "Materialization path escaped output")
        destination.parent.mkdir(parents=True, exist_ok=True)
        raw = delta.get(name)
        if raw is None:
            raw = raw_file(base_public / name)
        require(fingerprint(raw) == row, "Selected bytes changed: " + name)
        with destination.open("xb") as stream:
            stream.write(raw)


def seal_production_resources(plan, manifest):
    """Replace only the planner's catalog snapshot with the production directory.

    The planner seals once with its one-catalog manifest. Keeping that temporary
    snapshot on reseal would add a spurious file to every multi-catalog no-op.
    Published paths remain in the base inventory, including historical snapshots.
    """
    from maimai_intelligence import public_release
    from maimai_intelligence.browser_bundle import (
        seal_browser_resources,
        validate_browser_resources,
    )

    pending = {name: body for name, body in plan.assets.items() if not name.startswith(DATA)}
    if "browser-resources.json" in pending:
        reference = validate_browser_resources(
            json.loads(pending["browser-resources.json"])
        ).catalog
        expected = encoded(public_release._plain(plan.manifest)) + b"\n"
        require(
            pending.get(reference.path) == expected
            and fingerprint(expected) == {"bytes": reference.bytes, "sha256": reference.sha256},
            "Planner catalog resource differs from its manifest",
        )
        if expected != encoded(manifest) + b"\n":
            del pending[reference.path]
    return seal_browser_resources(pending, manifest)


def finalize_sitemap_dates(pending, plan_assets, previous_public, release_date):
    """Date the final production shell, with verified song data for comparison.

    The compact planner cannot accept the full previous multi-catalog manifest:
    it would reject the omitted historical catalogs. Supply that public tree to
    the canonical date finalizer here, after our final production reseal instead.
    Catalog data is available to the comparator, never added to the shell delta.
    """
    from maimai_intelligence.sitemap_dates import date_sitemaps

    comparable = {**plan_assets, **pending}
    date_sitemaps(comparable, previous_public, release_date, home_catalog_unchanged=True)
    pending.update({name: body for name, body in comparable.items() if name.startswith("sitemap")})


def release_redirects(planned, previous, names, *, add, kept_may_change):
    """This release's _redirects: the planner's lines plus the generated alias block.

    The block holds one permanent redirect for each alternative form of a page outside the
    language folders. It is written when the previous release has one or ``add`` asks for
    it, always from the release's complete file list, so it cannot fall behind the pages.
    That list is checked for two files claiming one address on every release, block or no
    block. ``planned`` is None when the planner wrote no _redirects; the result is None
    when this release then has nothing to write, and the published file stays as it is.
    """
    from maimai_intelligence.hosting_addresses import (
        alias_lines,
        compose_redirects,
        page_addresses,
        redirect_lines,
        split_redirects,
    )
    from maimai_intelligence.public_routes import ROUTE_MODEL

    pages = page_addresses(names, ROUTE_MODEL)
    old_block, old_rest = (None, None)
    if previous is not None:
        old_block, old_rest = split_redirects(previous.decode("utf-8"))
        # Generated lines that lost their markers would otherwise be taken for hand-kept
        # lines, or dropped by a catalog release that writes its own.
        require(
            old_block is not None or not set(alias_lines(pages)) & set(old_rest.split("\n")),
            "The published _redirects holds generated lines without their markers",
        )
    if planned is None:
        # The planner writes no _redirects for a catalog without song pages. The published
        # lines stay, and a block still has to follow the file list.
        rest = old_rest
    else:
        block, rest = split_redirects(planned.decode("utf-8"))
        require(block is None, "The planner wrote a generated redirect block")
        require(
            kept_may_change or previous is None or rest == old_rest,
            "Production redirect lines changed",
        )
    if not add and old_block is None:
        return planned
    # Lines are generated, and their limits applied, only for a release that carries them.
    lines = redirect_lines(pages)
    # A catalog release has no opt-in, so there the block may be carried but not altered.
    require(
        not kept_may_change or old_block is None or old_block == lines,
        "Alternative page addresses changed; use an interface release to rewrite _redirects",
    )
    return compose_redirects(rest or "", lines).encode()


def require_unchanged_headers(planned, prior):
    """A catalog release has no opt-in for _headers, so there the file may not change."""
    require(
        "_headers" not in planned or fingerprint(planned["_headers"]) == prior.get("_headers"),
        "_headers changed; publish it in an interface release with --allow-headers-change first",
    )


def text_diff(old, new, name):
    return "".join(
        difflib.unified_diff(
            old.decode("utf-8").splitlines(keepends=True),
            new.decode("utf-8").splitlines(keepends=True),
            fromfile="previous/" + name,
            tofile="candidate/" + name,
        )
    )


def metadata_changes(
    pending, prior, base_public, *, allow_headers_change, release_date, allow_redirects_change=False
):
    """Enforce immutable bytes and explicit metadata opt-ins; describe final dates."""
    from maimai_intelligence.sitemap_dates import validate_release_date

    validate_release_date(release_date)
    for name, body in pending.items():
        relative(name)
        if name in prior and (name.startswith(IMMUTABLE) or name in PRESERVED):
            require(
                fingerprint(body) == prior[name],
                "Immutable bytes or production metadata changed: " + name,
            )
    diffs = {}
    for name, allowed in (
        ("_headers", allow_headers_change),
        ("_redirects", allow_redirects_change),
    ):
        diffs[name] = ""
        if name in pending and fingerprint(pending[name]) != prior.get(name):
            option = "--allow-" + name[1:] + "-change"
            require(allowed, name + " changed; pass " + option)
            old = raw_file(base_public / name) if name in prior else b""
            diffs[name] = text_diff(old, pending[name], name)
    headers_diff = diffs["_headers"]
    namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"

    def entries(raw):
        root = ET.fromstring(raw)  # noqa: S314 -- sitemaps this run generated or published
        require(
            root.tag in (namespace + "urlset", namespace + "sitemapindex"),
            "Unexpected sitemap root",
        )
        kind = "url" if root.tag == namespace + "urlset" else "sitemap"
        result = {}
        for node in root.findall(namespace + kind):
            loc = node.findtext(namespace + "loc")
            require(loc and loc not in result, "Missing or duplicate sitemap location")
            require(len(node.findall(namespace + "lastmod")) <= 1, "Duplicate sitemap date")
            result[loc] = validate_release_date(node.findtext(namespace + "lastmod"))
        return kind, result

    sitemaps = {}
    for name in sorted(pending):
        if not name.startswith("sitemap"):
            continue
        changed = fingerprint(pending[name]) != prior.get(name)
        require(
            not changed or release_date is not None,
            "Sitemap changed; pass --release-date YYYY-MM-DD: " + name,
        )
        kind, current = entries(pending[name])
        previous = entries(raw_file(base_public / name))[1] if name in prior else {}
        counts = {"kept_date": 0, "release_date": 0, "no_date": 0}
        for loc, modified in current.items():
            if modified is None:
                counts["no_date"] += 1
            elif previous.get(loc) == modified:
                counts["kept_date"] += 1
            else:
                # Index dates are maxima of child dates and can legitimately
                # predate this release; report those separately, never as URLs.
                require(
                    modified == release_date or kind == "sitemap",
                    "Unexpected new sitemap URL date: " + name,
                )
                key = "release_date" if modified == release_date else "child_maximum_date"
                counts[key] = counts.get(key, 0) + 1
        sitemaps[name] = {
            "changed": changed,
            "entry_kind": kind,
            "entries": len(current),
            **counts,
            "removed_entries": len(previous.keys() - current.keys()),
        }
    return {
        "allow_headers_change": allow_headers_change,
        "allow_redirects_change": allow_redirects_change,
        "release_date": release_date,
        "headers_diff": headers_diff,
        "redirects_diff": diffs["_redirects"],
        "sitemaps": sitemaps,
    }


def files_by_kind(names):
    result = {}
    for name in names:
        kind = (
            "headers"
            if name == "_headers"
            else "sitemaps"
            if name.startswith("sitemap")
            else "browser_resources"
            if name.startswith("browser-resources")
            else "browser_scripts"
            if name.startswith("browser/")
            else "localized_pages"
            if name.endswith(".html") and "/" in name
            else "root_html"
            if name.endswith(".html")
            else "brand_assets"
            if name in BRAND_INPUTS
            else "other"
        )
        result.setdefault(kind, []).append(name)
    return result


def prepare(args):
    from maimai_intelligence import public_release
    from maimai_intelligence.catalog_document import decode_catalog_document
    from maimai_intelligence.export_artwork import (
        read_export_artwork_assets,
        read_export_artwork_manifest,
    )
    from maimai_intelligence.release_composition import inventory_from_records
    from maimai_intelligence.sitemap_dates import validate_release_date

    validate_release_date(args.release_date)
    base, release = checked(args.base_release), checked(args.release)
    require(
        not release.exists(), "Release folder already exists; never overwrite or retry in place"
    )
    require(release.parent.is_dir(), "Release parent folder is missing")
    bind_source(args.expected_commit)
    hosting, worker_context = preparation_hosting(args, base)
    if worker_context is not None:
        require(
            worker_context["files"] - WORKER_CONFIGURATION_FILES > DEFAULT_FILES,
            "The base Worker release does not demonstrate capacity above the default",
        )
    prior, prior_inventory_sha, manifest, base_analytics = baseline(base)
    web_analytics_token = analytics_choice(args, base, base_analytics)
    live = observed_manifest(args, hosting)
    require(
        live == raw_file(base / "public" / "manifest.json"),
        "The live site is not the release this candidate is built on",
    )
    planner_rows = inventory(base / "planner-input")
    total_prior = sum(row["bytes"] for row in prior.values())
    require(
        shutil.disk_usage(release.parent).free >= FREE_RESERVE + 2 * total_prior,
        "Not enough free disk space",
    )
    refresh = planner_refresh_preflight(
        base / "planner-input",
        args.base_commit,
        allow_invitation_change=getattr(args, "allow_invitation_change", False),
    )
    input_manifest = read(base / "planner-input" / "manifest.json")
    require(
        input_manifest["schema_version"] == "1.0.0"
        and input_manifest["default"] == manifest["default"]
        and len(input_manifest["releases"]) == 1
        and input_manifest["releases"][0]["version"] == manifest["default"],
        "Unexpected retained planner catalog",
    )
    version = manifest["default"]
    require(
        len({entry["version"] for entry in manifest["releases"]}) == len(manifest["releases"]),
        "Duplicate production catalog",
    )
    public_entry = next(entry for entry in manifest["releases"] if entry["version"] == version)
    raw, integration = public_release.read_public_catalog_inputs(base / "public", public_entry)
    document = decode_catalog_document(input_manifest["releases"][0], raw, integration)
    export_index = read_export_artwork_manifest()
    extra_media = set(export_index["assets"]) if args.export_artwork_source else set()
    if args.export_artwork_source:
        source = checked(args.export_artwork_source)
        for name in extra_media:
            relative(name)
            require(
                checked(source / name).is_relative_to(source),
                "Export media escaped the explicit source",
            )
        read_export_artwork_assets(source, manifest=export_index)
    require(not release.exists(), "Release folder appeared during preflight")
    release.mkdir()
    planner = release / "planner-input"
    shutil.copytree(base / "planner-input", planner)
    verify(planner, planner_rows)
    refresh_planner(planner, refresh)
    plan = public_release.plan_public_release(
        planner,
        permalinks=base / "public" / "permalinks.json",
        prepared_catalogs={version: document},
        preserve_web_analytics=True,
        web_analytics_token=web_analytics_token,
        export_artwork_source=args.export_artwork_source,
        release_date=args.release_date,
    )
    for name, body in plan.assets.items():
        if name.startswith(DATA):
            require(
                fingerprint(body) == prior.get(name) or name not in prior and name in extra_media,
                "Unexpected catalog/thumbnail change: " + name,
            )
    planned_entry = public_release._plain(plan.manifest)["releases"][0]
    require(
        {k: v for k, v in planned_entry.items() if k != "song_catalog_indexes"}
        == {k: v for k, v in public_entry.items() if k != "song_catalog_indexes"},
        "Default catalog references changed",
    )
    require(
        all(
            row in public_entry.get("song_catalog_indexes", [])
            for row in planned_entry.get("song_catalog_indexes", [])
        ),
        "New catalog index was not approved",
    )
    pending = seal_production_resources(plan, manifest)
    pending.update({name: plan.assets[name] for name in extra_media})
    pending["manifest.json"] = raw_file(base / "public" / "manifest.json")
    finalize_sitemap_dates(pending, plan.assets, base / "public", args.release_date)
    allow_redirects_change = getattr(args, "allow_redirects_change", False)
    redirects = release_redirects(
        pending.get("_redirects"),
        raw_file(base / "public" / "_redirects") if "_redirects" in prior else None,
        prior.keys() | pending.keys(),
        add=allow_redirects_change,
        kept_may_change=False,
    )
    if redirects is not None:
        pending["_redirects"] = redirects
    metadata = metadata_changes(
        pending,
        prior,
        base / "public",
        allow_headers_change=args.allow_headers_change,
        release_date=args.release_date,
        allow_redirects_change=allow_redirects_change,
    )
    delta = {name: body for name, body in pending.items() if fingerprint(body) != prior.get(name)}
    rows = {**prior, **{name: fingerprint(body) for name, body in delta.items()}}
    from maimai_intelligence.web_analytics import verify_pages

    web_analytics = verify_pages(
        rows,
        lambda name: pending[name] if name in pending else raw_file(base / "public" / name),
        web_analytics_token,
        regenerated=pending,
    )
    inventory_from_records(rows)  # Strict path, case-alias, hash and directory validation.
    require(prior.keys() <= rows.keys(), "A previously published path would disappear")
    require(rows["manifest.json"] == prior["manifest.json"], "The production manifest would change")
    require(max(row["bytes"] for row in rows.values()) <= MAX_FILE, "Per-file Pages limit exceeded")
    require(len(rows) <= PAID_FILES, "Pages file limit for the paid plan exceeded")
    require_publishable(rows)
    bind_source(args.expected_commit)
    materialize(release / "public", rows, delta, base / "public")
    verify(release / "public", rows)
    inventory_raw = encoded(rows)
    with (release / "inventory.json.gz").open("xb") as stream:
        stream.write(gzip.compress(inventory_raw, mtime=0))
    added = sorted(name for name in delta if name not in prior)
    changed = sorted(name for name in delta if name in prior)

    def page(name):
        return name.endswith(".html") and "/" in name

    receipt = {
        "schema": "maimai-interface-release-1",
        "status": "complete_verified_not_deployed",
        "published": False,
        "root": str(release / "public"),
        "source": str(SOURCE),
        "source_commit": args.expected_commit,
        "script_sha256": sha(raw_file(__file__)),
        "base_release": str(base),
        "base_commit": args.base_commit,
        "base_deployment": getattr(args, "base_deployment", None),
        "base_inventory_sha256": prior_inventory_sha,
        "base_manifest_sha256": sha(live),
        "live_manifest_matched_base": getattr(args, "observed_manifest", None) is None,
        "saved_manifest_matched_base": getattr(args, "observed_manifest", None) is not None,
        "inventory_sha256": sha(inventory_raw),
        "files": len(rows),
        "bytes": sum(row["bytes"] for row in rows.values()),
        "changed_files": len(changed),
        "added_files": len(added),
        "removed_files": 0,
        "changed_pages": sum(1 for name in changed if page(name)),
        "added_pages": sum(1 for name in added if page(name)),
        "changed_other": [name for name in changed if not page(name)],
        "added_other": [name for name in added if not page(name)],
        "changed_by_kind": files_by_kind(changed),
        "added_by_kind": files_by_kind(added),
        "metadata_changes": metadata,
        "all_previous_paths_retained": True,
        "production_manifest_unchanged": True,
        "limits": {
            "files": PAID_FILES,
            "file_bytes": MAX_FILE,
            "largest_file_bytes": max(row["bytes"] for row in rows.values()),
            "headroom": headroom(rows),
        },
        "hosting_check": hosting,
        "planner_refresh": refresh["receipt"],
        "web_analytics": web_analytics,
        "generated_plan_summary": public_release._plain(plan.summary),
        "export_artwork_source": str(checked(args.export_artwork_source))
        if args.export_artwork_source
        else None,
        "remaining_gates": ["preview upload and checks", "Adam's approval before production"],
    }
    worker_only_receipt(receipt, worker_context)
    save(release / "preparation.json", receipt)
    shown = {
        key: receipt[key]
        for key in (
            "status",
            "files",
            "bytes",
            "changed_files",
            "added_files",
            "changed_pages",
            "added_pages",
            "changed_other",
            "added_other",
            "inventory_sha256",
        )
    }
    if worker_context is not None:
        shown.update(
            release_mode=receipt["release_mode"], remaining_gates=receipt["remaining_gates"]
        )
    print(json.dumps({**shown, "warnings": receipt["limits"]["headroom"]["warnings"]}, indent=1))


def main():
    global GIT, SOURCE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, required=True, help="Clean checkout of the commit being released"
    )
    parser.add_argument("--expected-commit", required=True)
    parser.add_argument(
        "--base-release",
        type=Path,
        required=True,
        help="Previous release folder (public, planner-input, inventory)",
    )
    parser.add_argument(
        "--base-commit", required=True, help="Commit the previous release was built from"
    )
    parser.add_argument(
        "--base-deployment", help="Pages deployment id that is in production now (both-hosts only)"
    )
    parser.add_argument("--release", type=Path, required=True, help="Fresh folder for this release")
    parser.add_argument("--hosting-check", type=Path, required=True)
    parser.add_argument(
        "--observed-manifest", type=Path, help="Saved live manifest; no network read"
    )
    parser.add_argument("--allow-invitation-change", action="store_true")
    parser.add_argument("--export-artwork-source", type=Path)
    parser.add_argument(
        "--allow-headers-change",
        action="store_true",
        help="Explicitly permit a recorded _headers diff",
    )
    parser.add_argument(
        "--allow-redirects-change",
        action="store_true",
        help="Explicitly permit a recorded _redirects diff. Where the previous release has "
        "no generated block of alternative page addresses, this adds it",
    )
    parser.add_argument(
        "--release-date", help="Explicit YYYY-MM-DD; required whenever any sitemap changes"
    )
    analytics_arguments(parser)
    preparation_arguments(parser)
    parser.add_argument("--git", default="git")
    args = parse_preparation_arguments(parser)
    GIT, SOURCE = args.git, checked(args.source)
    prepare(args)


if __name__ == "__main__":
    main()
