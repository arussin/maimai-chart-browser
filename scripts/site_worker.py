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
import hashlib
import json
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

HOSTING_SCHEMA = "maimai-hosting-check-2"
ABSENCE_SCHEMA = "maimai-worker-absence-1"
BOOTSTRAP_SCHEMA = "maimai-site-worker-bootstrap-1"
WORKER_FIELDS = ("name", "deployed", "deployed_at", "routes")
OBSERVATION_FIELDS = ("sha256", "observed_at", "account_id", "worker")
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


def read_once(path: Path) -> tuple[Any, str]:
    """A small JSON file and its SHA-256, from one reading of its bytes, so the hash is of
    exactly what was judged."""
    path = Path(path)
    require(path.is_file(), "Expected a regular file: " + str(path))
    with path.open("rb") as stream:
        raw = stream.read(1024**2 + 1)
    require(len(raw) <= 1024**2, "The file is too large to be a reading of the account")
    return json.loads(raw.decode("utf-8-sig")), hashlib.sha256(raw).hexdigest()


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
    require(
        isinstance(observed, dict)
        and set(observed) == set(OBSERVATION_FIELDS)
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
    check, digest = read_once(path)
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
    from scripts.prepare_interface_release import checked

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
