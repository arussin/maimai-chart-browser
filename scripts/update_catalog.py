"""Owner-run catalog preparation and publication. Never runs on a schedule or PR.

prepare produces an immutable candidate, change report and checksummed receipt.
publish and refresh are retired; publication goes through the release driver.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import urllib.request
from pathlib import Path

from maimai_intelligence import corpus_update
from maimai_intelligence.corpus_update import (
    chart_changes as chart_changes,
)
from maimai_intelligence.corpus_update import (
    file_inventory as file_inventory,
)
from maimai_intelligence.corpus_update import (
    previous_public_identity as previous_public_identity,
)
from maimai_intelligence.corpus_update import (
    published_public as published_public,
)
from maimai_intelligence.corpus_update import (
    retain_history as retain_history,
)
from maimai_intelligence.corpus_update import (
    retained_browser_features as retained_browser_features,
)
from maimai_intelligence.corpus_update import (
    source_package as source_package,
)
from maimai_intelligence.public_release import build_public_release as build_public_release
from maimai_intelligence.snapshots import read_json
from maimai_intelligence.source_identity import (
    source_implementation_hash,
    verified_source_implementation_hash,
)
from maimai_intelligence.store_lock import writer_lock as writer_lock

REPOSITORY = "arussin/maimai-chart-browser"
OWNER = "arussin"
PROJECT = "maimai-party"
RETIRED_PUBLICATION = (
    "Direct catalog publish and refresh are retired. Use scripts/update_catalog.py prepare "
    "with explicit --previous-browser, --previous-public, --package and --registry in a "
    "store without latest.json; assemble with scripts/prepare_data_release.py (or "
    "scripts/prepare_interface_release.py for interface changes), then use "
    "scripts/release_driver.py."
)
REPO_ROOT = Path(__file__).resolve().parents[1]


def implementation_hash(root=REPO_ROOT):
    return source_implementation_hash(Path(root))


def prepare_update(store, previous_browser, **options):
    """Owner defaults around the installed preparation service."""
    # Resolve the fallback from the same preceding publication under the store lock.
    options["export_artwork_from_previous_public"] = options.get("export_artwork_source") is None
    # Fixed owner publication policy; installed synthetic preparations remain opt-in.
    options["preserve_web_analytics"] = True
    options.setdefault("registry_seed", REPO_ROOT / "registry")
    if options.get("coverage_reviews") is None:
        options["coverage_reviews"] = read_json(REPO_ROOT / "config/coverage-reviews.json")
    return corpus_update.prepare_update(
        store,
        previous_browser,
        implementation=lambda: verified_source_implementation_hash(REPO_ROOT),
        **options,
    )


def verify_candidate(run):
    receipt = corpus_update.verify_candidate(
        run, implementation=lambda: verified_source_implementation_hash(REPO_ROOT)
    )
    from maimai_intelligence.export_artwork import _assets, read_export_artwork_manifest

    required = {
        name: {"bytes": row["bytes"], "sha256": row["sha256"]}
        for name, row in _assets(read_export_artwork_manifest()).items()
    }
    inputs = receipt.get("release_inputs", {})
    if (
        inputs.get("preserve_web_analytics") is not True
        or not required
        or inputs.get("export_artwork") != required
        or any(receipt["files"].get(name) != row for name, row in required.items())
    ):
        raise ValueError(
            "Owner publication requires Web Analytics and complete current export artwork; "
            "prepare a new owner candidate with --export-artwork-source or --previous-public"
        )
    return receipt


def command(args, *, cwd=REPO_ROOT, env=None):
    return subprocess.run(  # noqa: S603 -- argument arrays, no shell.
        args, cwd=cwd, env=env, check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()


def public_manifest(url):
    from maimai_intelligence.mai_notes import NoRedirect

    if not re.fullmatch(
        r"https://(?:maimai\.party|[0-9a-f]+\.maimai-party\.pages\.dev)/manifest.json", url
    ):
        raise ValueError("Unexpected publication verification URL")
    request = urllib.request.Request(  # noqa: S310 -- fixed official site/deployment allowlist.
        url, headers={"User-Agent": "maimai.party-owner-update/1", "Cache-Control": "no-cache"}
    )
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("Public manifest exceeds its size limit")
    return raw


def publish_update(
    run,
    *,
    gh="gh",
    git="git",
    node="node",
    wrangler="node_modules/wrangler/bin/wrangler.js",
    runner=command,
    fetch_manifest=public_manifest,
):
    raise ValueError(RETIRED_PUBLICATION)


def refresh_latest(
    store,
    *,
    offline=False,
    replay_sources=None,
    capacity_review=None,
    capacity_sha256=None,
    reassess_captured_policy=False,
    player_maishift=None,
    export_artwork_source=None,
    release_date=None,
):
    raise ValueError(RETIRED_PUBLICATION)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser(
        "prepare", help="Prepare a candidate and change report without publishing"
    )
    prepare.add_argument("--store", type=Path, required=True)
    prepare.add_argument("--previous-browser", type=Path, required=True)
    prepare.add_argument(
        "--previous-public",
        type=Path,
        help="Retain preceding public startup references and permalink identities exactly",
    )
    source = prepare.add_mutually_exclusive_group()
    source.add_argument("--package", type=Path, help="Reuse an accepted package without reanalysis")
    source.add_argument(
        "--revision", help="Acquire the reviewed SOURCE_LOCK commit and analyze changes"
    )
    prepare.add_argument("--artwork-cache", type=Path)
    prepare.add_argument("--mai-notes-snapshot", type=Path)
    prepare.add_argument(
        "--registry",
        type=Path,
        help="Use an accepted persistent inventory and optional retained enrichments",
    )
    prepare.add_argument("--overrides", type=Path)
    prepare.add_argument("--offline", action="store_true")
    prepare.add_argument(
        "--replay-sources", type=Path, help="Replay a retained source-captures.json offline"
    )
    refresh = commands.add_parser(
        "refresh", help="Retired; use prepare with explicit previous inputs"
    )
    refresh.add_argument("--store", type=Path, required=True)
    refresh.add_argument("--offline", action="store_true")
    refresh.add_argument("--replay-sources", type=Path)
    for action in (prepare, refresh):
        action.add_argument("--release-date", help="Explicit sitemap change date, YYYY-MM-DD")
        action.add_argument(
            "--export-artwork-source",
            type=Path,
            help="Complete reviewed export artwork; defaults to the verified preceding public tree",
        )
        action.add_argument(
            "--player-maishift",
            action=argparse.BooleanOptionalAction,
            default=None,
            help="Override capability; otherwise preserve the preceding public configuration",
        )
        action.add_argument(
            "--reassess-captured-policy",
            action="store_true",
            help=(
                "Reassess retained source captures under the current policy; "
                "not an exact old-policy replay"
            ),
        )
        action.add_argument(
            "--capacity-review",
            type=Path,
            help="Private reviewed capacity evidence, for Pages or for the site Worker; "
            "default is 20,000 files",
        )
        action.add_argument(
            "--capacity-sha256", help="Explicitly reviewed SHA256 of the capacity review"
        )
    publish = commands.add_parser("publish", help="Retired; use the release driver")
    publish.add_argument("run", type=Path)
    publish.add_argument("--gh", default="gh")
    publish.add_argument("--git", default="git")
    publish.add_argument("--node", default="node")
    publish.add_argument("--wrangler", default="node_modules/wrangler/bin/wrangler.js")
    args = vars(parser.parse_args(argv))
    action = args.pop("command")
    if action in ("publish", "refresh"):
        raise ValueError(RETIRED_PUBLICATION)
    result = {"prepare": prepare_update, "refresh": refresh_latest, "publish": publish_update}[
        action
    ](**args)
    print(str(result) if isinstance(result, Path) else json.dumps(result))


if __name__ == "__main__":
    main()
