# ruff: noqa: E501 -- Long lines retain readable review statements.
"""Write a capacity review folder from automated checks.

    python -B write_capacity_review.py HOSTING_CHECK.json LIVE_RELEASE_FOLDER OUTPUT_FOLDER
    python -B write_capacity_review.py HOSTING_CHECK.json LIVE_RELEASE_FOLDER OUTPUT_FOLDER --worker

Adam decided on November 22, 2026 to replace the hand-gathered capacity paperwork
with checks that can be run: the Cloudflare API confirms the plan and the Pages
upload setting, and the release that is live today already holds more than
20,000 files. The library still requires a review with three evidence files and
a price, so this writes them from those checks and says plainly what each one
is. The monthly price is not readable through the API; it is carried from the
last owner-reviewed evidence and labelled as such. A release uploads files and
changes no plan.

The first form writes a pages-capacity-review-1, which rests on the zone's plan.
With ``--worker`` it writes a workers-capacity-review-1 for the site Worker
instead, which rests on Workers Paid and is the one that still holds once the
zone has no paid plan. That form needs the hosting check that reads the Worker
(maimai-hosting-check-2 or production maimai-hosting-check-3) and a live release folder whose Worker deploy is the
version the check shows in place, recorded as completed on that account and
bound to the folder's preparation and driver records as they are now. The Workers plan is not readable through the
API with the access these tools have, so its name and price are carried from the
owner's records and labelled as such; what is read today is that the account's
Worker holds a version with more files than Workers Free allows.
"""

import hashlib
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_FILES = 20_000
# Wrangler reads _headers and _redirects from the folder as configuration; they are not
# among the files of a Worker version, so a version holds at least this many fewer.
WORKER_CONFIGURATION_FILES = 2

arguments = [argument for argument in sys.argv[1:] if argument != "--worker"]
for_worker = "--worker" in sys.argv[1:]
if len(arguments) != 3 or sys.argv[1:].count("--worker") > 1:
    raise SystemExit(
        "Usage: write_capacity_review.py HOSTING_CHECK.json LIVE_RELEASE_FOLDER OUTPUT_FOLDER [--worker]"
    )
hosting_path, live_release, output = arguments
if os.path.exists(output):
    raise SystemExit("Refusing to overwrite " + output)


def instant(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def aware(value):
    """A time with an explicit timezone, or None."""
    try:
        parsed = instant(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return parsed if parsed is not None and parsed.tzinfo is not None else None


def record(name):
    path = os.path.join(live_release, name)
    if not os.path.isfile(path):
        raise SystemExit("The live release folder has no " + name)
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def file_sha256(name):
    value = hashlib.sha256()
    with open(os.path.join(live_release, name), "rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            value.update(block)
    return value.hexdigest()


if for_worker:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts import site_worker

    try:
        hosting, hosting_digest = site_worker.read_once(Path(hosting_path), closed=True)
        site_worker.require(isinstance(hosting, dict), "Hosting check must be an object")
    except ValueError as error:
        raise SystemExit(str(error)) from None
else:
    with open(hosting_path, encoding="utf-8") as stream:
        hosting = json.load(stream)
observed = aware(hosting.get("observed_at"))
now = datetime.now(UTC)
if observed is None or not 0 <= (now - observed).total_seconds() <= 3600:
    raise SystemExit("Refresh the hosting check; maximum age is one hour")


def write(name, value):
    raw = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    with open(os.path.join(output, name), "xb") as stream:
        stream.write(raw)
    return {"path": name, "sha256": hashlib.sha256(raw).hexdigest()}


def pages_review():
    """The Pages project's review: the zone's plan and upload setting as the API gives
    them, and the production deployment as the live release folder records it."""
    if (
        hosting.get("schema") not in ("maimai-hosting-check-1", "maimai-hosting-check-2")
        or hosting.get("project") != "maimai-party"
    ):
        raise SystemExit("Unexpected hosting check")
    if (
        hosting.get("zone_plan") != "Pro Website"
        or hosting.get("pages_wrangler_major_version") != "4"
    ):
        raise SystemExit("The plan or the Pages upload setting no longer permits a large release")
    with open(os.path.join(live_release, "deployment.json"), encoding="utf-8") as stream:
        deployment = json.load(stream)
    if deployment["site"]["production_deployment"] != hosting["production_deployment"]:
        raise SystemExit("Production is not the release recorded in the live release folder")
    files = deployment["site"]["files"]
    if files <= DEFAULT_FILES:
        raise SystemExit("The live release does not demonstrate capacity above the default")

    os.makedirs(output)
    entitlement = write(
        "entitlement.json",
        {
            "schema": "maimai-capacity-entitlement-automated-1",
            "basis": "Read from the Cloudflare API, plus the release that is in production now.",
            "hosting_check": hosting,
            "demonstrated": {
                "production_deployment": hosting["production_deployment"],
                "files_in_production": files,
                "meaning": "Cloudflare accepted and serves this deployment, so the account's limit is above 20,000 files.",
            },
            "requested_profile": "pages-paid-100000",
        },
    )
    cost = write(
        "cost.json",
        {
            "schema": "maimai-capacity-cost-automated-1",
            "plan_confirmed_by_api": hosting["zone_plan"],
            "price": {"amount": 25, "currency": "USD", "interval": "month"},
            "price_basis": "Not readable through the API with the available access. Carried from the owner-reviewed "
            "evidence of October 20, 2026 (invoice-backed, Cloudflare Pro Plan for maimai.party). "
            "Not re-read today.",
            "effect_of_this_release_on_cost": "None. A release uploads files to an existing Pages project; it does not "
            "change the plan, add a product or exceed a metered allowance.",
        },
    )
    upload = write(
        "upload.json",
        {
            "schema": "maimai-capacity-upload-automated-1",
            "method": "wrangler-direct-upload-v4",
            "uploader": deployment["site"]["uploader"],
            "last_production_upload": {
                "deployment": deployment["site"]["production_deployment"],
                "released_at": deployment["released_at"],
                "files": files,
            },
        },
    )
    return {
        "schema_version": "pages-capacity-review-1",
        "profile": "pages-paid-100000",
        "account_id": hosting["account_id"],
        "project": hosting["project"],
        "plan": "pro",
        "verified_at": hosting["observed_at"].replace("Z", "+00:00"),
        "billing": {"amount": 25, "currency": "USD", "interval": "month"},
        "upload_method": "wrangler-direct-upload-v4",
        "evidence": {"entitlement": entitlement, "cost": cost, "upload_method": upload},
    }


def worker_review():
    """The site Worker's review: the account shows one version of the Worker in place, and
    the live release folder records that version as the deploy of a release with more
    files than the default allows. Schema 2 remains independent of the zone plan;
    schema 3 must satisfy its production Free-zone contract. Neither reads Pages."""
    if hosting.get("environment", "production") == "staging-rehearsal":
        raise SystemExit("Only production can supply capacity evidence; staging is refused")
    if hosting.get("schema") not in ("maimai-hosting-check-2", "maimai-hosting-check-3"):
        raise SystemExit(
            "The Worker's review needs maimai-hosting-check-2 or maimai-hosting-check-3"
        )
    account, seen = hosting.get("account_id"), hosting.get("worker")
    if (
        not isinstance(account, str)
        or re.fullmatch(r"[0-9a-f]{32}", account) is None
        or not isinstance(seen, dict)
        or set(seen) != {"name", "deployed", "deployed_at", "routes"}
        or not isinstance(seen["name"], str)
        or re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", seen["name"]) is None
        or not isinstance(seen["routes"], list)
    ):
        raise SystemExit("Unexpected hosting check")
    deployed = seen["deployed"]
    if (
        not isinstance(deployed, list)
        or len(deployed) != 1
        or not isinstance(deployed[0], dict)
        or set(deployed[0]) != {"version_id", "percentage"}
        or deployed[0]["percentage"] != 100
        or not isinstance(deployed[0]["version_id"], str)
        or re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", deployed[0]["version_id"])
        is None
    ):
        raise SystemExit("The Worker does not have one version alone at 100%")
    version = deployed[0]["version_id"]
    try:
        mode, _ = site_worker.release_context(hosting)
        if hosting["schema"] == "maimai-hosting-check-2":
            site_worker.require(mode == "both-hosts", "Schema-2 hosting requires both-hosts mode")
        if hosting["schema"] == "maimai-hosting-check-3":
            site_worker.validate_worker_only_hosting(
                hosting,
                hosting_digest,
                {
                    "name": seen["name"],
                    "account_id": account,
                    "zone_id": hosting.get("zone_id"),
                    "base_version": version,
                },
                now,
            )
    except ValueError as error:
        raise SystemExit(str(error)) from None
    deployed_at = aware(seen["deployed_at"])
    if deployed_at is None or deployed_at > observed:
        raise SystemExit(
            "The hosting check does not say the Worker was deployed before it was read"
        )

    deployment, state, uploaded, preparation = (
        record("worker-deployment.json"),
        record("driver.json"),
        record("worker-version.json"),
        record("preparation.json"),
    )
    driver_sha256, preparation_sha256 = file_sha256("driver.json"), file_sha256("preparation.json")

    def completed(receipt, stage):
        """The recorder's receipt for this stage: run to the end and to success on this
        account, and bound to the folder's driver.json and preparation.json as they are."""
        bound = receipt.get("bound") if isinstance(receipt, dict) else None
        return (
            isinstance(bound, dict)
            and receipt.get("schema")
            == (
                "maimai-release-command-receipt-3"
                if state.get("schema") == "maimai-release-driver-2"
                else "maimai-release-command-receipt-2"
            )
            and receipt.get("stage") == stage
            and receipt.get("outcome") == "completed"
            and type(receipt.get("exit_code")) is int
            and receipt["exit_code"] == 0
            and receipt.get("account_id") == account
            and bound.get("driver.json") == driver_sha256
            and bound.get("preparation_sha256") == preparation_sha256
        )

    if (
        not isinstance(deployment, dict)
        or deployment.get("schema")
        != (
            "maimai-worker-deployment-2"
            if state.get("schema") == "maimai-release-driver-2"
            else "maimai-worker-deployment-1"
        )
        or deployment.get("worker") != seen["name"]
        or deployment.get("version_id") != version
    ):
        raise SystemExit(
            "The Worker is not at the version the live release folder records as deployed"
        )
    spec = state.get("spec") if isinstance(state, dict) else None
    section = spec.get("worker") if isinstance(spec, dict) else None
    if (
        not isinstance(section, dict)
        or section.get("name") != seen["name"]
        or section.get("account_id") != account
    ):
        raise SystemExit("The live release was made for another Worker or another account")
    if (
        state.get("schema") not in ("maimai-release-driver-1", "maimai-release-driver-2")
        or not isinstance(preparation, dict)
        or preparation.get("schema")
        not in (
            "maimai-interface-release-1",
            "maimai-data-release-1",
            "maimai-interface-release-2",
            "maimai-data-release-2",
        )
        or state.get("preparation_sha256") != preparation_sha256
        or deployment.get("preparation_sha256") != preparation_sha256
        or deployment.get("worker_version_sha256") != file_sha256("worker-version.json")
        or not isinstance(uploaded, dict)
        or uploaded.get("version_id") != version
        or uploaded.get("preparation_sha256") != preparation_sha256
    ):
        raise SystemExit("The live release folder's records do not agree with one another")
    if not completed(uploaded.get("receipt"), "worker-version") or not completed(
        deployment.get("receipt"), "worker-deploy"
    ):
        raise SystemExit(
            "The live release folder does not record the Worker's upload and deploy as completed "
            "on this account for the release as it is now"
        )
    # The receipts are the commands' own: the upload's reports this version, under the
    # command the upload record gives, and the deploy's reports it deployed and is bound to
    # that upload record. The version cannot be changed in the records around them.
    upload_receipt, deploy_receipt = uploaded["receipt"], deployment["receipt"]
    if (
        not isinstance(upload_receipt.get("observed"), dict)
        or upload_receipt["observed"].get("worker_version") != version
        or upload_receipt.get("argv") != uploaded.get("command")
        or not isinstance(deploy_receipt.get("observed"), dict)
        or deploy_receipt["observed"].get("deployed")
        != {"worker": seen["name"], "version": version}
        or deploy_receipt["bound"].get("worker-version.json") != file_sha256("worker-version.json")
    ):
        raise SystemExit(
            "The command receipts in the live release folder do not show this version uploaded "
            "and deployed"
        )
    command, released = uploaded.get("command"), aware(deployment.get("released_at"))
    if (
        not isinstance(command, list)
        or not all(isinstance(part, str) for part in command)
        or "versions" not in command
        or "upload" not in command
        or released is None
        or released > observed
    ):
        raise SystemExit(
            "The live release folder does not say with what command the version was uploaded, "
            "or when it was deployed"
        )
    files = preparation.get("files")
    if type(files) is not int or files - WORKER_CONFIGURATION_FILES <= DEFAULT_FILES:
        raise SystemExit("The live release does not demonstrate capacity above the default")

    try:
        site_worker.production_deployment(deployment)
        mode = site_worker.production_base(Path(live_release), preparation, state)
        site_worker.worker_identity(
            preparation,
            {"name": seen["name"], "account_id": account, "zone_id": hosting.get("zone_id")},
        )
        site_worker.require(
            state["schema"] == "maimai-release-driver-" + ("2" if mode == "worker-only" else "1"),
            "The live release mode and driver schema disagree",
        )
        site_worker.require(
            seen["name"] == "maimai-party-site",
            "A staging or other Worker cannot supply production capacity evidence",
        )
        site_worker.bound_inventory(Path(live_release), preparation, state, deployment)
    except (ValueError, OSError, EOFError) as error:
        raise SystemExit(str(error)) from None

    os.makedirs(output)
    entitlement = write(
        "entitlement.json",
        {
            "schema": "maimai-worker-capacity-entitlement-1",
            "basis": "Read from the Cloudflare API, plus the Worker deploy recorded in the live release folder.",
            "hosting_check": hosting,
            "demonstrated": {
                "worker": seen["name"],
                "version_id": version,
                "files_in_release": files,
                "files_in_version_at_least": files - WORKER_CONFIGURATION_FILES,
                "meaning": "Cloudflare accepted this version and has it in place, so the account's limit for one "
                "Worker version is above 20,000 files, which is the limit on Workers Free.",
            },
            "plan": {
                "name": "workers-paid",
                "basis": "Not readable through the API with the available access. Cloudflare documents 20,000 files "
                "for one Worker version on Workers Free and 100,000 on Workers Paid; the version above shows "
                "the account is past the first. The plan's name is carried from the owner's records and was "
                "not re-read today.",
            },
            "requested_profile": "workers-paid-100000",
        },
    )
    cost = write(
        "cost.json",
        {
            "schema": "maimai-worker-capacity-cost-1",
            "plan_read_from_api": False,
            "price": {"amount": 5, "currency": "USD", "interval": "month"},
            "price_basis": "Not readable through the API with the available access. Carried from the owner's account "
            "records as written down on November 27, 2026 (Workers Paid). Not re-read today.",
            "effect_of_this_release_on_cost": "None. A release uploads static files as a new version of an existing "
            "Worker; it does not change the plan or add a product, and requests answered "
            "from static files are not billed.",
        },
    )
    upload = write(
        "upload.json",
        {
            "schema": "maimai-worker-capacity-upload-1",
            "method": "wrangler-versions-upload-v4",
            "uploader": command,
            "last_deploy": {
                "worker": seen["name"],
                "version_id": version,
                "released_at": deployment["released_at"],
                "files_in_release": files,
            },
        },
    )
    return {
        "schema_version": "workers-capacity-review-1",
        "profile": "workers-paid-100000",
        "account_id": account,
        "worker": seen["name"],
        "plan": "workers-paid",
        "verified_at": hosting["observed_at"].replace("Z", "+00:00"),
        "billing": {"amount": 5, "currency": "USD", "interval": "month"},
        "upload_method": "wrangler-versions-upload-v4",
        "evidence": {"entitlement": entitlement, "cost": cost, "upload_method": upload},
    }


review_raw = (
    json.dumps(worker_review() if for_worker else pages_review(), indent=2) + "\n"
).encode("utf-8")
with open(os.path.join(output, "review.json"), "xb") as stream:
    stream.write(review_raw)
print(
    json.dumps(
        {
            "review": os.path.join(output, "review.json"),
            "sha256": hashlib.sha256(review_raw).hexdigest(),
        }
    )
)
