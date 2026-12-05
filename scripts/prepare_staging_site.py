"""Assemble the complete staging site: a release's pages and data with the staging browser.

Staging is a site Worker of its own, ``maimai-party-site-staging``, behind Access. What it
serves is what an interface release from this source would publish, with three differences:

* the browser files are the staging build (``node build.mjs --staging-output``), whose
  usage counts go to the staging collector through ``https://staging.maimai.party/__usage``;
* the pages carry no allowance for Cloudflare Web Analytics, which the library refuses a
  staging browser;
* every file is answered with ``X-Robots-Tag: noindex``, on every address the site has.

Every page this source generates is generated with the staging browser from the start.
Nothing is patched over production HTML: each page names its browser entry and the files
it preloads, so a page made for one browser cannot be turned into a page for the other
afterwards. A page the base holds and this source no longer generates is kept as the base
has it, as every path is. If such a page starts the app, it starts the base's browser,
which cannot work on staging; the tool then stops unless ``--allow-base-app-pages``
says to keep it so, and the receipt counts such pages either way.

This follows ``prepare_interface_release.prepare`` step for step and uses its functions,
so the staging site is assembled over a previous release in the same way and keeps every
path that release has. It leaves out the hosting check and the live manifest: a staging
site is not built on what production serves this minute, and nothing here reads the
account or the network. The base may be a production release or an earlier staging site.
A production release cannot be built on a staging site: ``baseline`` refuses that.

The staging build is held to the source being built: its receipt lists every file of the
checkout it was made from, and each must be the file this source has. That catches a
stale build or one from another checkout. It is not proof against someone who edits the
build's folder and its receipt together.

It also writes the Worker configuration for this folder, naming the staging Worker and no
other. It never uploads, deploys or changes an account, and it removes nothing outside the
folder it creates. It refuses to write into an existing folder. Run with ``-B`` and
``PYTHONPATH=<repo>/src;<repo>``.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import shutil
import tempfile
from pathlib import Path

from scripts import prepare_interface_release as tool
from scripts import site_worker
from scripts.prepare_interface_release import (
    DATA,
    FREE_RESERVE,
    MAX_FILE,
    PAID_FILES,
    STAGING_BROWSER_RECEIPT,
    STAGING_SITE_SCHEMA,
    checked,
    encoded,
    fingerprint,
    raw_file,
    read,
    require,
    save,
    sha,
)

STAGING_ORIGIN = "https://staging.maimai.party"
STAGING_WORKER = "maimai-party-site-staging"
NOINDEX = "  X-Robots-Tag: noindex"
# A staging build is made from these at least, and never from production's usage adapter.
REQUIRED_INPUTS = (
    "web/build.mjs",
    "web/build-graph.mjs",
    "web/staging-profile.mjs",
    "web/package.json",
    "web/package-lock.json",
    "web/tsconfig.json",
    "web/src/browser-entry.ts",
    "web/src/usage-staging.ts",
    # The requests for the site's own files and usage path that the staging profile rewrites.
    "web/src/usage-client.ts",
    "web/src/runtime/verified-data.ts",
    "web/src/views/score-export-canvas.ts",
)
PRODUCTION_ONLY_INPUT = "web/src/usage.ts"
NOT_A_STAGING_RECEIPT = (
    "The staging build's receipt is not the one a staging build of this source writes"
)
# Kept as lines of the receipt, so that whoever reads it knows what this folder is not.
DIFFERENCES = (
    "browser files from the staging build; usage counts go to the staging collector",
    "no allowance for Cloudflare Web Analytics in any generated page",
    "X-Robots-Tag: noindex on every file",
)


def require_own_library():
    """The library that generates the pages is the one in the source being built."""
    import maimai_intelligence.public_release as library

    require(
        Path(library.__file__).resolve()
        == tool.SOURCE / "src/maimai_intelligence/public_release.py",
        "The library in use is not the one in the source being built",
    )


def staging_browser(folder):
    """The staging build, verified before anything is written. Returns the graph, its
    files by published name, and the receipt's bytes.

    Held to its manifest: every file, and nothing else in the folder but the receipt.
    Held to this source: the receipt lists the files of the checkout the build was made
    from, and each is the file the source being built has. Held to what a staging build
    is, read from the bytes: another hosted entry than the packaged one, which names the
    staging origin, and everything outside the hosted graph as packaged."""
    from maimai_intelligence.browser_bundle import browser_assets, read_browser_assets

    names = tool.files(checked(folder))

    def reader(name, limit):
        require(name in names, "The staging build lacks a file its manifest names: " + name)
        return raw_file(names[name], limit)

    graph, assets = read_browser_assets(reader)
    require(
        set(names) == set(assets) | {STAGING_BROWSER_RECEIPT},
        "The staging build folder holds something other than its graph and its receipt",
    )
    packaged_graph, packaged = browser_assets()
    receipt = raw_file(names[STAGING_BROWSER_RECEIPT], 1024**2)
    stated = json.loads(receipt.decode("utf-8"))
    require(isinstance(stated, dict), NOT_A_STAGING_RECEIPT)
    inputs = stated.pop("inputs", None)
    require(
        stated
        == {
            "schema_version": "maimai-staging-browser-2",
            "usage_origin": STAGING_ORIGIN,
            "production_manifest_sha256": sha(packaged["browser-assets.json"]),
            "staging_manifest_sha256": sha(assets["browser-assets.json"]),
            "usage_adapter": "web/src/usage-staging.ts",
            "public_request_credentials": "same-origin",
            "offline_request_credentials": "omit",
            "shared_entry": "web/src/browser-entry.ts",
        },
        NOT_A_STAGING_RECEIPT,
    )
    require(
        isinstance(inputs, dict)
        and set(REQUIRED_INPUTS) <= set(inputs)
        and PRODUCTION_ONLY_INPUT not in inputs,
        "The staging build's receipt does not list what a staging build is made from",
    )
    for name, digest in inputs.items():
        path = checked(tool.SOURCE / tool.relative(name))
        require(
            path.is_relative_to(tool.SOURCE) and path.is_file() and sha(raw_file(path)) == digest,
            "The staging build was made from other source than the one being built: " + name,
        )
    entry, packaged_entry = graph["entries"]["hosted"], packaged_graph["entries"]["hosted"]
    require(
        entry not in packaged_graph["assets"] and assets[entry] != packaged[packaged_entry],
        "The staging build's entry is the packaged production entry",
    )
    require(
        STAGING_ORIGIN.encode() in assets[entry],
        "The staging build's entry does not name the staging origin",
    )
    offline, recovery = graph["entries"]["offline"], graph.get("recoveryPagination")
    require(
        offline == packaged_graph["entries"]["offline"]
        and assets[offline] == packaged[offline]
        and recovery == packaged_graph.get("recoveryPagination")
        and (recovery is None or assets[recovery] == packaged[recovery])
        and graph["replaces"] == packaged_graph["replaces"],
        "The staging build differs from the packaged build outside the hosted graph",
    )
    return graph, assets, receipt


def overlay_staging_browser(planner, assets, receipt):
    """Put the staging build where the refresh has just written the packaged production
    graph, in this run's own copy of the planner input. The receipt stays beside it: the
    library refuses a planner that holds it the Web Analytics allowance, and the planner
    never publishes it."""
    from maimai_intelligence.browser_bundle import read_browser_assets

    for name, path in tool.files(planner / "browser").items():
        if "browser/" + name not in assets:
            path.unlink()
    for name, body in assets.items():
        target = checked(planner / name)
        require(target.is_relative_to(planner), "Staging browser path escaped the planner")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    (planner / STAGING_BROWSER_RECEIPT).write_bytes(receipt)
    written = read_browser_assets(lambda name, limit: raw_file(planner / name, limit))[1]
    require(
        written == assets
        and {"browser/" + name for name in tool.files(planner / "browser")}
        == {name for name in assets if name.startswith("browser/")},
        "The planner does not hold exactly the staging build",
    )


def noindex_everywhere(raw):
    """The planner's ``_headers`` with ``X-Robots-Tag: noindex`` in its one rule for every
    path. A rule by path covers every address the staging Worker has, its version
    addresses included, so no address of a staging site can be indexed if Access is ever
    wrong. The planner's own file, and so production's, is not touched."""
    lines = raw.decode("utf-8").split("\n")
    rules = [index for index, line in enumerate(lines) if line == "/*"]
    require(len(rules) == 1, "Expected one rule for every path in _headers")
    at = rules[0] + 1
    for line in lines[at:]:
        if line[:1] not in (" ", "\t"):
            break
        require(
            not line.strip().lower().startswith("x-robots-tag"),
            "The rule for every path already sets X-Robots-Tag",
        )
    lines.insert(at, NOINDEX)
    return "\n".join(lines).encode()


def headers_against_the_base(headers, base_headers, base_is_staging):
    """How staging's ``_headers`` stands to the base's: ``same``; ``noindex line only``,
    the one line that makes a production base's file staging's; or ``other``, which
    needs the opt-in as in a release. A base file the line cannot be added to is
    simply another file: this compares and never refuses."""
    if headers == base_headers:
        return "same"
    if base_headers is not None and not base_is_staging:
        try:
            if headers == noindex_everywhere(base_headers):
                return "noindex line only"
        except ValueError:
            pass
    return "other"


def starts_the_app(body):
    return b"data-maimai-browser" in body


def catalog_plan(args, base, release, browser, browser_receipt):
    """Verify a ready catalog and replan it with the verified staging browser."""
    from maimai_intelligence import public_release
    from maimai_intelligence.catalog_document import decode_catalog_document
    from maimai_intelligence.export_artwork import (
        read_export_artwork_assets,
        read_export_artwork_manifest,
    )
    from maimai_intelligence.source_identity import source_implementation_hash
    from scripts import prepare_data_release as data

    run = checked(args.run)
    ready = read(run / "ready.json", 64 * 1024**2)
    manifest = read(base / "public/manifest.json")
    require(
        ready.get("status") == "ready" and read(run / "state.json") == {"status": "ready"},
        "Candidate is not ready",
    )
    require(
        ready["base_catalog_version"] == manifest["default"]
        and ready["previous_public"]["inputs"]["files"]["manifest.json"]
        == fingerprint(raw_file(base / "public/manifest.json")),
        "Catalog candidate names another staging base",
    )
    require(
        source_implementation_hash(tool.SOURCE) == ready["implementation_hash"],
        "Catalog candidate source differs",
    )
    require(
        sha(raw_file(run / "attempt.json")) == ready["attempt_sha256"], "Catalog attempt changed"
    )
    tool.verify(run / "public", ready["files"])
    candidate_manifest = read(run / "public/manifest.json")
    browser_manifest = read(run / "browser/manifest.json")
    version = ready["catalog_version"]
    require(
        version == candidate_manifest["default"] == browser_manifest["default"],
        "Catalog candidate versions differ",
    )
    entry = next(row for row in candidate_manifest["releases"] if row["version"] == version)
    browser_entry = next(row for row in browser_manifest["releases"] if row["version"] == version)
    raw, integration = public_release.read_public_catalog_inputs(run / "public", entry)
    document = decode_catalog_document(browser_entry, raw, integration)
    export_index = read_export_artwork_manifest()
    export_media = set(export_index["assets"])
    source = checked(args.export_artwork_source)
    for name in export_media:
        tool.relative(name)
        require(
            checked(source / name).is_relative_to(source),
            "Export media escaped the explicit source",
        )
    read_export_artwork_assets(source, manifest=export_index)
    release.mkdir()
    planner = release / "planner-input"
    # Planning needs every retained catalog reference. Compact only the input
    # saved for the next release, after planning from an unmodified full run copy.
    tool.files(run / "browser")
    with tempfile.TemporaryDirectory(dir=release, prefix="catalog-planning-") as temporary:
        full = Path(temporary) / "browser"
        shutil.copytree(run / "browser", full)
        overlay_staging_browser(full, browser, browser_receipt)
        plan = public_release.plan_public_release(
            full,
            previous_public=base / "public",
            prepared_catalogs={version: document},
            export_artwork_source=source,
            release_date=ready.get("release", {}).get("release_date"),
        )
    data.retain_planner_input(run / "browser", planner, document)
    overlay_staging_browser(planner, browser, browser_receipt)
    require(
        public_release._plain(plan.manifest) == candidate_manifest,
        "Staging replan changed catalog references",
    )
    planned = dict(plan.assets)
    planned["manifest.json"] = raw_file(run / "public/manifest.json")
    candidate_rows = ready["files"]
    candidate_graph = json.loads(raw_file(run / "public/browser-assets.json"))
    # A staging build replaces the hosted graph and its hashed resources. All
    # non-browser candidate paths must survive and keep their candidate bytes.
    from maimai_intelligence.browser_bundle import read_browser_assets

    _, candidate_browser = read_browser_assets(
        lambda name, limit: raw_file(run / "public" / name, limit)
    )
    old_shell = "browser-resources/" + sha(raw_file(run / "public/browser-shell.html")) + ".txt"
    new_shell = "browser-resources/" + sha(planned["browser-shell.html"]) + ".txt"
    replaceable = set(candidate_browser) | {old_shell, "browser-resources.json"}
    require(set(candidate_rows) - set(planned) <= replaceable, "Replanning lost a candidate path")
    require(export_media <= set(planned), "Export artwork is incomplete in the plan")
    require(
        set(planned) - set(candidate_rows) <= set(browser) | export_media | {new_shell},
        "Replanning added something other than staging browser or export artwork",
    )
    candidate_entry = candidate_graph["entries"]["hosted"].encode()
    for name, row in candidate_rows.items():
        if name in replaceable or fingerprint(planned[name]) == row:
            continue
        original = raw_file(run / "public" / name)
        if name.startswith("sitemap") and name.endswith(".xml"):
            dates = rb"<lastmod>[0-9]{4}-[0-9]{2}-[0-9]{2}</lastmod>"
            require(
                re.sub(dates, b"", planned[name]) == re.sub(dates, b"", original),
                "Replanning changed sitemap content beyond dates: " + name,
            )
            continue
        if name == "_headers":
            require(
                planned[name] == original or noindex_everywhere(planned[name]) == original,
                "Replanning changed candidate headers",
            )
            continue
        require(
            name == "browser-shell.html" or name.endswith(".html") and candidate_entry in original,
            "Unexpected difference from the candidate: " + name,
        )
    return plan, ready


def prepare(args, *, rehearsal=False):
    from maimai_intelligence import public_release
    from maimai_intelligence.catalog_document import decode_catalog_document
    from maimai_intelligence.release_composition import inventory_from_records
    from maimai_intelligence.sitemap_dates import validate_release_date

    catalog = rehearsal and args.kind == "catalog"
    release_date = None if catalog else args.release_date
    validate_release_date(release_date)
    require(
        site_worker.valid_compatibility_date(args.compatibility_date),
        "Invalid Worker compatibility date",
    )
    base, release = checked(args.base_release), checked(args.release)
    require(
        not release.exists(), "Release folder already exists; never overwrite or retry in place"
    )
    require(release.parent.is_dir(), "Release parent folder is missing")
    tool.bind_source(args.expected_commit)
    require_own_library()
    # The small input first: a wrong build stops here, before the base is read whole.
    graph, browser, browser_receipt = staging_browser(args.staging_browser)
    prior, prior_inventory_sha, manifest, _ = tool.baseline(base, staging=True)
    base_is_staging = tool.is_staging_site(base)
    planner_rows = tool.inventory(base / "planner-input")
    total_prior = sum(row["bytes"] for row in prior.values())
    require(
        shutil.disk_usage(release.parent).free >= FREE_RESERVE + 2 * total_prior,
        "Not enough free disk space",
    )
    if catalog:
        require(
            not any(
                getattr(args, key, False)
                for key in (
                    "allow_headers_change",
                    "allow_redirects_change",
                    "allow_invitation_change",
                )
            ),
            "Catalog rehearsals do not accept policy opt-ins",
        )
    refresh = (
        None
        if catalog
        else tool.planner_refresh_preflight(
            base / "planner-input",
            args.base_commit,
            allow_invitation_change=args.allow_invitation_change,
        )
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
    require(not release.exists(), "Release folder appeared during preflight")
    if catalog:
        plan, ready = catalog_plan(args, base, release, browser, browser_receipt)
        release_date = ready.get("release", {}).get("release_date")
    else:
        release.mkdir()
        planner = release / "planner-input"
        shutil.copytree(base / "planner-input", planner)
        tool.verify(planner, planner_rows)
        tool.refresh_planner(planner, refresh)
        overlay_staging_browser(planner, browser, browser_receipt)
        plan = public_release.plan_public_release(
            planner,
            permalinks=base / "public" / "permalinks.json",
            prepared_catalogs={version: document},
            release_date=args.release_date,
        )
    for name, body in plan.assets.items():
        if not catalog and name.startswith(DATA):
            require(
                fingerprint(body) == prior.get(name),
                "Unexpected catalog/thumbnail change: " + name,
            )
    planned_entry = public_release._plain(plan.manifest)["releases"][0]
    require(
        catalog
        or {k: v for k, v in planned_entry.items() if k != "song_catalog_indexes"}
        == {k: v for k, v in public_entry.items() if k != "song_catalog_indexes"},
        "Default catalog references changed",
    )
    require(
        catalog
        or all(
            row in public_entry.get("song_catalog_indexes", [])
            for row in planned_entry.get("song_catalog_indexes", [])
        ),
        "New catalog index was not approved",
    )
    pending = dict(plan.assets) if catalog else tool.seal_production_resources(plan, manifest)
    pending["manifest.json"] = raw_file(
        (checked(args.run) if catalog else base) / "public" / "manifest.json"
    )
    if not catalog:
        tool.finalize_sitemap_dates(pending, plan.assets, base / "public", args.release_date)
    redirects = tool.release_redirects(
        pending.get("_redirects"),
        raw_file(base / "public" / "_redirects") if "_redirects" in prior else None,
        prior.keys() | pending.keys(),
        add=False if catalog else args.allow_redirects_change,
        kept_may_change=catalog,
    )
    if redirects is not None:
        pending["_redirects"] = redirects
    pending["_headers"] = noindex_everywhere(pending["_headers"])
    # Without the opt-in, _headers may differ from the base's in the one line only.
    headers_change = headers_against_the_base(
        pending["_headers"],
        raw_file(base / "public" / "_headers") if "_headers" in prior else None,
        base_is_staging,
    )
    require(
        not catalog or headers_change in ("same", "noindex line only"), "Catalog headers changed"
    )
    # What makes this a staging site, read back from what will be written.
    entry = graph["entries"]["hosted"]
    require(
        pending["browser-assets.json"] == browser["browser-assets.json"]
        and json.loads(pending["browser-resources.json"])["entry"]["path"] == entry,
        "The site is not bound to the staging browser",
    )
    generated_pages = [name for name in pending if name.endswith(".html")]
    started = [name for name in generated_pages if starts_the_app(pending[name])]
    require("index.html" in started, "The home page does not start the app")
    for name in started:
        require(
            entry.encode() in pending[name],
            "A generated page does not start the staging browser: " + name,
        )
    require(
        not any(
            b"cloudflareinsights" in body
            for name, body in pending.items()
            if name.endswith((".html", ".txt"))
        ),
        "A staging page allows Cloudflare Web Analytics",
    )
    metadata = tool.metadata_changes(
        pending,
        {
            key: value
            for key, value in prior.items()
            if key not in ("manifest.json", "permalinks.json")
        }
        if catalog
        else prior,
        base / "public",
        allow_headers_change=args.allow_headers_change or headers_change == "noindex line only",
        release_date=release_date,
        allow_redirects_change=catalog or args.allow_redirects_change,
    )
    # The record says whether the option was given, not what this tool let through.
    metadata["allow_headers_change"] = args.allow_headers_change
    if catalog:
        metadata["allow_redirects_change"] = args.allow_redirects_change
    delta = {name: body for name, body in pending.items() if fingerprint(body) != prior.get(name)}
    rows = {**prior, **{name: fingerprint(body) for name, body in delta.items()}}
    inventory_from_records(rows)  # Strict path, case-alias, hash and directory validation.
    require(prior.keys() <= rows.keys(), "A path of the base release would disappear")
    require(
        catalog or rows["manifest.json"] == prior["manifest.json"],
        "The catalog manifest would change",
    )
    require(STAGING_BROWSER_RECEIPT not in rows, "The staging build's receipt would be published")
    require(max(row["bytes"] for row in rows.values()) <= MAX_FILE, "Per-file limit exceeded")
    require(len(rows) <= PAID_FILES, "File limit exceeded")
    tool.require_publishable(rows)
    # Pages the base holds and this source does not generate are kept as they are, like
    # every path. One that starts the app would start the base's browser, not this
    # build: on staging that browser cannot read the data, because its requests carry
    # no Access cookie, and a production page keeps the Web Analytics allowance.
    kept_pages = sorted(name for name in prior if name.endswith(".html") and name not in pending)
    kept_starting = [
        name for name in kept_pages if starts_the_app(raw_file(base / "public" / name))
    ]
    require(
        args.allow_base_app_pages or not kept_starting,
        f"The base holds {len(kept_starting)} page(s) that start the app and that this "
        "source does not generate. They would be published as the base has them, starting "
        "the base's browser. Pass --allow-base-app-pages to keep them so. First: "
        + "".join(kept_starting[:1]),
    )
    from maimai_intelligence.web_analytics import verify_pages

    web_analytics = verify_pages(
        rows,
        lambda name: pending[name] if name in pending else raw_file(base / "public" / name),
        None,
        # Without the option nothing is let through as kept: every page, the base's
        # included, must then be untagged.
        regenerated=pending if args.allow_base_app_pages else rows,
    )
    tool.bind_source(args.expected_commit)
    tool.materialize(release / "public", rows, delta, base / "public")
    tool.verify(release / "public", rows)
    inventory_raw = encoded(rows)
    with (release / "inventory.json.gz").open("xb") as stream:
        stream.write(gzip.compress(inventory_raw, mtime=0))
    configuration = site_worker.configuration(
        STAGING_WORKER, args.compatibility_date, release / "public"
    )
    if not rehearsal:
        with (release / "worker.jsonc").open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(configuration)
    added = sorted(name for name in delta if name not in prior)
    changed = sorted(name for name in delta if name in prior)

    def page(name):
        return name.endswith(".html") and "/" in name

    def counts(names):
        return {kind: len(found) for kind, found in tool.files_by_kind(names).items()}

    receipt = {
        "web_analytics": web_analytics,
        "schema": STAGING_SITE_SCHEMA,
        "status": "complete_verified_not_deployed",
        "published": False,
        "worker": STAGING_WORKER,
        "differs_from_a_production_release_in": list(DIFFERENCES),
        "root": str(release / "public"),
        "source": str(tool.SOURCE),
        "source_commit": args.expected_commit,
        "script_sha256": sha(raw_file(__file__)),
        "base_release": str(base),
        "base_commit": args.base_commit,
        "base_inventory_sha256": prior_inventory_sha,
        "base_is_a_staging_site": base_is_staging,
        "staging_browser": {
            "receipt_sha256": sha(browser_receipt),
            "manifest_sha256": sha(browser["browser-assets.json"]),
            "entry": entry,
            "files": sum(1 for name in browser if name.startswith("browser/")),
            "source_files_checked": len(json.loads(browser_receipt.decode("utf-8"))["inputs"]),
        },
        "pages": {
            "generated": len(generated_pages),
            "generated_starting_the_staging_browser": len(started),
            "kept_from_the_base_without_regeneration": len(kept_pages),
            "of_those_starting_the_base_browser": len(kept_starting),
            "first_of_those": kept_starting[:20],
        },
        "headers_against_the_base": headers_change,
        "worker_configuration_sha256": sha(configuration.encode("utf-8")),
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
        "changed_by_kind": counts(changed),
        "added_by_kind": counts(added),
        "metadata_changes": metadata,
        "all_base_paths_retained": True,
        "catalog_manifest_unchanged": not catalog,
        "limits": {
            "files": PAID_FILES,
            "file_bytes": MAX_FILE,
            "largest_file_bytes": max(row["bytes"] for row in rows.values()),
            "headroom": tool.headroom(rows),
        },
        "planner_refresh": refresh["receipt"] if refresh else None,
        "generated_plan_summary": public_release._plain(plan.summary),
        "remaining_gates": [
            "Adam's word before it is uploaded to the staging Worker",
            "never uploaded to any other Worker or to Pages",
        ],
    }
    if catalog:
        receipt.update(
            candidate_run=str(checked(args.run)),
            candidate_attempt_sha256=ready["attempt_sha256"],
            implementation_hash=ready["implementation_hash"],
        )
    save(release / "preparation.json", receipt)
    shown = {
        key: receipt[key]
        for key in (
            "status",
            "worker",
            "files",
            "bytes",
            "changed_files",
            "added_files",
            "changed_pages",
            "added_pages",
            "changed_other",
            "added_other",
            "pages",
            "inventory_sha256",
        )
    }
    print(json.dumps({**shown, "warnings": receipt["limits"]["headroom"]["warnings"]}, indent=1))


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n", 1)[0])
    parser.add_argument(
        "--source", type=Path, required=True, help="Clean checkout of the commit being built"
    )
    parser.add_argument("--expected-commit", required=True)
    parser.add_argument(
        "--base-release",
        type=Path,
        required=True,
        help="A release folder (public, planner-input, inventory): production or staging",
    )
    parser.add_argument(
        "--base-commit", required=True, help="Commit the base release was built from"
    )
    parser.add_argument(
        "--staging-browser",
        type=Path,
        required=True,
        help="The folder node build.mjs --staging-output wrote, from this same source",
    )
    parser.add_argument("--release", type=Path, required=True, help="Fresh folder for this site")
    parser.add_argument(
        "--compatibility-date",
        required=True,
        help="The staging Worker's compatibility date, for its configuration",
    )
    parser.add_argument("--allow-invitation-change", action="store_true")
    parser.add_argument(
        "--allow-base-app-pages",
        action="store_true",
        help="Keep pages of the base that start the app and that this source no longer "
        "generates, as the base has them. They start the base's browser, not the staging "
        "build, and do not work behind Access",
    )
    parser.add_argument(
        "--allow-headers-change",
        action="store_true",
        help="Permit a recorded _headers diff beyond the one noindex line that staging adds",
    )
    parser.add_argument(
        "--allow-redirects-change",
        action="store_true",
        help="As for an interface release: permits a _redirects diff, and adds the generated "
        "block of alternative page addresses where the base has none. Staging only",
    )
    parser.add_argument(
        "--release-date", help="Explicit YYYY-MM-DD; required whenever any sitemap changes"
    )
    parser.add_argument("--git", default="git")
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    tool.GIT, tool.SOURCE = args.git, checked(args.source)
    prepare(args)


if __name__ == "__main__":
    main()
