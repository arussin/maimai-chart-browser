"""Fixed, offline staging preparation adapter for the ordinary Worker release driver.

Owner observations are files. This module never acquires an authenticated observation.
"""

import json
from pathlib import Path

from scripts import prepare_interface_release as tool
from scripts import prepare_staging_site as staging
from scripts import site_worker as site

SCHEMA = "maimai-staging-rehearsal-1"
WAIVERS = {
    "environment": "staging-rehearsal",
    "transition-acceptance": "No production hosting transition occurs in staging.",
    "production-capacity-review": "No staging result establishes production capacity or billing.",
    "zone-plan-selection": "The fixed staging target permits observed Pro or Free.",
}


def selected(spec):
    return site.release_context(spec)[1] == "staging-rehearsal"


def checked_site(base):
    rows, inventory_sha, manifest, analytics = tool.baseline(base, staging=True)
    receipt = tool.read(base / "preparation.json")
    tool.require(tool.is_staging_site(base), "Rehearsal base must be a staging site")
    tool.require(
        receipt.get("inventory_sha256") == inventory_sha and receipt.get("files") == len(rows),
        "Staging inventory binding differs",
    )
    browser = tool.raw_file(base / "planner-input/staging-build.json")
    tool.require(
        receipt.get("staging_browser", {}).get("receipt_sha256") == tool.sha(browser)
        and json.loads(browser).get("usage_origin") == staging.STAGING_ORIGIN,
        "Staging browser receipt differs",
    )
    headers = tool.raw_file(base / "public/_headers")
    unmarked = headers.replace(b"/*\n" + (staging.NOINDEX + "\n").encode(), b"/*\n", 1)
    tool.require(
        staging.noindex_everywhere(unmarked) == headers, "Staging requires noindex on every path"
    )
    tool.require(
        not analytics["enabled"] and not analytics["kept_approved_pages"],
        "Rehearsal does not permit production analytics or kept app pages",
    )
    return receipt, rows, manifest


def validate_base(spec):
    base = Path(spec["base_release"])
    receipt, rows, _ = checked_site(base)
    worker = spec["worker"]
    if receipt.get("schema") == SCHEMA:
        tool.require(
            "staging_baseline_checks" not in spec,
            "An ordinary rehearsal base cannot use the manual baseline waiver",
        )
        site.worker_base(base, worker, environment="staging-rehearsal")
    else:
        tool.require(
            receipt.get("schema") == tool.STAGING_SITE_SCHEMA, "Unknown manual staging baseline"
        )
        tool.require(
            not (base / "driver.json").exists() and not (base / "worker-deployment.json").exists(),
            "Manual baseline cannot replace partial driver records",
        )
        tool.require(
            "staging_baseline_checks" in spec, "First rehearsal requires staging_baseline_checks"
        )
        config = site.configuration(worker["name"], worker["compatibility_date"], base / "public")
        tool.require(
            tool.raw_file(base / "worker.jsonc").decode() == config
            and receipt.get("worker_configuration_sha256") == tool.sha(config.encode()),
            "Manual baseline Worker configuration differs",
        )
        evidence = tool.read(spec["staging_baseline_checks"])
        expected = {
            "environment": "staging-rehearsal",
            "host": staging.STAGING_ORIGIN,
            "worker": worker["name"],
            "version_id": worker["base_version"],
            "inventory_sha256": receipt["inventory_sha256"],
            "preparation_sha256": site.sha256(base / "preparation.json"),
            "manifest_sha256": site.sha256(base / "public/manifest.json"),
        }
        tool.require(
            all(evidence.get(key) == value for key, value in expected.items())
            and evidence.get("passed") is True,
            "Manual baseline checks differ from the retained staging site",
        )
        tool.require(
            site.moment(evidence["observed_at"]) <= tool.now(), "Baseline checks are in the future"
        )
        for name in ("comparison", "browser"):
            reference = evidence.get(name)
            tool.require(
                isinstance(reference, dict) and set(reference) == {"path", "sha256"},
                "Baseline needs comparison and browser evidence files",
            )
            path = tool.checked(Path(spec["staging_baseline_checks"]).parent / reference["path"])
            tool.require(site.sha256(path) == reference["sha256"], "Baseline evidence changed")
    return rows


def prepare(args):
    spec = vars(args)
    tool.require(selected(spec), "Staging adapter requires staging-rehearsal")
    validate_base(spec)
    worker = {key: spec["worker"][key] for key in ("name", "account_id", "zone_id", "base_version")}
    hosting = site.worker_only_hosting(tool.checked(args.hosting_check), worker, tool.now())
    tool.require(hosting["environment"] == "staging-rehearsal", "Staging hosting required")
    live = tool.observed_manifest(args, hosting)
    base, release = Path(args.base_release), Path(args.release)
    tool.require(
        live == tool.raw_file(base / "public/manifest.json"),
        "Saved staging manifest differs from the base",
    )
    args.compatibility_date = spec["worker"]["compatibility_date"]
    args.allow_base_app_pages = False
    staging.prepare(args, rehearsal=True)
    receipt = tool.read(release / "preparation.json")
    # Keep the staging assembler's own receipt as well as the driver-facing contract.
    (release / "preparation.json").rename(release / "staging-preparation.json")
    tool.save(release / "staging-waivers.json", WAIVERS)
    receipt.update(
        schema=SCHEMA,
        release_mode="worker-only",
        environment="staging-rehearsal",
        worker=worker,
        base_version=worker["base_version"],
        hosting_check=hosting,
        base_manifest_sha256=tool.sha(live),
        saved_manifest_matched_base=True,
        staging_waivers_sha256=site.sha256(release / "staging-waivers.json"),
        staging_preparation_sha256=site.sha256(release / "staging-preparation.json"),
    )
    if "staging_baseline_checks" in spec:
        evidence_path = Path(spec["staging_baseline_checks"])
        evidence = tool.read(evidence_path)
        (release / "staging-baseline-checks.json").write_bytes(tool.raw_file(evidence_path))
        for name in ("comparison", "browser"):
            reference = evidence[name]
            (release / ("staging-baseline-" + name)).write_bytes(
                tool.raw_file(evidence_path.parent / reference["path"])
            )
        receipt["staging_baseline_checks_sha256"] = site.sha256(
            release / "staging-baseline-checks.json"
        )
    tool.save(release / "preparation.json", receipt)


def binding(release, prepared):
    tool.require(
        tool.read(release / "staging-waivers.json") == WAIVERS
        and site.sha256(release / "staging-waivers.json") == prepared.get("staging_waivers_sha256"),
        "Staging waivers changed",
    )
    tool.require(
        site.sha256(release / "staging-preparation.json")
        == prepared.get("staging_preparation_sha256"),
        "Staging assembly receipt changed",
    )
    if "staging_baseline_checks_sha256" in prepared:
        path = release / "staging-baseline-checks.json"
        tool.require(
            site.sha256(path) == prepared["staging_baseline_checks_sha256"],
            "Staging baseline checks changed",
        )
        evidence = tool.read(path)
        for name in ("comparison", "browser"):
            tool.require(
                site.sha256(release / ("staging-baseline-" + name)) == evidence[name]["sha256"],
                "Retained baseline evidence changed",
            )
    return {"staging_waivers_sha256": prepared["staging_waivers_sha256"]}


def check_evidence(release, state, checks, stage, version):
    """Access captures stay local and survive retention with their consuming record."""
    evidence = checks.get("staging_evidence", {})
    tool.require(
        evidence.get("environment") == "staging-rehearsal"
        and evidence.get("host") == staging.STAGING_ORIGIN
        and evidence.get("version_id") == version
        and evidence.get("inventory_sha256") == state["inventory_sha256"],
        "Staging acceptance target or inventory differs",
    )
    required = (
        ("comparison", "browser")
        if stage == "worker-version"
        else ("comparison", "deployment_status", "convergence")
    )
    for name in required:
        reference = evidence.get(name)
        tool.require(
            isinstance(reference, dict) and set(reference) == {"path", "sha256"},
            "Staging acceptance requires retained evidence files",
        )
        relative = tool.relative(reference["path"])
        tool.require(relative.startswith("owner-evidence/"), "Keep evidence in owner-evidence")
        path = tool.checked(release / relative)
        tool.require(
            path.is_relative_to(release) and site.sha256(path) == reference["sha256"],
            "Staging acceptance evidence changed",
        )
