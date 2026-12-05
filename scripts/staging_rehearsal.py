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
    "production-capacity-review": (
        "No staging result establishes production capacity or billing; "
        "the interface base need not exceed 20,000 files."
    ),
    "zone-plan-selection": "The fixed staging target permits observed Pro or Free.",
}
BASELINE_WAIVER = {
    "manual-baseline-lineage": (
        "The first standalone baseline has owner checks instead of driver lineage."
    )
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
    build = json.loads(browser)
    from maimai_intelligence.browser_bundle import read_browser_assets

    graph, assets = read_browser_assets(
        lambda name, limit: tool.raw_file(base / "public" / name, limit)
    )
    graph_raw = assets["browser-assets.json"]
    tool.require(
        receipt.get("staging_browser", {}).get("receipt_sha256") == tool.sha(browser)
        and build.get("usage_origin") == staging.STAGING_ORIGIN
        and build.get("staging_manifest_sha256") == tool.sha(graph_raw)
        and receipt["staging_browser"].get("manifest_sha256") == tool.sha(graph_raw)
        and receipt["staging_browser"].get("entry") == graph["entries"]["hosted"],
        "Staging browser receipt differs",
    )
    tool.require(
        receipt.get("pages", {}).get("of_those_starting_the_base_browser") == 0,
        "Baseline has pages starting the base browser",
    )
    for name in rows:
        if name.endswith(".html"):
            body = tool.raw_file(base / "public" / name)
            tool.require(
                not staging.starts_the_app(body) or graph["entries"]["hosted"].encode() in body,
                "Baseline page starts another browser: " + name,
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


def validate_base(spec, *, captured=None):
    worker = spec["worker"]
    tool.require(worker.get("name") == staging.STAGING_WORKER, "Staging Worker name required")
    base = Path(spec["base_release"])
    receipt, rows, _ = checked_site(base)
    if receipt.get("schema") == SCHEMA:
        tool.require(
            "staging_baseline_checks" not in spec,
            "An ordinary rehearsal base cannot use the manual baseline waiver",
        )
        site.worker_base(base, worker, environment="staging-rehearsal")
        binding(base, receipt)
        state = tool.read(base / "driver.json")
        version = tool.read(base / "worker-version.json")
        deployment = tool.read(base / "worker-deployment.json")
        tool.require(isinstance(version, dict), "Worker version record must be an object")
        # worker_base already checks that the deployment record is an object.
        tool.require(
            site.sha256(base / "worker-version.json") == deployment.get("worker_version_sha256"),
            "Worker version record digest differs from deployment",
        )
        for record, stage in (
            (version, "worker-version"),
            (deployment, "worker-deploy"),
        ):
            check_evidence(base, state, record["checks"], stage, record["version_id"])
    else:
        tool.require(
            receipt.get("schema") == tool.STAGING_SITE_SCHEMA, "Unknown manual staging baseline"
        )
        tool.require(
            {path.name for path in base.iterdir()}
            <= {
                "public",
                "planner-input",
                "inventory.json.gz",
                "preparation.json",
                "worker.jsonc",
                ".wrangler",
            },
            "Manual baseline cannot replace partial driver records",
        )
        tool.require(receipt.get("worker") == staging.STAGING_WORKER, "Baseline Worker differs")
        tool.require(
            "staging_baseline_checks" in spec, "First rehearsal requires staging_baseline_checks"
        )
        config = site.configuration(worker["name"], worker["compatibility_date"], base / "public")
        tool.require(
            tool.raw_file(base / "worker.jsonc").decode() == config
            and receipt.get("worker_configuration_sha256") == tool.sha(config.encode()),
            "Manual baseline Worker configuration differs",
        )
        evidence_path = tool.checked(spec["staging_baseline_checks"])
        evidence_raw = tool.raw_file(evidence_path)
        evidence = json.loads(evidence_raw)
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
            isinstance(evidence, dict)
            and set(evidence) == set(expected) | {"passed", "observed_at", "comparison", "browser"}
            and all(evidence.get(key) == value for key, value in expected.items())
            and evidence.get("passed") is True,
            "Manual baseline checks differ from the retained staging site",
        )
        tool.require(
            site.moment(evidence["observed_at"]) <= tool.now(), "Baseline checks are in the future"
        )
        hosting = tool.read(spec["hosting_check"])
        tool.require(isinstance(hosting, dict), "Baseline hosting file must be an object")
        worker_hosting = hosting.get("worker", {})
        tool.require(isinstance(worker_hosting, dict), "Baseline hosting worker must be an object")
        deployed_at = worker_hosting.get("deployed_at")
        tool.require(
            deployed_at is None or site.moment(evidence["observed_at"]) >= site.moment(deployed_at),
            "Baseline checks predate the deployed version",
        )
        snapshot = {"staging-baseline-checks.json": evidence_raw}
        for name in ("comparison", "browser"):
            reference = evidence.get(name)
            tool.require(
                isinstance(reference, dict) and set(reference) == {"path", "sha256"},
                "Baseline needs comparison and browser evidence files",
            )
            relative = tool.relative(reference["path"])
            path = tool.checked(evidence_path.parent / relative)
            tool.require(path.is_relative_to(evidence_path.parent), "Baseline evidence escaped")
            raw = tool.raw_file(path)
            tool.require(tool.sha(raw) == reference["sha256"], "Baseline evidence changed")
            snapshot["staging-baseline-" + name] = raw
            if name == "comparison":
                baseline_comparison(json.loads(raw), base, rows, receipt["inventory_sha256"])
        if captured is not None:
            captured.update(snapshot)
    return rows


def baseline_comparison(report, base, rows, inventory_sha):
    """Validate the summary actually emitted by compare_hosting check, not pair."""
    tool.require(isinstance(report, dict), "Baseline comparison must be a check report")
    coverage = report.get("coverage")
    tool.require(isinstance(coverage, dict), "Baseline comparison lacks coverage")
    release = coverage.get("release", {})
    hosts = coverage.get("hosts", {})
    tool.require(
        report.get("passed") is True
        and type(report.get("unexplained")) is int
        and report["unexplained"] == 0
        and isinstance(report.get("differences"), list)
        and all(
            isinstance(row, dict) and row.get("unexplained") == 0 for row in report["differences"]
        )
        and isinstance(release, dict)
        and release.get("sha256") == inventory_sha
        and release.get("files") == len(rows)
        and isinstance(hosts, dict)
        and set(hosts) == {"host"},
        "Baseline comparison did not pass for this inventory",
    )
    host = hosts["host"]
    cases = coverage.get("cases")
    groups = coverage.get("cases_by_group", {})
    from scripts.compare_hosting import ROUTE_MODEL, build_cases

    expected = build_cases(
        rows,
        redirects_text=tool.raw_file(base / "public/_redirects").decode("utf-8"),
        headers_text=tool.raw_file(base / "public/_headers").decode("utf-8"),
        routes=ROUTE_MODEL,
        seed=inventory_sha[:16],
    )["counts"]["sweep"]
    tool.require(
        isinstance(host, dict)
        and host.get("base") == staging.STAGING_ORIGIN
        and host.get("set") == "sweep"
        and host.get("errors") == 0
        and type(cases) is int
        and cases == sum(expected.values())
        and host.get("rows") == cases
        and groups == expected,
        "Baseline comparison requires the full-inventory sweep at the staging origin",
    )


def prepare(args):
    spec = vars(args)
    tool.require(selected(spec), "Staging adapter requires staging-rehearsal")
    captured = {}
    validate_base(spec, captured=captured)
    worker = {key: spec["worker"][key] for key in ("name", "account_id", "zone_id", "base_version")}
    hosting = site.worker_only_hosting(
        tool.checked(args.hosting_check), worker, tool.now(), environment="staging-rehearsal"
    )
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
    tool.save(
        release / "staging-waivers.json", {**WAIVERS, **(BASELINE_WAIVER if captured else {})}
    )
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
        for name, raw in captured.items():
            (release / name).write_bytes(raw)
        receipt["staging_baseline_checks_sha256"] = site.sha256(
            release / "staging-baseline-checks.json"
        )
    tool.save(release / "preparation.json", receipt)


def binding(release, prepared):
    tool.require(
        tool.read(release / "staging-waivers.json")
        == {**WAIVERS, **(BASELINE_WAIVER if "staging_baseline_checks_sha256" in prepared else {})}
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
    tool.require(isinstance(checks, dict), "Staging checks must be an object")
    evidence = checks.get("staging_evidence", {})
    tool.require(isinstance(evidence, dict), "Staging evidence must be an object")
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
    tool.require(
        set(evidence) == {"environment", "host", "version_id", "inventory_sha256", *required},
        "Unexpected staging evidence fields",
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
