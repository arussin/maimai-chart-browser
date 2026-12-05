"""Offline owner release gates. Prints upload commands; never executes Wrangler.

Run with python -B -m scripts.release_driver. Preparation uses a JSON specification;
deployment observations and approval are supplied explicitly, never fetched.

In both-hosts mode, a specification with a ``worker`` section publishes one version of a
Worker with static assets, beside Pages: the version is uploaded and checked after the Pages
preview, named in the approval, and deployed after Pages production. Such a release runs
each of its four commands through ``run_release_command``, which asks this module for the
command at that moment, after every gate has been checked again, and writes the receipt the
stage is then recorded with.

Worker-only production uses just the Worker stages, with its own approval,
deployment and retention chain and numbered recovery records.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from scripts import prepare_data_release as data
from scripts import prepare_interface_release as tool
from scripts import site_worker

PROJECT = "maimai-party"
SCHEMA = "maimai-release-driver-1"
WORKER_ONLY_SCHEMA = "maimai-release-driver-2"
RECEIPT_SCHEMA = "maimai-release-command-receipt-2"
WORKER_ONLY_RECEIPT_SCHEMA = "maimai-release-command-receipt-3"
# The first form carried no reading of the account before a production stage. It was never
# used for a published release; a receipt in it is named for what it is and refused.
EARLIER_RECEIPT_SCHEMA = "maimai-release-command-receipt-1"
PAGES_STAGES = ("preview", "production")
WORKER_STAGES = ("worker-version", "worker-deploy", "worker-rollback")
# The stages that change what is published. Before each, the account is read again.
PRODUCTION_STAGES = ("production", "worker-deploy")
# The hostname visitors use. A route from it to the site Worker is the cutover.
PRODUCTION_HOST = str(urlsplit(tool.LIVE_MANIFEST).hostname)
WORKER_FIELDS = ("name", "compatibility_date", "account_id", "base_version", "serves_production")
PAGES_EVIDENCE = "owner-supplied; no hosting or uploader call by driver"
WORKER_EVIDENCE = "owner-supplied checks and the command's receipt; no hosting call by driver"
# What the archiver leaves out of a retained release: uploader caches.
ARCHIVE_SKIPS = frozenset({".wrangler", "cache", "node_modules"})
# How far ahead of this clock a recorded time may be before it is taken for a mistake.
CLOCK_ALLOWANCE = timedelta(minutes=5)
# The record each stage leaves, in the order the stages run.
RECORDS = {
    "preview": "preview-upload.json",
    "worker-version": "worker-version.json",
    "production": "deployment.json",
    "worker-deploy": "worker-deployment.json",
}
# The records that exist before a stage's command runs. Its receipt is bound to them.
MODE_STAGES = {
    "both-hosts": {
        "preview": (),
        "worker-version": ("preview-upload.json",),
        "production": ("preview-upload.json", "worker-version.json", "production-gate.json"),
        "worker-deploy": (
            "preview-upload.json",
            "worker-version.json",
            "production-gate.json",
            "deployment.json",
        ),
    },
    "worker-only": {
        "worker-version": (),
        "worker-deploy": ("worker-version.json", "production-gate.json"),
        "worker-rollback": ("worker-version.json", "production-gate.json"),
    },
}
EARLIER_RECORDS = MODE_STAGES["both-hosts"]  # Historical callers.
ALL_STAGES = tuple(dict.fromkeys(stage for stages in MODE_STAGES.values() for stage in stages))


def worker_only(state):
    return site_worker.release_context(state["spec"])[0] == "worker-only"


def target_host(state):
    return site_worker.release_host(state["spec"])


def stages(state):
    mode, _ = site_worker.release_context(state["spec"])
    return {
        stage: earlier
        for stage, earlier in MODE_STAGES[mode].items()
        if stage in PAGES_STAGES or "worker" in state["spec"]
    }


def require_stage(state, stage):
    if not worker_only(state) and stage in WORKER_STAGES and "worker" not in state["spec"]:
        raise ValueError("This release has no Worker section")
    tool.require(stage in stages(state), "Stage is outside the selected release mode")


def preparation_worker(spec):
    return {key: spec["worker"][key] for key in ("name", "account_id", "zone_id", "base_version")}


def digest(path, limit=256 * 1024**2):
    """SHA-256 of a regular file within the limit. Read in blocks: the records are read
    again at every gate, and asking for the whole limit at once costs time on each read."""
    path = tool.checked(path)
    tool.require(path.is_file(), "Expected a regular file: " + str(path))
    value, size = hashlib.sha256(), 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            size += len(block)
            tool.require(size <= limit, "Input exceeds its read limit: " + str(path))
            value.update(block)
    return value.hexdigest()


def clock():
    return datetime.now(UTC)


def moment(value):
    tool.require(isinstance(value, str), "A time is text with an explicit timezone")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    tool.require(parsed.utcoffset() is not None, "An explicit timezone is required")
    return parsed


def timestamp(value):
    moment(value)
    return value


def is_uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def upload_argv(release, state, stage):
    require_stage(state, stage)
    spec = state["spec"]
    return [
        spec["node"],
        spec["wrangler"],
        "pages",
        "deploy",
        str(release / "public"),
        "--project-name",
        PROJECT,
        "--branch",
        "main" if stage == "production" else spec["preview_branch"],
        "--commit-hash",
        spec["expected_commit"],
        "--commit-dirty=false",
        "--no-bundle",
    ]


def worker_config(spec, release):
    """Wrangler's configuration for this release's Worker version. It names no route:
    versions never touch routes, and the production route has one owner elsewhere."""
    worker = spec["worker"]
    return site_worker.configuration(
        worker["name"], worker["compatibility_date"], Path(release) / "public"
    )


def worker_argv(release, state, stage, version=None):
    """The two Worker commands, in the forms run against the account on November 29, 2026:
    the upload takes its name from the configuration, the deploy from ``--name``."""
    require_stage(state, stage)
    spec = state["spec"]
    message = ["--message", spec["kind"] + " release " + spec["expected_commit"][:12]]
    start = [spec["node"], spec["wrangler"], "versions"]
    if stage == "worker-version":
        return [*start, "upload", "--config", str(release / "worker.jsonc"), *message]
    tool.require(stage in ("worker-deploy", "worker-rollback") and version, "Unknown Worker stage")
    return [*start, "deploy", version + "@100%", "-y", "--name", spec["worker"]["name"], *message]


def powershell(argv):
    return "& " + " ".join("'" + item.replace("'", "''") + "'" for item in argv)


def loaded_library():
    """The library file this interpreter imports; a release must use its own source."""
    import maimai_intelligence.public_release as library

    return Path(library.__file__).resolve()


def validate_worker(
    worker, base_release=None, *, mode="both-hosts", environment="production", kind=None
):
    """The worker section: which Worker, on which account, replacing which version, and
    whether it already answers the production hostname. When a release is prepared, the
    version is also held against what its base release recorded."""
    fields = set(WORKER_FIELDS)
    if mode == "worker-only":
        fields.add("zone_id")
        tool.require(isinstance(worker, dict), "Expected a worker section")
        if environment == "production":
            tool.require(
                worker.get("name") == "maimai-party-site", "Production Worker name required"
            )
        tool.require(
            worker.get("serves_production", True) is True, "Worker-only must serve production"
        )
        worker.setdefault("serves_production", True)
        tool.require(site_worker.valid_account(worker.get("zone_id")), "Invalid zone_id")
    tool.require(
        isinstance(worker, dict) and set(worker) == fields,
        "The worker section takes exactly: " + ", ".join(sorted(fields)),
    )
    name = worker["name"]
    tool.require(site_worker.valid_name(name), "Invalid Worker name")
    tool.require(
        site_worker.valid_compatibility_date(worker["compatibility_date"]),
        "Invalid Worker compatibility date",
    )
    tool.require(
        isinstance(worker["account_id"], str)
        and re.fullmatch(r"[0-9a-f]{32}", worker["account_id"]) is not None,
        "The Worker's account_id is the 32-character account identifier",
    )
    tool.require(
        is_uuid(worker["base_version"]),
        "The Worker's base_version is the full UUID of the version deployed now",
    )
    tool.require(
        type(worker["serves_production"]) is bool,
        "The Worker's serves_production is a JSON boolean",
    )
    if base_release is None:
        return
    if mode == "worker-only":
        site_worker.worker_base(Path(base_release), worker, environment=environment, kind=kind)
        return
    previous = Path(base_release) / "worker-deployment.json"
    if previous.is_file():
        earlier = tool.read(previous)
        tool.require(
            earlier.get("worker") == name and earlier.get("version_id") == worker["base_version"],
            "The Worker's base_version is not the version its base release deployed",
        )


def validate_spec(spec):
    mode, environment = site_worker.release_context(spec)
    spec = dict(spec)
    if mode == "both-hosts":
        spec = {key: value for key, value in spec.items() if key != "release_mode"}
    else:
        tool.require(
            spec.get("environment") == environment, "Worker-only requires an explicit environment"
        )
    common = {
        "kind",
        "source",
        "expected_commit",
        "base_release",
        "base_deployment",
        "release",
        "hosting_check",
        "observed_manifest",
        "node",
        "wrangler",
        "wrangler_sha256",
        "preview_branch",
    }
    staging = environment == "staging-rehearsal"
    kind = spec.get("kind")
    if mode == "worker-only":
        common -= {"base_deployment", "preview_branch"}
        common |= {"release_mode", "environment", "worker", "transition_acceptance"}
    if staging:
        common -= {"transition_acceptance"}
        common |= {"staging_browser", "base_commit"}
        if kind == "interface":
            common.add("release_date")
    tool.require(kind in ("interface", "catalog"), "Expected interface or catalog release")
    required = common | (
        {"base_commit"} if kind == "interface" else {"run", "export_artwork_source"}
    )
    optional = (
        {
            "git",
            "export_artwork_source",
            "release_date",
            "allow_headers_change",
            "allow_redirects_change",
            "allow_invitation_change",
        }
        if kind == "interface"
        else {"git"}
    ) | {"worker", "web_analytics_token", "without_web_analytics"}
    if staging:
        optional |= {"staging_baseline_checks"}
        optional -= {"web_analytics_token", "without_web_analytics"}
        if kind == "interface":
            optional.discard("export_artwork_source")
    tool.require(
        required <= spec.keys() <= required | optional, "Missing or unknown release inputs"
    )
    if staging and kind == "interface":
        from maimai_intelligence.sitemap_dates import validate_release_date

        tool.require(spec["release_date"] is not None, "Interface rehearsal requires release_date")
        validate_release_date(spec["release_date"])
    spec = dict(spec)
    from maimai_intelligence.web_analytics import validate_token

    if "web_analytics_token" in spec:
        validate_token(spec["web_analytics_token"])
    tool.require(
        type(spec.get("without_web_analytics", False)) is bool,
        "without_web_analytics must be a JSON boolean",
    )
    tool.require(
        not (spec.get("without_web_analytics") and "web_analytics_token" in spec),
        "Choose a token or without_web_analytics",
    )
    for name in ("expected_commit", *(["base_commit"] if kind == "interface" or staging else [])):
        tool.require(re.fullmatch(r"[0-9a-f]{40}", spec[name]), "Use a full commit SHA")
    if mode == "both-hosts":
        UUID(spec["base_deployment"])
        tool.require(
            re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", spec["preview_branch"])
            and spec["preview_branch"] != "main",
            "Preview branch must differ from main",
        )
    for name in ("allow_headers_change", "allow_redirects_change", "allow_invitation_change"):
        tool.require(type(spec.get(name, False)) is bool, "Opt-ins must be JSON booleans")
    for name in (
        "source",
        "base_release",
        "release",
        "hosting_check",
        "observed_manifest",
        "node",
        "wrangler",
        "run",
        "export_artwork_source",
        "transition_acceptance",
        "staging_browser",
        "staging_baseline_checks",
    ):
        if name in spec:
            spec[name] = str(tool.checked(spec[name]))
    if "worker" in spec:
        tool.require(isinstance(spec["worker"], dict), "Expected a worker section")
        spec["worker"] = dict(spec["worker"])
        validate_worker(
            spec["worker"],
            None if staging else spec["base_release"],
            mode=mode,
            environment=environment,
            kind=spec["kind"],
        )
        if staging:
            from scripts import staging_rehearsal

            staging_rehearsal.validate_base(spec)
    for name in ("hosting_check", "observed_manifest", "node", "wrangler"):
        tool.require(Path(spec[name]).is_file(), "Missing input: " + name)
    tool.require(digest(spec["wrangler"]) == spec["wrangler_sha256"], "Reviewed Wrangler changed")
    # Both owner tools import the library in this interpreter. Never silently use
    # a different checkout's installed library for the claimed source commit.
    tool.require(
        loaded_library() == Path(spec["source"]) / "src/maimai_intelligence/public_release.py",
        "Set PYTHONPATH to the release source's src directory and repository",
    )
    return spec


def summarize(base, release, prior, rows):
    changed = sorted(name for name in rows if name in prior and rows[name] != prior[name])
    added = sorted(rows.keys() - prior.keys())
    removed = sorted(prior.keys() - rows.keys())
    tool.require(not removed, "A previously published path would disappear")
    for name in rows.keys() & prior.keys():
        if name.startswith(tool.IMMUTABLE):
            tool.require(rows[name] == prior[name], "Immutable published bytes changed: " + name)

    def diff(name):
        old = tool.raw_file(base / "public" / name) if name in prior else b""
        new = tool.raw_file(release / "public" / name) if name in rows else b""
        return tool.text_diff(old, new, name)

    dates = {}
    for name in sorted(rows):
        if name.startswith("sitemap") and name.endswith(".xml"):
            values = {}
            for label, root, inventory in (("previous", base, prior), ("candidate", release, rows)):
                counts = {}
                if name in inventory:
                    xml = ET.fromstring(tool.raw_file(root / "public" / name))  # noqa: S314
                    for entry in xml:
                        date_text = entry.findtext(
                            "{http://www.sitemaps.org/schemas/sitemap/0.9}lastmod"
                        )
                        counts[date_text or "undated"] = counts.get(date_text or "undated", 0) + 1
                values[label] = counts
            dates[name] = values
    return {
        "files": len(rows),
        "changed_files": changed,
        "added_files": added,
        "removed_files": removed,
        "changed_pages": [name for name in changed if name.endswith(".html")],
        "added_pages": [name for name in added if name.endswith(".html")],
        "headers_diff": diff("_headers"),
        "redirects_diff": diff("_redirects"),
        "sitemap_dates": dates,
    }


def prepare(spec_path):
    spec = validate_spec(tool.read(spec_path))
    release = Path(spec["release"])
    tool.require(not release.exists(), "Release already exists; use a fresh folder")
    # Before anything is built: the Worker is where the section says it is. The prepare tool
    # checks the Pages part of the same file.
    worker_hosting = (
        site_worker.checked_hosting(
            Path(spec["hosting_check"]), spec["worker"], site_worker.release_host(spec), clock()
        )
        if "worker" in spec
        else None
    )
    args = argparse.Namespace(
        **{
            "export_artwork_source": None,
            "release_date": None,
            "allow_headers_change": False,
            "allow_redirects_change": False,
            "allow_invitation_change": False,
            **spec,
        }
    )
    staging = spec.get("environment") == "staging-rehearsal"
    if spec.get("release_mode") == "worker-only" and not staging:
        args.worker = preparation_worker(spec)
    tool.GIT, tool.SOURCE = spec.get("git", "git"), Path(spec["source"])
    if staging:
        from scripts import staging_rehearsal

        staging_rehearsal.prepare(args)
    else:
        (tool if spec["kind"] == "interface" else data).prepare(args)
    prior, _, _, base_analytics = tool.baseline(Path(spec["base_release"]), staging=staging)
    rows, inventory_sha, _, analytics = tool.baseline(release, staging=staging)
    receipt = tool.read(release / "preparation.json")
    if spec.get("release_mode") == "worker-only":
        from scripts import worker_release

        worker_release.preparation(sys.modules[__name__], release, spec, receipt)
    tool.require(receipt["inventory_sha256"] == inventory_sha, "Preparation inventory mismatch")
    if worker_hosting is not None:
        # The prepare tool read the same file for its own part, and keeps the whole of it.
        tool.require(
            digest(spec["hosting_check"]) == worker_hosting["sha256"]
            and same_reading(worker_hosting, receipt.get("hosting_check")),
            "The hosting check changed while the release was being prepared",
        )
    tool.require("web_analytics" in receipt, "Preparation requires a Web Analytics record")
    token = (
        None if staging else tool.analytics_choice(args, Path(spec["base_release"]), base_analytics)
    )
    tool.require(
        analytics["enabled"] == (token is not None)
        and analytics["token_sha256"] == (tool.sha(token.encode()) if token else None),
        "Web Analytics choice differs from the release specification",
    )
    # A kept page is one this release took from its base untouched. Here both inventories
    # are at hand, so the record's list is held to exactly that.
    tool.require(
        all(
            name in prior and rows.get(name) == prior[name]
            for name in analytics["kept_approved_pages"]
        ),
        "A page the Web Analytics record calls kept is not the base release's page",
    )
    summary = summarize(Path(spec["base_release"]), release, prior, rows)
    summary["web_analytics"] = analytics
    tool.save(release / "review-summary.json", summary)
    state = {
        "schema": WORKER_ONLY_SCHEMA if spec.get("release_mode") == "worker-only" else SCHEMA,
        "spec": spec,
        "preparation_sha256": digest(release / "preparation.json"),
        "summary_sha256": digest(release / "review-summary.json"),
        "inventory_sha256": inventory_sha,
        "node_sha256": digest(spec["node"]),
    }
    if "worker" in spec:
        with tool.checked(release / "worker.jsonc").open(
            "x", encoding="utf-8", newline="\n"
        ) as out:
            out.write(worker_config(spec, release))
        state["worker_config_sha256"] = digest(release / "worker.jsonc")
        # What the account showed of the Worker when the release was prepared.
        state["worker_hosting"] = worker_hosting
    if worker_only(state) and not staging:
        # Keep the actual acceptance, not a path that may disappear before retention.
        (release / "transition-acceptance.json").write_bytes(
            tool.raw_file(spec["transition_acceptance"])
        )
        if spec["kind"] == "catalog":
            capacity = Path(spec["run"]) / "capacity"
            (release / "capacity").mkdir()
            for path in sorted(capacity.iterdir()):
                tool.require(path.is_file(), "Capacity evidence must be regular files")
                (release / "capacity" / path.name).write_bytes(tool.raw_file(path))
            state["capacity_review_sha256"] = digest(release / "capacity/review.json")
            tool.require(
                state["capacity_review_sha256"] == receipt["capacity_review_sha256"],
                "Copied capacity review differs from preparation",
            )
            state["capacity_checked_at"] = receipt["capacity_checked_at"]
    tool.save(release / "driver.json", state)
    print(
        json.dumps(
            {
                **{
                    key: len(summary[key])
                    for key in (
                        "changed_files",
                        "added_files",
                        "removed_files",
                        "changed_pages",
                        "added_pages",
                    )
                },
                "files": summary["files"],
                "headers_diff": summary["headers_diff"],
                "redirects_diff": summary["redirects_diff"],
                "sitemap_dates": summary["sitemap_dates"],
                "file_lists": str(release / "review-summary.json"),
            },
            indent=2,
        )
    )
    print(
        "Next: review these changes, then request upload-command --stage "
        + next(iter(stages(state)))
        + "."
    )


def same_reading(observed, hosting):
    """Whether the driver's reading of the Worker is the one in a hosting check as kept."""
    return isinstance(hosting, dict) and all(
        name in observed and observed[name] == hosting.get(name)
        for name in ("observed_at", "account_id", "worker")
        + (
            site_worker.CONTEXT_FIELDS
            if site_worker.WORKER_ONLY_SCHEMA in (observed.get("schema"), hosting.get("schema"))
            else ()
        )
    )


def load(release):
    release = tool.checked(release)
    state = tool.read(release / "driver.json")
    tool.require(
        state.get("schema") == (WORKER_ONLY_SCHEMA if worker_only(state) else SCHEMA),
        "Unknown driver receipt",
    )
    tool.require(state["spec"]["release"] == str(release), "Release moved; review its bindings")
    tool.require(
        digest(release / "preparation.json") == state["preparation_sha256"],
        "Preparation receipt changed",
    )
    tool.require(
        digest(release / "review-summary.json") == state["summary_sha256"], "Review summary changed"
    )
    rows, inventory_sha, manifest, _ = tool.baseline(
        release, staging=state["spec"].get("environment") == "staging-rehearsal"
    )
    tool.require(inventory_sha == state["inventory_sha256"], "Release inventory changed")
    if "worker" in state["spec"]:
        worker = state["spec"]["worker"]
        # The base release is not read again here: it was at preparation, and its folder
        # may since have been archived.
        validate_worker(
            worker,
            mode="worker-only" if worker_only(state) else "both-hosts",
            environment=state["spec"].get("environment", "production"),
        )
        if worker_only(state):
            from scripts import worker_release

            worker_release.preparation(
                sys.modules[__name__],
                release,
                state["spec"],
                tool.read(release / "preparation.json"),
                retained=True,
            )
            worker_release.capacity_binding(sys.modules[__name__], release, state)
        # The section still agrees with what the account showed when the release was
        # prepared, as the preparation receipt keeps it. Its age is not judged here: the
        # production stages read the account again.
        tool.require(
            "worker_hosting" in state,
            "This release was prepared before the Worker's hosting check was kept with it. "
            "Nothing was published from such a release; prepare it again",
        )
        observed = state["worker_hosting"]
        hosting = tool.read(release / "preparation.json").get("hosting_check")
        tool.require(
            isinstance(observed, dict) and same_reading(observed, hosting),
            "The reading of the Worker is not the one the release was prepared with",
        )
        site_worker.checked_observation(
            observed,
            worker,
            target_host(state),
            moment(observed["observed_at"]),
            (worker["base_version"],),
            site_worker.MAX_CHECK_AGE,
        )
        tool.require(
            digest(release / "worker.jsonc") == state["worker_config_sha256"]
            and tool.raw_file(release / "worker.jsonc").decode()
            == worker_config(state["spec"], release),
            "Worker configuration changed",
        )
    # Two facts of the release just verified, which its records repeat. Held in memory only.
    state["verified"] = {"files": len(rows), "catalog_default": manifest.get("default")}
    return release, state, rows, manifest


def uploader(state):
    spec = state["spec"]
    tool.require(digest(spec["wrangler"]) == spec["wrangler_sha256"], "Reviewed Wrangler changed")
    tool.require(digest(spec["node"]) == state["node_sha256"], "Reviewed Node changed")


def checked_checks(value, release, stage):
    tool.require(isinstance(value, dict) and value.get("passed") is True, "Checks did not pass")
    checks = value.get("checks")
    tool.require(isinstance(checks, dict) and bool(checks), "Describe the checks performed")
    tool.require(
        all(v is True or isinstance(v, str) and v.strip() for v in checks.values()),
        "Checks must have positive results, with failures resolved before recording",
    )
    expected = digest(release / "public/manifest.json")
    tool.require(value.get("manifest_sha256") == expected, "Deployment manifest check mismatch")
    if stage == "production":
        tool.require(value.get("live_manifest_sha256") == expected, "Live manifest check mismatch")
    return value


def serving(state):
    """Whether the Worker, not Pages, answers the production hostname for this release."""
    worker = state["spec"].get("worker")
    return worker is not None and (worker_only(state) or worker["serves_production"])


def stage_checks(value, release, state, stage):
    """The checks a stage is recorded with. Whichever host answers the production hostname
    must show the release's manifest there: Pages until the cutover, the Worker after it.
    The other is checked at its own deployment or version address."""
    live = stage == ("worker-deploy" if serving(state) else "production")
    checks = checked_checks(value, release, "production" if live else "preview")
    if stage == "worker-version" or (stage == "worker-deploy" and live):
        tool.require(
            "comparison" in checks["checks"],
            "Record the comparison of the Worker with the release under checks.comparison",
        )
    if stage == "worker-deploy":
        tool.require(
            "deployment_status" in checks["checks"],
            "Record what wrangler deployments status showed under checks.deployment_status",
        )
    if worker_only(state):
        required = ("browser",) if stage == "worker-version" else ("convergence",)
        tool.require(
            all(key in checks["checks"] for key in required),
            "Worker-only checks require browser acceptance or sustained convergence",
        )
    return checks


def receipt_binding(release, state, stage):
    """What a receipt is bound to: the release as prepared and specified, the tools, and
    every record made before the stage. A receipt from another release, stage or state, or
    from before the specification in driver.json was changed, does not match."""
    require_stage(state, stage)
    bound = {
        "driver.json": digest(release / "driver.json"),
        "preparation_sha256": state["preparation_sha256"],
        "inventory_sha256": state["inventory_sha256"],
        "worker_config_sha256": state["worker_config_sha256"],
        "node_sha256": state["node_sha256"],
        "wrangler_sha256": state["spec"]["wrangler_sha256"],
    }
    for name in stages(state)[stage]:
        bound[name] = digest(release / name)
    return bound


def checked_receipt(
    value, release, state, stage, argv, ran_at, not_before=None, *, bound=None, versions=None
):
    """A receipt run_release_command wrote for this stage of this release: the driver's own
    command, run to the end and to success on the release's account, in order."""
    tool.require(
        not isinstance(value, dict) or value.get("schema") != EARLIER_RECEIPT_SCHEMA,
        "This receipt is in the recorder's first form, which no published release used. "
        "Run the stage again with the current recorder",
    )
    tool.require(
        isinstance(value, dict)
        and value.get("schema")
        == (WORKER_ONLY_RECEIPT_SCHEMA if worker_only(state) else RECEIPT_SCHEMA),
        "Not a command receipt",
    )
    tool.require(
        value.get("outcome") == "completed",
        "This run is not recorded as completed. Find out what it did before recording or "
        "repeating it",
    )
    tool.require(
        value.get("release") == str(release)
        and value.get("stage") == stage
        and value.get("argv") == argv
        and value.get("bound")
        == (receipt_binding(release, state, stage) if bound is None else bound),
        "Receipt is for a different command, stage or state of the release",
    )
    tool.require(
        value.get("account_id") == state["spec"]["worker"]["account_id"],
        "Receipt names a different account",
    )
    tool.require(
        type(value.get("exit_code")) is int and value["exit_code"] == 0,
        "The recorded command did not succeed",
    )
    seconds = value.get("seconds")
    tool.require(
        type(seconds) in (int, float) and math.isfinite(seconds) and seconds >= 0,
        "Receipt lacks the elapsed time",
    )
    started, finished = moment(value.get("started_at")), moment(value.get("finished_at"))
    tool.require(
        started <= finished <= moment(ran_at),
        "Receipt times are out of order: a command starts, finishes, and is then reported",
    )
    tool.require(
        not_before is None or started >= moment(not_before),
        "The command ran before the gate it follows",
    )
    tool.require(isinstance(value.get("observed"), dict), "Receipt lacks what the command reported")
    if worker_only(state):
        snapshots = sorted(release.glob("command-*.json"))
        tool.require(
            [path.name for path in snapshots]
            == [f"command-{i:04d}.json" for i in range(1, len(snapshots) + 1)]
            and any(tool.read(path) == value for path in snapshots),
            "Receipt differs from the retained recorder attempt",
        )
        tool.require(
            value.get("preparation_observed") == state["worker_hosting"],
            "Receipt preparation observation changed",
        )
        site_worker.checked_observation(
            value["preparation_observed"],
            state["spec"]["worker"],
            target_host(state),
            moment(state["worker_hosting"]["observed_at"]),
            (state["spec"]["worker"]["base_version"],),
            site_worker.MAX_CHECK_AGE,
        )
    if stage in PRODUCTION_STAGES or stage == "worker-rollback":
        # The account as it was read just before the command ran.
        site_worker.checked_observation(
            value.get("worker_observed"),
            state["spec"]["worker"],
            target_host(state),
            started,
            expected_versions(release, state, stage) if versions is None else versions,
            site_worker.MAX_ACTION_AGE,
        )
    else:
        tool.require(
            value.get("worker_observed") is None,
            "Only a production stage's receipt carries a reading of the Worker",
        )
    return value


def expected_versions(release, state, stage):
    """The versions the Worker may be at just before a production stage: the one the release
    was built on, or, when a deploy is repeated, the approved one already in place."""
    base = state["spec"]["worker"]["base_version"]
    if stage == "worker-deploy":
        return (base, worker_version_record(release, state)["version_id"])
    return (base,)


def named(value):
    return isinstance(value, str) and bool(value.strip())


def pages_upload(event, release, state, stage, not_before=None):
    """A Pages upload as recorded. A release with a worker section runs every command
    through the recorder, so the whole event is checked, receipt included. A release
    without the section has no receipts and is read as before."""
    if "worker" not in state["spec"]:
        tool.require("receipt" not in event, "Receipts belong to a release with a worker section")
        return
    fields = {
        "deployment_id",
        "ran_at",
        "reported_by",
        "command",
        "checks",
        "preparation_sha256",
        "evidence_source",
        "receipt",
    }
    tool.require(
        isinstance(event, dict)
        and set(event) == fields
        and is_uuid(event["deployment_id"])
        and named(event["reported_by"])
        and event["command"] == upload_argv(release, state, stage)
        and event["preparation_sha256"] == state["preparation_sha256"]
        and event["evidence_source"] == PAGES_EVIDENCE,
        "The " + stage + " upload record changed",
    )
    receipt = checked_receipt(
        event["receipt"], release, state, stage, event["command"], event["ran_at"], not_before
    )
    tool.require(
        receipt["observed"].get("pages_deployment") == event["deployment_id"][:8],
        "The command's output names a different Pages deployment",
    )


def preview_record(release, state, value=None):
    value = tool.read(release / "preview-upload.json") if value is None else value
    tool.require(
        value["preparation_sha256"] == state["preparation_sha256"], "Preview binding changed"
    )
    tool.require(
        value["command"] == upload_argv(release, state, "preview"), "Preview command changed"
    )
    checked_checks(value["checks"], release, "preview")
    pages_upload(value, release, state, "preview")
    return value


def worker_version_record(release, state, value=None):
    """The recorded Worker version, checked again in full every time it is read."""
    preview = None if worker_only(state) else preview_record(release, state)
    value = tool.read(release / "worker-version.json") if value is None else value
    command_args = worker_argv(release, state, "worker-version")
    fields = {
        "ran_at",
        "reported_by",
        "preparation_sha256",
        "evidence_source",
        "version_id",
        "command",
        "checks",
        "receipt",
    }
    tool.require(
        isinstance(value, dict)
        and set(value) == fields
        and value["preparation_sha256"] == state["preparation_sha256"]
        and value["command"] == command_args
        and value["evidence_source"] == WORKER_EVIDENCE,
        "Worker version binding changed",
    )
    tool.require(
        is_uuid(value["version_id"])
        and value["version_id"] != state["spec"]["worker"]["base_version"],
        "Use the full UUID of the version this upload created",
    )
    tool.require(named(value["reported_by"]), "Name who ran the upload")
    stage_checks(value["checks"], release, state, "worker-version")
    if state["spec"].get("environment") == "staging-rehearsal":
        from scripts import staging_rehearsal

        staging_rehearsal.check_evidence(
            release, state, value["checks"], "worker-version", value["version_id"]
        )
    receipt = checked_receipt(
        value["receipt"],
        release,
        state,
        "worker-version",
        command_args,
        value["ran_at"],
        preview["ran_at"] if preview else None,
    )
    tool.require(
        receipt["observed"].get("worker_version") == value["version_id"],
        "The command's output does not name this version",
    )
    return value


def validate_approval(value, state, preview, worker_version=None):
    tool.require(
        value.get("approved_by") == "Adam"
        and value.get("approved") is True
        and isinstance(value.get("evidence"), str)
        and value["evidence"].strip(),
        "Record Adam's actual approval and its evidence",
    )
    tool.require(
        value.get("preparation_sha256") == state["preparation_sha256"]
        and value.get("preview_deployment") == preview["deployment_id"],
        "Approval must name this preparation and checked preview",
    )
    tool.require(
        value.get("worker_version") == (worker_version or {}).get("version_id"),
        "Approval must name the checked Worker version, and only when there is one",
    )
    timestamp(value["approved_at"])
    approved = datetime.fromisoformat(value["approved_at"].replace("Z", "+00:00"))
    for earlier in (preview, *([worker_version] if worker_version else [])):
        tool.require(
            approved >= datetime.fromisoformat(earlier["ran_at"].replace("Z", "+00:00")),
            "Approval predates a checked upload",
        )


def production_gate(release, state):
    if worker_only(state):
        from scripts import worker_release

        return worker_release.production_gate(sys.modules[__name__], release, state)
    preview = preview_record(release, state)
    version = worker_version_record(release, state) if "worker" in state["spec"] else None
    gate = tool.read(release / "production-gate.json")
    validate_approval(gate["approval"], state, preview, version)
    tool.require(
        gate["command"] == upload_argv(release, state, "production")
        and gate["preview_sha256"] == digest(release / "preview-upload.json")
        and gate.get("worker_version_sha256")
        == (digest(release / "worker-version.json") if version else None)
        and gate.get("driver_sha256") == (digest(release / "driver.json") if version else None),
        "Production gate changed",
    )
    return gate


def deployment_record(release, state, preview, gate, event):
    """The Pages production record: everything in it follows from the verified release, the
    records before it and the upload event."""
    spec = state["spec"]
    deployment_id = event["deployment_id"]
    value = {
        "schema": "maimai-release-deployment-1",
        "released_at": event["ran_at"],
        "released_by": event["reported_by"],
        "kind": spec["kind"] + " release",
        "source": {
            "repository": "arussin/maimai-chart-browser",
            "main_commit": spec["expected_commit"],
            "tested_commit": spec["expected_commit"],
        },
        "site": {
            "project": PROJECT,
            "production_deployment": deployment_id,
            "immutable_url": "https://" + deployment_id[:8] + ".maimai-party.pages.dev",
            "preview_deployment_url": "https://"
            + preview["deployment_id"][:8]
            + ".maimai-party.pages.dev",
            "rollback_deployment": spec["base_deployment"],
            "rollback_release": spec["base_release"],
            "files": state["verified"]["files"],
            "manifest_sha256": digest(release / "public/manifest.json"),
            "catalog_default": state["verified"]["catalog_default"],
            "uploader": powershell(event["command"]),
        },
        "changes": tool.read(release / "review-summary.json"),
        "checks_before_deployment": preview["checks"],
        "checks_after_deployment": event["checks"],
        "approval": gate["approval"],
        "upload": event,
        "preparation_sha256": state["preparation_sha256"],
        "workers": "Not managed by this driver",
        "next_release_base": str(release),
    }
    if "worker" in spec:
        value["workers"] = "Route Workers are not managed by this driver"
        value["site_worker"] = {
            "name": spec["worker"]["name"],
            "approved_version": gate["approval"]["worker_version"],
            "base_version": spec["worker"]["base_version"],
            "serves_production": spec["worker"]["serves_production"],
            "deploy": "recorded separately in worker-deployment.json, after this",
        }
    if spec["kind"] == "catalog":
        value["catalog"] = {
            "version": state["verified"]["catalog_default"],
            "update_run": spec["run"],
        }
    return value


def pages_deployment(release, state, value=None):
    """The recorded Pages production deployment, checked again every time it is read. For a
    release with a worker section the whole record is built again and compared, so nothing
    in it can change unnoticed before the Worker deploy binds it."""
    gate = production_gate(release, state)
    value = tool.read(release / "deployment.json") if value is None else value
    tool.require(
        value["preparation_sha256"] == state["preparation_sha256"], "Deployment binding changed"
    )
    stage_checks(value["checks_after_deployment"], release, state, "production")
    if "worker" in state["spec"]:
        preview = preview_record(release, state)
        upload = value.get("upload")
        tool.require(isinstance(upload, dict), "Deployment binding changed")
        pages_upload(upload, release, state, "production", gate["approval"]["approved_at"])
        tool.require(
            upload["deployment_id"]
            not in (preview["deployment_id"], state["spec"]["base_deployment"]),
            "Production must be a new deployment",
        )
        tool.require(
            value == deployment_record(release, state, preview, gate, upload),
            "Deployment binding changed",
        )
    return value


def replaced_version(worker, version_id, receipt, checks):
    """Which version a Worker deploy replaced, and how that is known. The deploy has already
    happened when this is read, so the record says what the output shows, and anything
    other than the expected version needs the operator's account of it in the checks."""
    replaced = receipt["observed"].get("replaced")
    one = replaced[0] if isinstance(replaced, list) and len(replaced) == 1 else None
    tool.require(
        isinstance(one, dict) and one.get("percent") == 100 and is_uuid(one.get("version")),
        "The deploy's output does not show one earlier version at 100%, so the rollback "
        "version is not known",
    )
    base = worker["base_version"]
    found, source = one["version"], "the deploy's output"
    if found == version_id:
        # A repeat: the version was already in place, so the output shows nothing earlier.
        found, source = (
            checks.get("first_attempt_replaced"),
            (
                "the operator's reading of the deployment history (checks.repeated_deploy), "
                "because this deploy found the version already in place"
            ),
        )
        tool.require(
            named(checks["checks"].get("repeated_deploy"))
            and is_uuid(found)
            and found != version_id,
            "This deploy found the version already in place, so its output does not show what "
            "the first attempt replaced. Give that version as first_attempt_replaced in the "
            "checks, and say under checks.repeated_deploy how the deployment history shows it",
        )
    if found == base:
        return base, source + ": it replaced the specification's base_version"
    tool.require(
        named(checks["checks"].get("unexpected_base")),
        "The deploy replaced "
        + found
        + ", not the specification's base_version. Do not repeat the deploy: a repeat would "
        "hide this. Record why the Worker was at that version, and Adam's decision, under "
        "checks.unexpected_base",
    )
    return found, (
        source + ": it replaced a version other than the specification's base_version "
        "(checks.unexpected_base)"
    )


def worker_deploy_facts(release, state, pages, version, value):
    """A Worker deploy's checks and receipt, validated: its command and what it replaced."""
    worker = state["spec"]["worker"]
    command_args = worker_argv(release, state, "worker-deploy", version["version_id"])
    checks = stage_checks(value.get("checks"), release, state, "worker-deploy")
    # Pages is published and recorded first, so the fallback is never behind the Worker.
    receipt = checked_receipt(
        value.get("receipt"),
        release,
        state,
        "worker-deploy",
        command_args,
        value.get("released_at"),
        pages["released_at"],
    )
    tool.require(
        receipt["observed"].get("deployed")
        == {"worker": worker["name"], "version": version["version_id"]},
        "The command's output does not report this version deployed",
    )
    rollback, evidence = replaced_version(worker, version["version_id"], receipt, checks)
    return command_args, rollback, evidence


def worker_deployment_record(release, state, value=None):
    """The recorded Worker deploy, built again and compared every time it is read."""
    if worker_only(state):
        from scripts import worker_release

        return worker_release.deployment(sys.modules[__name__], release, state, value)
    worker = state["spec"]["worker"]
    pages = pages_deployment(release, state)
    version = worker_version_record(release, state)
    value = tool.read(release / "worker-deployment.json") if value is None else value
    tool.require(isinstance(value, dict), "Worker deployment binding changed")
    command_args, rollback, evidence = worker_deploy_facts(release, state, pages, version, value)
    expected = {
        "schema": "maimai-worker-deployment-1",
        "worker": worker["name"],
        "version_id": version["version_id"],
        "rollback_version": rollback,
        "rollback_evidence": evidence,
        "serves_production": worker["serves_production"],
        "released_at": value["released_at"],
        "released_by": value.get("released_by"),
        "command": command_args,
        "checks": value["checks"],
        "receipt": value["receipt"],
        "approval": pages["approval"],
        "worker_version_sha256": digest(release / "worker-version.json"),
        "pages_deployment_sha256": digest(release / "deployment.json"),
        "preparation_sha256": state["preparation_sha256"],
        "evidence_source": WORKER_EVIDENCE,
    }
    tool.require(value == expected, "Worker deployment binding changed")
    tool.require(named(value["released_by"]), "Name who ran the deploy")
    return value


def stage_argv(release, state, stage):
    """The stage's command, once the gates before it hold. Approval is checked separately."""
    require_stage(state, stage)
    if worker_only(state):
        from scripts import worker_release

        return worker_release.stage_argv(sys.modules[__name__], release, state, stage)
    worker = "worker" in state["spec"]
    tool.require(stage in PAGES_STAGES or worker, "This release has no Worker section")
    if stage == "worker-deploy":
        # Pages is published and checked first, so the fallback is never behind the Worker.
        tool.require((release / "deployment.json").exists(), "Publish and record Pages first")
        tool.require(
            not (release / "worker-deployment.json").exists(), "Worker deploy already recorded"
        )
        pages_deployment(release, state)
        version = worker_version_record(release, state)["version_id"]
        return worker_argv(release, state, stage, version)
    tool.require(not (release / "deployment.json").exists(), "Production already recorded")
    if stage == "preview":
        return upload_argv(release, state, stage)
    preview_record(release, state)
    if stage == "worker-version":
        tool.require(
            not (release / "production-gate.json").exists(), "Production gate already exists"
        )
        return worker_argv(release, state, stage)
    return upload_argv(release, state, stage)


def not_ahead(value, what):
    """A time recorded for a release with a worker section is not in the future: the stage
    after it may only run later than it, and a recorded time cannot be corrected."""
    tool.require(
        moment(value) <= clock() + CLOCK_ALLOWANCE,
        what + " is later than now; check it and the clock",
    )


def command(release, stage, approval=None, hosting=None):
    release, state, _, _ = load(release)
    uploader(state)
    require_stage(state, stage)
    if worker_only(state):
        from scripts import worker_release

        return worker_release.command(
            sys.modules[__name__], release, state, stage, approval, hosting
        )
    tool.require(hosting is None, "Only Worker-only recovery command generation takes --hosting")
    tool.require(
        approval is None or stage != "worker-deploy",
        "worker-deploy does not take --approval in both-hosts",
    )
    worker = "worker" in state["spec"]
    argv = stage_argv(release, state, stage)
    if stage == "production":
        preview = preview_record(release, state)
        tool.require(
            not worker or (release / "worker-version.json").exists(),
            "Upload and check the Worker version before asking for approval",
        )
        version = worker_version_record(release, state) if worker else None
        tool.require(approval is not None, "Production requires Adam's approval input")
        value = tool.read(approval)
        validate_approval(value, state, preview, version)
        gate = {
            "approval": value,
            "command": argv,
            "preview_sha256": digest(release / "preview-upload.json"),
        }
        if version:
            gate["worker_version_sha256"] = digest(release / "worker-version.json")
            gate["driver_sha256"] = digest(release / "driver.json")
        path = release / "production-gate.json"
        if path.exists():
            tool.require(
                tool.read(path) == gate, "Production gate already records different inputs"
            )
        else:
            if worker:
                not_ahead(value["approved_at"], "The approval time")
            tool.save(path, gate)
    print(powershell(argv))
    if worker:
        print(
            "Run it with: python -B -m scripts.run_release_command --release "
            + str(release)
            + " --stage "
            + stage
            + " --receipt NEW_FILE_OUTSIDE_THE_RELEASE.json"
            # Before a stage that changes what is published, the account is read again.
            + (" --hosting HOSTING_CHECK_READ_JUST_NOW.json" if stage in PRODUCTION_STAGES else "")
        )


def runnable(release, stage, hosting=None, at=None):
    """For run_release_command, at the moment it is about to run a stage: the command, what
    its receipt is bound to, the account and the time of the gate the command must follow,
    after every gate has been checked again. Before a stage that changes what is published
    the account must have been read again: the Worker may have moved, or the route may have
    been added, since the release was prepared."""
    release, state, _, _ = load(release)
    uploader(state)
    require_stage(state, stage)
    if worker_only(state):
        from scripts import worker_release

        return worker_release.runnable(
            sys.modules[__name__], release, state, stage, hosting, at or clock()
        )
    tool.require(
        "worker" in state["spec"],
        "Only a release with a worker section runs its commands through the recorder",
    )
    tool.require(stage in RECORDS, "Unknown stage")
    tool.require(not (release / RECORDS[stage]).exists(), "This stage is already recorded")
    argv = stage_argv(release, state, stage)
    not_before = None
    if stage == "worker-version":
        not_before = preview_record(release, state)["ran_at"]
    elif stage == "production":
        tool.require(
            (release / "production-gate.json").exists(),
            "Record Adam's approval with upload-command --stage production first",
        )
        gate = production_gate(release, state)
        tool.require(gate["command"] == argv, "Production gate changed")
        not_before = gate["approval"]["approved_at"]
    elif stage == "worker-deploy":
        not_before = pages_deployment(release, state)["released_at"]
    observed = None
    if stage in PRODUCTION_STAGES:
        tool.require(
            hosting is not None,
            "Before a production stage the account is read again: give a fresh hosting check",
        )
        observed = site_worker.checked_hosting(
            tool.checked(hosting),
            state["spec"]["worker"],
            target_host(state),
            at or clock(),
            expected_versions(release, state, stage),
            site_worker.MAX_ACTION_AGE,
        )
    else:
        tool.require(hosting is None, "Only the production stages take a hosting check")
    return {
        "release": str(release),
        "stage": stage,
        "argv": argv,
        "bound": receipt_binding(release, state, stage),
        "account_id": state["spec"]["worker"]["account_id"],
        "worker_observed": observed,
        "not_before": not_before,
        # Until when that reading may be acted on. The recorder checks it again at launch.
        "read_by": None
        if observed is None
        else site_worker.stamp(moment(observed["observed_at"]) + site_worker.MAX_ACTION_AGE),
    }


def record_worker(release, state, stage, version_id, checks, event, proof):
    worker = state["spec"]["worker"]
    if stage == "worker-version":
        tool.require(
            not (release / "production-gate.json").exists(), "Production gate already exists"
        )
        value = {
            **event,
            "version_id": version_id,
            "command": worker_argv(release, state, stage),
            "checks": checks,
            **proof,
        }
        worker_version_record(release, state, value)
        tool.save(release / "worker-version.json", value)
        return
    tool.require((release / "deployment.json").exists(), "Publish and record Pages first")
    pages = pages_deployment(release, state)
    version = worker_version_record(release, state)
    tool.require(version_id == version["version_id"], "Deploy the version that was approved")
    draft = {"released_at": event["ran_at"], "checks": checks, **proof}
    command_args, rollback, evidence = worker_deploy_facts(release, state, pages, version, draft)
    value = {
        "schema": "maimai-worker-deployment-1",
        "worker": worker["name"],
        "version_id": version_id,
        "rollback_version": rollback,
        "rollback_evidence": evidence,
        "serves_production": worker["serves_production"],
        "released_at": event["ran_at"],
        "released_by": event["reported_by"],
        "command": command_args,
        "checks": checks,
        **proof,
        "approval": pages["approval"],
        "worker_version_sha256": digest(release / "worker-version.json"),
        "pages_deployment_sha256": digest(release / "deployment.json"),
        "preparation_sha256": state["preparation_sha256"],
        "evidence_source": event["evidence_source"],
    }
    worker_deployment_record(release, state, value)
    tool.save(release / "worker-deployment.json", value)


def record(
    release,
    stage,
    deployment_id,
    checks_path,
    ran_at,
    released_by,
    version_id=None,
    receipt=None,
):
    release, state, _, _ = load(release)
    uploader(state)
    timestamp(ran_at)
    tool.require(bool(released_by.strip()), "Name who ran the upload")
    spec = state["spec"]
    require_stage(state, stage)
    if worker_only(state):
        from scripts import worker_release

        return worker_release.record(
            sys.modules[__name__],
            release,
            state,
            stage,
            deployment_id,
            checks_path,
            ran_at,
            released_by,
            version_id,
            receipt,
        )
    tool.require(stage in PAGES_STAGES or "worker" in spec, "This release has no Worker section")
    tool.require(
        (receipt is not None) == ("worker" in spec),
        "A release with a worker section records every command with its receipt; other "
        "releases have none",
    )
    proof = {}
    if receipt is not None:
        not_ahead(ran_at, "The time given for this stage")
        proof = {"receipt": tool.read(receipt)}
    if stage in WORKER_STAGES:
        tool.require(
            deployment_id is None and version_id is not None,
            "A Worker stage is recorded by its version, not a Pages deployment",
        )
        tool.require(is_uuid(version_id), "Use the full Worker version UUID")
        event = {
            "ran_at": ran_at,
            "reported_by": released_by,
            "preparation_sha256": state["preparation_sha256"],
            "evidence_source": WORKER_EVIDENCE,
        }
        checks = stage_checks(tool.read(checks_path), release, state, stage)
        record_worker(release, state, stage, version_id, checks, event, proof)
        return
    tool.require(
        deployment_id is not None and version_id is None,
        "A Pages stage is recorded by its deployment",
    )
    tool.require(str(UUID(deployment_id)) == deployment_id, "Use the full deployment UUID")
    checks = stage_checks(tool.read(checks_path), release, state, stage)
    event = {
        "deployment_id": deployment_id,
        "ran_at": ran_at,
        "reported_by": released_by,
        "command": upload_argv(release, state, stage),
        "checks": checks,
        "preparation_sha256": state["preparation_sha256"],
        "evidence_source": PAGES_EVIDENCE,
        **proof,
    }
    if stage == "preview":
        tool.require(
            not (release / "production-gate.json").exists(), "Production gate already exists"
        )
        preview_record(release, state, event)
        tool.save(release / "preview-upload.json", event)
        return
    preview = preview_record(release, state)
    gate = production_gate(release, state)
    tool.require(
        deployment_id not in (preview["deployment_id"], spec["base_deployment"]),
        "Production must be a new deployment",
    )
    tool.require(
        datetime.fromisoformat(ran_at.replace("Z", "+00:00"))
        >= datetime.fromisoformat(gate["approval"]["approved_at"].replace("Z", "+00:00")),
        "Production upload predates approval",
    )
    deployment = deployment_record(release, state, preview, gate, event)
    pages_deployment(release, state, deployment)
    tool.save(release / "deployment.json", deployment)


def retention_extras(state):
    if state["spec"]["kind"] != "catalog":
        return []
    run = tool.checked(state["spec"]["run"])
    tool.require(run.is_dir(), "Expected an artifact directory: " + str(run))
    # retain() rejects redirected paths in each input below before the archiver walks it. What
    # the archiver leaves out (the run's public copy and uploader caches) is not walked.
    for name in ("browser", "package", "registry", "ready.json", "state.json", "attempt.json"):
        tool.require((run / name).exists(), "Missing catalog retention input: " + name)
    return [
        str(path) for path in sorted(run.iterdir()) if path.name not in {"public", *ARCHIVE_SKIPS}
    ]


def archived(root):
    """Reject redirected or oddly named paths in what the archiver will walk. It leaves out
    uploader caches (Wrangler writes one where it runs), so they are left out here too."""
    root = tool.checked(root)
    for folder, directories, names in os.walk(root, followlinks=False):
        directories[:] = [name for name in directories if name not in ARCHIVE_SKIPS]
        for name in directories:
            tool.checked(Path(folder) / name)
        for name in names:
            path = tool.checked(Path(folder) / name)
            tool.require(path.is_relative_to(root), "Artifact path escaped its root")
            tool.relative(path.relative_to(root).as_posix())


def retain(release, target, root):
    release, state, _, _ = load(release)
    if not worker_only(state):
        pages_deployment(release, state)
    else:
        from scripts import worker_release

        worker_release.retained_chain(sys.modules[__name__], release, state)
    worker_sha = worker_deployment(release, state)
    target, root = tool.checked(target), tool.checked(root)
    tool.require(
        not target.exists() and not Path(str(target) + ".partial").exists(),
        "Archive destination or partial already exists",
    )
    retention_path = release / "retention.json"
    previous_retention = {}
    if worker_only(state):
        retained = worker_release.retentions(sys.modules[__name__], release, state)
        if retained is not None:
            tool.require(
                worker_release.latest_action_sha(sys.modules[__name__], release, state)
                != retained["latest_action_sha256"],
                "Retention requires a new recorded recovery action",
            )
            previous_retention["previous_retention_sha256"] = digest(
                worker_release.retention_path(release)
            )
        retention_path = worker_release.retention_path(release, new=True)
    else:
        tool.require(not retention_path.exists(), "Retention already recorded")
    extras = retention_extras(state)
    for path in [release, *map(Path, extras)]:
        tool.require(path.is_relative_to(root) and path != root, "Retention input outside root")
        tool.require(not target.is_relative_to(path), "Archive must be outside retained inputs")
        if path.is_dir():
            archived(path)
        else:
            tool.relative(tool.checked(path).name)
    script = Path(__file__).with_name("retain_release_state.py")
    result = subprocess.run(  # noqa: S603 -- fixed local Python script; never uploader
        [
            sys.executable,
            "-B",
            str(script),
            str(release),
            str(target),
            *extras,
            "--root",
            str(root),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    receipt = json.loads(result.stdout)
    tool.require(receipt["archive_sha256"] == file_digest(target), "Archive digest mismatch")
    tool.save(
        retention_path,
        {
            **receipt,
            **previous_retention,
            "extras": extras,
            **(
                {"deployment_sha256": digest(release / "deployment.json")}
                if not worker_only(state)
                else {}
            ),
            **({"worker_deployment_sha256": worker_sha} if worker_sha else {}),
        },
    )
    print(json.dumps(receipt, indent=2))


def worker_deployment(release, state):
    """The recorded Worker deploy's digest, or None for a release with no Worker section."""
    if "worker" not in state["spec"]:
        return None
    tool.require(
        (release / "worker-deployment.json").exists(), "Record the Worker deploy before retaining"
    )
    worker_deployment_record(release, state)
    return digest(release / "worker-deployment.json")


def file_digest(path):
    value = hashlib.sha256()
    with tool.checked(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            value.update(block)
    return value.hexdigest()


def status(release):
    release = tool.checked(release)
    if not (release / "driver.json").exists():
        return {"next_gate": "prepare in a fresh folder", "complete": []}
    release, state, _, _ = load(release)
    if worker_only(state):
        from scripts import worker_release

        return worker_release.status(sys.modules[__name__], release, state)
    done = ["prepare"]
    labels = {
        "preview": ("preview upload and checks", "preview upload and checks", preview_record),
        "worker-version": (
            "Worker version upload and checks",
            "Worker version upload and checks",
            worker_version_record,
        ),
        "production": ("production upload and checks", "production recorded", pages_deployment),
        "worker-deploy": (
            "Worker deploy and checks",
            "Worker deploy recorded",
            worker_deployment_record,
        ),
    }
    for stage in stages(state):
        if stage == "production":
            if not (release / "production-gate.json").exists():
                return {"complete": done, "next_gate": "Adam's production approval"}
            production_gate(release, state)
            done.append("production approval recorded")
        waiting, completed, validator = labels[stage]
        if not (release / RECORDS[stage]).exists():
            return {"complete": done, "next_gate": waiting}
        validator(release, state)
        done.append(completed)
    if not (release / "retention.json").exists():
        return {"complete": done, "next_gate": "retain"}
    retained = tool.read(release / "retention.json")
    tool.require(
        retained["deployment_sha256"] == digest(release / "deployment.json")
        and retained.get("worker_deployment_sha256") == worker_deployment(release, state),
        "Retained deployment receipt changed",
    )
    tool.require(
        file_digest(retained["archive"]) == retained["archive_sha256"], "Retained archive changed"
    )
    done.append("retained archive verified")
    return {
        "complete": done,
        "next_gate": "update production record and WORKSPACE-RETENTION.md",
        "records": [
            "docs/OWNER_PUBLICATION.md (current production link)",
            r"C:\Dev\maimai\WORKSPACE-RETENTION.md",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("prepare").add_argument("--spec", type=Path, required=True)
    for name in ("upload-command", "record", "retain", "status"):
        item = sub.add_parser(name)
        item.add_argument("--release", type=Path, required=True)
        if name in ("upload-command", "record"):
            item.add_argument("--stage", choices=ALL_STAGES, required=True)
        if name == "upload-command":
            item.add_argument("--approval", type=Path)
            item.add_argument("--hosting", type=Path)
        if name == "record":
            for flag in ("checks", "ran-at", "released-by"):
                item.add_argument("--" + flag, required=True)
            item.add_argument("--deployment-id", help="Pages stages: the deployment UUID")
            item.add_argument("--version-id", help="Worker stages: the Worker version UUID")
            item.add_argument(
                "--receipt",
                type=Path,
                help="A release with a worker section: the receipt run_release_command wrote",
            )
        if name == "retain":
            item.add_argument("--target", type=Path, required=True)
            item.add_argument("--root", type=Path, required=True)
    args = vars(parser.parse_args())
    action = args.pop("action")
    if action == "prepare":
        prepare(args["spec"])
    elif action == "upload-command":
        command(**args)
    elif action == "record":
        args["checks_path"] = args.pop("checks")
        record(**args)
    elif action == "retain":
        retain(**args)
    else:
        print(json.dumps(status(**args), indent=2))


if __name__ == "__main__":
    main()
