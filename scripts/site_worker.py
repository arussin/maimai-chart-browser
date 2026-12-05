"""The site Worker: its configuration, its one-time creation, and what the account must show
about it before a release is prepared or published.

  python -B -m scripts.site_worker bootstrap --name NAME --compatibility-date DATE \\
      --account-id ACCOUNT --absence ABSENCE.json --node NODE --wrangler WRANGLER_ENTRY \\
      --wrangler-sha256 REVIEWED_SHA256 --output NEW_FOLDER

Owner tool. ``bootstrap`` writes a placeholder page, a configuration and a record into a new
folder and prints the one command that creates the Worker. It contacts nothing and runs
nothing: creating a Worker is a change to the account, made separately on Adam's word.

A Worker has to exist before a release can upload a version of it, and only ``wrangler
deploy`` can create one. That command is run once, for the placeholder, with no route, and
only where the account has just been seen to have no Worker of that name: run against a
Worker that exists, it puts the placeholder in place of what is deployed and resets the
Worker's routes to what its file says, which is none. Releases use ``versions upload`` and
``versions deploy``, which leave routes alone.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
import zlib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

HOSTING_SCHEMA = "maimai-hosting-check-2"
WORKER_ONLY_SCHEMA = "maimai-hosting-check-3"
TRANSITION_SCHEMA = "maimai-worker-only-transition-1"
PRODUCTION_MODES = (
    ("production", "maimai.party", "maimai-party-site", "Pro Website", "both-hosts"),
    ("production", "maimai.party", "maimai-party-site", "Free Website", "worker-only"),
    *(
        (
            "staging-rehearsal",
            "staging.maimai.party",
            "maimai-party-site-staging",
            plan,
            "worker-only",
        )
        for plan in ("Pro Website", "Free Website")
    ),
)
WORKER_ONLY_FIELDS = {
    "schema",
    "observed_at",
    "environment",
    "release_mode",
    "account_id",
    "zone_id",
    "zone_name",
    "zone_plan",
    "host",
    "capacity_profile",
    "worker",
    "live_manifest_sha256",
}
TRANSITION_FIELDS = {
    "schema",
    "environment",
    "account_id",
    "worker",
    "approved_by",
    "approved_at",
    "approval_source",
    "final_both_hosts_driver_sha256",
    "final_both_hosts_inventory_sha256",
    "final_both_hosts_worker_version",
    "rollback_uses_worker_versions",
    "effective_zone_plan",
}
ABSENCE_SCHEMA = "maimai-worker-absence-1"
BOOTSTRAP_SCHEMA = "maimai-site-worker-bootstrap-1"
WORKER_FIELDS = ("name", "deployed", "deployed_at", "routes")
OBSERVATION_FIELDS = ("sha256", "observed_at", "account_id", "worker")
CONTEXT_FIELDS = (
    "schema",
    "environment",
    "release_mode",
    "zone_plan",
    "host",
    "zone_id",
    "zone_name",
    "capacity_profile",
    "live_manifest_sha256",
)


def observation(check: dict[str, Any], digest: str) -> dict[str, Any]:
    fields = OBSERVATION_FIELDS[1:]
    if check.get("schema") == WORKER_ONLY_SCHEMA:
        fields += CONTEXT_FIELDS
    return {"sha256": digest, **{key: check.get(key) for key in fields}}


# The same limit as for the Pages part of a hosting check.
MAX_CHECK_AGE = timedelta(hours=1)
# Before something is created or published, the account is read again, just before.
MAX_ACTION_AGE = timedelta(minutes=15)
PLACEHOLDER = (
    "<!doctype html>\n"
    '<meta charset="utf-8">\n'
    "<title>Placeholder</title>\n"
    "<p>Nothing is published here yet.</p>\n"
)


def now() -> datetime:
    return datetime.now(UTC)


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def release_context(value: dict[str, Any]) -> tuple[str, str]:
    """Omitted fields mean historical production/both-hosts, never Worker-only."""
    require(isinstance(value, dict), "Release context must be an object")
    mode = value.get("release_mode", "both-hosts")
    environment = value.get("environment", "production")
    require(
        (environment, mode) in tuple((row[0], row[4]) for row in PRODUCTION_MODES),
        "Only production both-hosts/worker-only or fixed staging worker-only is supported",
    )
    return mode, environment


def release_host(value: dict[str, Any]) -> str:
    _, environment = release_context(value)
    return "staging.maimai.party" if environment == "staging-rehearsal" else "maimai.party"


def zone_name(environment: str, host: str) -> str:
    return "maimai.party" if environment == "staging-rehearsal" else host


def valid_digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def valid_version(value: object) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value) is not None
    )


def worker_only_hosting(
    path: Path, worker: dict[str, Any], at: datetime, *, environment: str = "production"
) -> dict[str, Any]:
    """Validate a supplied production observation, without acquiring account evidence."""
    check, digest = read_once(path, closed=True)
    return validate_worker_only_hosting(check, digest, worker, at, environment=environment)


def validate_worker_only_hosting(
    check: dict[str, Any],
    digest: str,
    worker: dict[str, Any],
    at: datetime,
    *,
    environment: str = "production",
) -> dict[str, Any]:
    """Validate the already closed-parsed observation that the caller will retain."""
    require(
        isinstance(worker, dict)
        and set(worker) == {"name", "account_id", "zone_id", "base_version"}
        and valid_account(worker["account_id"])
        and valid_account(worker["zone_id"])
        and valid_version(worker["base_version"]),
        "Worker-only input takes name, account_id, zone_id and base_version",
    )
    require(
        isinstance(check, dict)
        and set(check) == WORKER_ONLY_FIELDS
        and check["schema"] == WORKER_ONLY_SCHEMA,
        "Unexpected Worker-only hosting check fields or schema",
    )
    mode, observed_environment = release_context(check)
    require(observed_environment == environment, "Hosting environment differs from the caller")
    require(
        mode == "worker-only"
        and (environment, check["host"], worker["name"], check["zone_plan"], mode)
        in PRODUCTION_MODES
        and check["zone_name"] == zone_name(environment, check["host"])
        and check["zone_id"] == worker["zone_id"]
        and check["capacity_profile"] == "workers-paid-100000"
        and valid_digest(check["live_manifest_sha256"]),
        "Worker-only hosting mode, plan, zone, target or manifest binding differs",
    )
    checked_observation(
        observation(check, digest),
        {**worker, "serves_production": True},
        check["host"],
        at,
        (worker["base_version"],),
        MAX_CHECK_AGE,
    )
    return check


def bound_inventory(base: Path, preparation: dict, state: dict, deployment: dict) -> dict:
    """Trust the recorded inventory, bound by all three records; do not rehash public/."""
    from maimai_intelligence.release_composition import inventory_from_records
    from scripts.release_files import checked

    path = checked(base / "inventory.json.gz")
    require(path.is_file(), "The live release folder has no inventory.json.gz")
    try:
        with gzip.open(path, "rb") as stream:
            raw = stream.read(16 * 1024**2 + 1)
    except (OSError, EOFError, zlib.error) as error:
        raise ValueError("Invalid compressed release inventory") from error
    require(len(raw) <= 16 * 1024**2, "Recorded inventory is too large")
    rows = json.loads(raw)
    require(isinstance(rows, dict), "Recorded inventory must be an object")
    inventory_from_records(rows)
    digest = hashlib.sha256(raw).hexdigest()
    receipt = deployment.get("receipt", {})
    bound = receipt.get("bound", {}) if isinstance(receipt, dict) else {}
    require(
        isinstance(bound, dict)
        and preparation.get("inventory_sha256")
        == state.get("inventory_sha256")
        == bound.get("inventory_sha256")
        == digest
        and type(preparation.get("files")) is int
        and preparation["files"] == len(rows),
        "The live release inventory hash and count do not agree with its records",
    )
    return rows


def production_base(base: Path, preparation: dict, state: dict) -> str:
    from scripts.release_files import is_staging_site

    require(
        isinstance(preparation, dict) and isinstance(state, dict), "Base records must be objects"
    )
    mode, _ = release_context(preparation)
    require(
        mode == "both-hosts" or preparation.get("environment") == "production",
        "A Worker-only base must explicitly record its production environment",
    )
    require(
        not is_staging_site(base) and release_context(state.get("spec", {}))[1] == "production",
        "A staging site cannot supply production Worker evidence",
    )
    schemas = (
        ("maimai-interface-release-1", "maimai-data-release-1")
        if mode == "both-hosts"
        else ("maimai-interface-release-2", "maimai-data-release-2")
    )
    require(preparation.get("schema") in schemas, "Base preparation schema and mode disagree")
    require(
        release_context(state.get("spec", {}))[0] == mode,
        "Base driver and preparation modes disagree",
    )
    return mode


def worker_base(
    base: Path,
    worker: dict[str, Any],
    *,
    environment: str = "production",
    kind: str | None = None,
) -> tuple[dict, dict]:
    """The existing deployment schema binds the inventory through its command receipt."""
    from scripts.release_files import raw_file

    def record(name: str) -> tuple[dict, str]:
        # Release receipts can exceed the small account observation's 1 MiB bound.
        raw = raw_file(base / name)
        return json.loads(raw), hashlib.sha256(raw).hexdigest()

    preparation, prepared_sha = record("preparation.json")
    state, state_sha = record("driver.json")
    deployment, _ = record("worker-deployment.json")
    require(isinstance(deployment, dict), "Base deployment must be an object")
    if environment == "staging-rehearsal":
        require(
            preparation.get("schema") == "maimai-staging-rehearsal-1"
            and release_context(preparation) == ("worker-only", environment)
            and release_context(state.get("spec", {})) == ("worker-only", environment)
            and deployment.get("environment") == environment,
            "Staging base records disagree with the rehearsal environment",
        )
        mode = "worker-only"
    else:
        require(environment == "production", "Unknown base environment")
        require(worker.get("name") == "maimai-party-site", "Production Worker name required")
        mode = production_base(base, preparation, state)
        production_deployment(deployment)
    worker_identity(preparation, worker)
    section = state.get("spec", {}).get("worker", {})
    receipt = deployment.get("receipt", {})
    require(
        isinstance(section, dict) and isinstance(receipt, dict), "Invalid base Worker or receipt"
    )
    bound = receipt.get("bound", {})
    require(
        isinstance(bound, dict)
        and state.get("schema")
        == "maimai-release-driver-" + ("2" if mode == "worker-only" else "1")
        and deployment.get("schema")
        == "maimai-worker-deployment-" + ("2" if mode == "worker-only" else "1")
        and deployment.get("worker") == section.get("name") == worker["name"]
        and deployment.get("version_id") == worker["base_version"]
        and section.get("account_id") == receipt.get("account_id") == worker["account_id"]
        and receipt.get("schema")
        == "maimai-release-command-receipt-" + ("3" if mode == "worker-only" else "2")
        and receipt.get("stage") == "worker-deploy"
        and receipt.get("outcome") == "completed"
        and type(receipt.get("exit_code")) is int
        and receipt["exit_code"] == 0
        and isinstance(receipt.get("observed"), dict)
        and receipt["observed"].get("deployed")
        == {"worker": worker["name"], "version": worker["base_version"]}
        and bound.get("driver.json") == state_sha
        and state.get("preparation_sha256")
        == deployment.get("preparation_sha256")
        == bound.get("preparation_sha256")
        == prepared_sha,
        "The base Worker deployment, account, version or preparation bindings disagree",
    )
    require(
        environment != "production" or kind in ("interface", "catalog"),
        "Production Worker base requires kind interface or catalog",
    )
    require(
        environment != "production" or mode != "both-hosts" or kind == "interface",
        "The first production Worker-only release must be an interface release; "
        "prepare and deploy an interface transition before a catalog release",
    )
    rows = bound_inventory(base, preparation, state, deployment)
    return preparation, rows


def production_deployment(deployment: dict) -> None:
    """Schema-2 retained records must explicitly bind production observations."""
    if deployment.get("schema") != "maimai-worker-deployment-2":
        return
    receipt = deployment.get("receipt", {})
    require(
        deployment.get("environment") == "production"
        and isinstance(receipt, dict)
        and all(
            isinstance(receipt.get(key), dict) and receipt[key].get("environment") == "production"
            for key in ("preparation_observed", "worker_observed")
        ),
        "Production deployment and receipt observations require production environment",
    )


def worker_identity(preparation: dict, worker: dict) -> None:
    if release_context(preparation)[0] == "worker-only":
        recorded = preparation.get("worker")
        require(
            isinstance(recorded, dict)
            and valid_account(worker.get("zone_id"))
            and all(
                recorded.get(key) == worker.get(key) for key in ("name", "account_id", "zone_id")
            ),
            "The Worker-only base records another Worker, account or zone",
        )


def transition_acceptance(
    path: Path, base: Path, worker: dict[str, Any], preparation: dict, at: datetime
) -> str:
    from scripts.release_files import checked, is_staging_site

    require(
        worker.get("name") == "maimai-party-site"
        and preparation.get("environment", "production") == "production"
        and not is_staging_site(base),
        "Staging cannot supply production transition evidence",
    )

    value, digest = read_once(path, closed=True)
    require(
        isinstance(value, dict)
        and set(value) == TRANSITION_FIELDS
        and value["schema"] == TRANSITION_SCHEMA
        and value["environment"] == "production"
        and value["account_id"] == worker["account_id"]
        and value["worker"] == worker["name"]
        and value["approved_by"] == "Adam"
        and isinstance(value["approval_source"], str)
        and bool(value["approval_source"].strip())
        and value["rollback_uses_worker_versions"] is True
        and value["effective_zone_plan"] == "Free Website"
        and valid_digest(value["final_both_hosts_driver_sha256"])
        and valid_digest(value["final_both_hosts_inventory_sha256"])
        and valid_version(value["final_both_hosts_worker_version"]),
        "Invalid Worker-only transition acceptance",
    )
    require(moment(value["approved_at"]) <= at, "Transition approval is in the future")
    mode, _ = release_context(preparation)
    if mode == "both-hosts":
        require(
            value["final_both_hosts_driver_sha256"] == sha256(checked(base / "driver.json"))
            and value["final_both_hosts_inventory_sha256"] == preparation["inventory_sha256"]
            and value["final_both_hosts_worker_version"] == worker["base_version"],
            "Transition acceptance does not name the final both-hosts base",
        )
    else:
        require(
            preparation.get("transition_acceptance_sha256") == digest,
            "The Worker-only base carries another transition acceptance",
        )
    return digest


def moment(value: object) -> datetime:
    require(isinstance(value, str), "A time is text with an explicit timezone")
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("A time is text with an explicit timezone") from None
    require(parsed.utcoffset() is not None, "A time is text with an explicit timezone")
    return parsed


def stamp(instant: datetime) -> str:
    return instant.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def valid_name(name: object) -> bool:
    return (
        isinstance(name, str)
        and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", name) is not None
    )


def valid_account(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def valid_compatibility_date(value: object) -> bool:
    if not isinstance(value, str) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def configuration(name: str, compatibility_date: str, directory: Path) -> str:
    """Wrangler's configuration for the site Worker: static files only, no code. The
    placeholder and every release use this one function, so they cannot differ in anything
    but the folder. It names no route: the production route has one owner elsewhere."""
    value = {
        "name": name,
        "compatibility_date": compatibility_date,
        "assets": {
            "directory": Path(directory).as_posix(),
            "html_handling": "auto-trailing-slash",
            "not_found_handling": "404-page",
        },
        "workers_dev": False,
        "preview_urls": True,
        "observability": {"enabled": False},
    }
    return json.dumps(value, indent=2) + "\n"


def sha256(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            value.update(block)
    return value.hexdigest()


def read_once(path: Path, *, closed: bool = False) -> tuple[Any, str]:
    """A small JSON file and its SHA-256, from one reading of its bytes, so the hash is of
    exactly what was judged."""
    path = Path(path)
    require(path.is_file(), "Expected a regular file: " + str(path))
    with path.open("rb") as stream:
        raw = stream.read(1024**2 + 1)
    require(len(raw) <= 1024**2, "The file is too large to be a reading of the account")

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            require(key not in value, "Duplicate contract key: " + key)
            value[key] = item
        return value

    return (
        json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique if closed else None),
        hashlib.sha256(raw).hexdigest(),
    )


def route_parts(pattern: str) -> tuple[str | None, str, str, str]:
    """A route pattern as (scheme, hostname, slash, path). Whatever stands before ``://`` is
    a scheme, wildcards included, and hostnames match without regard to case."""
    scheme = re.match(r"[^/]*://", pattern)
    name, slash, path = (pattern[scheme.end() :] if scheme else pattern).partition("/")
    return (scheme.group(0) if scheme else None), name.lower(), slash, path


def route_reaches(pattern: str, host: str) -> bool:
    """Whether a route pattern's hostname can match this hostname, with ``*`` standing for
    any run of characters."""
    name = route_parts(pattern)[1]
    return re.fullmatch(".*".join(map(re.escape, name.split("*"))), host.lower()) is not None


def serves(routes: list[Any], host: str) -> bool:
    """Whether the Worker's routes send it the whole production hostname. A route to it that
    can match that hostname in any other way (a scheme, another case, a wildcard, part of
    the site) is refused: the release tools could not say which host answers what."""
    whole = host + "/*"
    for pattern in routes:
        require(
            isinstance(pattern, str)
            and pattern != ""
            and not any(character.isspace() for character in pattern),
            "A route in the hosting check is not a pattern as the zone gives it",
        )
        require(
            pattern == whole or not route_reaches(pattern, host),
            "A route to the Worker can match the production hostname but is not exactly "
            + whole
            + ": "
            + pattern,
        )
    return whole in routes


def checked_observation(
    observed: Any,
    worker: dict[str, Any],
    host: str,
    at: datetime,
    versions: tuple[str, ...],
    max_age: timedelta,
) -> dict[str, Any]:
    """What the account showed of the Worker, held against a release's ``worker`` section:
    read on its account no longer than ``max_age`` before ``at``, this Worker, one of the
    expected versions alone at 100%, and routed to the production hostname exactly when the
    section says it serves production."""
    fields = OBSERVATION_FIELDS
    if "zone_id" in worker:
        require(
            isinstance(observed, dict) and observed.get("schema") == WORKER_ONLY_SCHEMA,
            "Worker-only requires the complete schema-3 observation",
        )
    if isinstance(observed, dict) and observed.get("schema") == WORKER_ONLY_SCHEMA:
        fields += CONTEXT_FIELDS
        require(
            (
                observed.get("environment"),
                observed.get("host"),
                worker["name"],
                observed.get("zone_plan"),
                observed.get("release_mode"),
            )
            in PRODUCTION_MODES
            and observed.get("release_mode") == "worker-only"
            and observed.get("host") == host
            and observed.get("zone_name") == zone_name(observed.get("environment"), host)
            and observed.get("zone_id") == worker.get("zone_id")
            and valid_account(observed.get("zone_id"))
            and observed.get("capacity_profile") == "workers-paid-100000"
            and valid_digest(observed.get("live_manifest_sha256")),
            "Worker-only observation mode, plan, host or zone differs",
        )
    require(
        isinstance(observed, dict)
        and set(observed) == set(fields)
        and isinstance(observed["sha256"], str)
        and re.fullmatch(r"[0-9a-f]{64}", observed["sha256"]) is not None,
        "The reading of the Worker takes exactly: " + ", ".join(OBSERVATION_FIELDS),
    )
    require(
        isinstance(at, datetime) and at.utcoffset() is not None,
        "The moment a reading is judged at has an explicit timezone",
    )
    when = moment(observed["observed_at"])
    require(
        timedelta(0) <= at - when <= max_age,
        "Refresh the hosting check; maximum age is "
        + ("one hour" if max_age == MAX_CHECK_AGE else "15 minutes"),
    )
    require(
        observed["account_id"] == worker["account_id"],
        "The hosting check was read on another account than the worker section names",
    )
    seen = observed["worker"]
    require(
        isinstance(seen, dict)
        and set(seen) == set(WORKER_FIELDS)
        and isinstance(seen["deployed"], list)
        and isinstance(seen["routes"], list),
        "The hosting check's worker part takes exactly: " + ", ".join(WORKER_FIELDS),
    )
    require(seen["name"] == worker["name"], "The hosting check read another Worker")
    require(
        moment(seen["deployed_at"]) <= when,
        "The hosting check says the Worker was deployed after it was read",
    )
    require(
        seen["deployed"] in [[{"version_id": version, "percentage": 100}] for version in versions],
        "The Worker is not at the version this release names as base_version, alone at 100%"
        if len(versions) == 1
        else "The Worker is at neither base_version nor the approved version, alone at 100%",
    )
    routed = serves(seen["routes"], host)
    if observed.get("environment") == "staging-rehearsal":
        require(
            not any(route_reaches(pattern, "maimai.party") for pattern in seen["routes"]),
            "Staging Worker has a route that reaches production",
        )
    require(
        routed == worker["serves_production"],
        "The worker section says the Worker "
        + ("serves" if worker["serves_production"] else "does not serve")
        + " production, but the zone "
        + ("has" if routed else "has no")
        + " route "
        + host
        + "/* to it",
    )
    return observed


def checked_hosting(
    path: Path,
    worker: dict[str, Any],
    host: str,
    at: datetime,
    versions: tuple[str, ...] | None = None,
    max_age: timedelta = MAX_CHECK_AGE,
) -> dict[str, Any]:
    """A hosting check file's reading of the Worker, checked; returned with the file's hash
    so that whatever is done on its strength can name it."""
    check, digest = read_once(path, closed="zone_id" in worker)
    if "zone_id" in worker:
        require(
            isinstance(check, dict)
            and set(check) == WORKER_ONLY_FIELDS
            and check.get("schema") == WORKER_ONLY_SCHEMA,
            "Worker-only requires the complete schema-3 hosting check",
        )
        return checked_observation(
            observation(check, digest),
            worker,
            host,
            at,
            versions or (worker["base_version"],),
            max_age,
        )
    require(
        isinstance(check, dict) and check.get("schema") == HOSTING_SCHEMA,
        "A release with a worker section needs a hosting check that reads the Worker: "
        + HOSTING_SCHEMA,
    )
    observed = {
        "sha256": digest,
        "observed_at": check.get("observed_at"),
        "account_id": check.get("account_id"),
        "worker": check.get("worker"),
    }
    return checked_observation(
        observed, worker, host, at, versions or (worker["base_version"],), max_age
    )


def checked_absence(path: Path, name: str, account_id: str, at: datetime) -> str:
    """A reading, just taken, that the account has no Worker of this name. Returns its hash."""
    require(
        isinstance(at, datetime) and at.utcoffset() is not None,
        "The moment a reading is judged at has an explicit timezone",
    )
    value, digest = read_once(path)
    require(
        isinstance(value, dict)
        and set(value) == {"schema", "observed_at", "account_id", "worker", "found"}
        and value["schema"] == ABSENCE_SCHEMA,
        "Not a reading of whether the Worker exists",
    )
    require(
        timedelta(0) <= at - moment(value["observed_at"]) <= MAX_ACTION_AGE,
        "Read the account again: the reading must be no more than 15 minutes old",
    )
    require(
        value["account_id"] == account_id and value["worker"] == name,
        "The reading is of another account or another Worker",
    )
    require(
        value["found"] is False,
        "A Worker of this name exists on the account. It is not created again: the command "
        "would replace what it serves with the placeholder and reset its routes",
    )
    return digest


def bootstrap(
    name: str,
    compatibility_date: str,
    account_id: str,
    absence: Path,
    node: Path,
    wrangler: Path,
    wrangler_sha256: str,
    output: Path,
) -> dict[str, Any]:
    """Write the placeholder, its configuration and a record of both; return the record."""
    # The release tools' own path rule: an ordinary local path, no links on the way.
    from scripts.release_files import checked

    require(valid_name(name), "Invalid Worker name")
    require(valid_compatibility_date(compatibility_date), "Invalid Worker compatibility date")
    require(valid_account(account_id), "The account is its 32-character identifier")
    node, wrangler, output = checked(node), checked(wrangler), checked(output)
    require(node.is_file() and wrangler.is_file(), "Name the reviewed Node and Wrangler files")
    require(sha256(wrangler) == wrangler_sha256, "This is not the reviewed Wrangler")
    require(not output.exists(), "The output folder already exists; use a new one")
    require(output.parent.is_dir(), "The output folder's parent does not exist")
    absence_sha256 = checked_absence(checked(absence), name, account_id, now())
    output.mkdir()
    placeholder = output / "placeholder"
    placeholder.mkdir()
    with (placeholder / "index.html").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(PLACEHOLDER)
    config = output / "bootstrap.jsonc"
    with config.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(configuration(name, compatibility_date, placeholder))
    record = {
        "schema": BOOTSTRAP_SCHEMA,
        "worker": name,
        "compatibility_date": compatibility_date,
        "account_id": account_id,
        "absence_sha256": absence_sha256,
        "configuration_sha256": sha256(config),
        "node_sha256": sha256(node),
        "wrangler_sha256": sha256(wrangler),
        # The account is named for the command, not left to whichever one is signed in.
        "environment": {"CLOUDFLARE_ACCOUNT_ID": account_id},
        # Wrangler leaves a small cache where it runs: here, not in a checkout.
        "run_in": str(output),
        # The form run against the account on November 28 and 29, 2026.
        "command": [str(node), str(wrangler), "deploy", "--config", str(config)],
        "creates": "the Worker, with one placeholder page, no route and no workers.dev address",
        "once": (
            "Run it once, and only while the account has no Worker of this name. It is not "
            "safe to repeat: against a Worker that exists it puts the placeholder in place "
            "of what is deployed and resets the Worker's routes."
        ),
        "then": (
            'The line "Current Version ID:" in the output is the version to give as '
            "base_version in the first release. Never run deploy for this Worker again."
        ),
    }
    with (output / "bootstrap.json").open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return record


def powershell(argv: list[str]) -> str:
    return "& " + " ".join("'" + item.replace("'", "''") + "'" for item in argv)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("bootstrap")
    command.add_argument("--name", required=True)
    command.add_argument("--compatibility-date", required=True)
    command.add_argument("--account-id", required=True)
    command.add_argument(
        "--absence", type=Path, required=True, help="A reading that the Worker does not exist"
    )
    command.add_argument("--node", type=Path, required=True)
    command.add_argument("--wrangler", type=Path, required=True)
    command.add_argument("--wrangler-sha256", required=True)
    command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    record = bootstrap(
        args.name,
        args.compatibility_date,
        args.account_id,
        args.absence,
        args.node,
        args.wrangler,
        args.wrangler_sha256,
        args.output,
    )
    print("Set-Location '" + record["run_in"].replace("'", "''") + "'")
    for name, value in record["environment"].items():
        print("$env:" + name + " = '" + value + "'")
    print(powershell(record["command"]))
    print("Creates " + record["creates"] + ".")
    print(record["once"])
    print(record["then"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
