"""Run one stage's command for a release and write the receipt the stage is recorded with.

  python -B -m scripts.run_release_command --release RELEASE --stage STAGE --receipt FILE
      [--hosting HOSTING_CHECK]

``--hosting`` is required for stages that change what is published: production,
worker-deploy and Worker-only worker-rollback. It is an account reading from the
last 15 minutes. Upload stages refuse it.

For a release whose specification has a ``worker`` section. The command is not taken from
the caller. The release driver is asked for it at that moment, after it has verified the
release's files, the reviewed Node and Wrangler, and every gate before the stage; a stage
that is already recorded, or whose gates do not hold, does not run.

The receipt file, which is kept outside the release folder, is created before the command
starts and completed when it ends, so a run always leaves one: ``completed`` with the exit
status, ``interrupted`` when the run was cut short, or ``not-started``. A receipt still
marked ``started`` means this recorder itself was stopped. Only a ``completed`` receipt with
exit status 0 can be recorded. After any other outcome, find out what the command did on
the account before running the stage again.

The command's output is shown as it comes, with email addresses and the common written
forms of a credential masked. That masking is a courtesy, not a guarantee: treat what is
shown as private. None of the output is kept. The receipt holds only the few facts a stage
needs from it (the Pages deployment, the Worker version, the version a deploy replaced).
This tool never reads a credential.

This is the only release tool that runs an upload or a deploy. It decides nothing: which
command, and whether it may run, are the driver's gates and Adam's approval.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from scripts import prepare_interface_release as tool
from scripts import release_driver as driver

SCHEMA = driver.RECEIPT_SCHEMA
ACCOUNT_SOURCE = "the release specification, set as CLOUDFLARE_ACCOUNT_ID for the command"
CONFIGURATION_NAMES = ("wrangler.toml", "wrangler.json", "wrangler.jsonc")
# Settings that would make the tool print more than its ordinary progress, or lay its lines
# out differently from the runs the patterns below were taken from.
DROPPED_SETTINGS = (
    "WRANGLER_LOG",
    "WRANGLER_LOG_SANITIZE",
    "NODE_DEBUG",
    "DEBUG",
    "COLUMNS",
    "LINES",
    "FORCE_COLOR",
)

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
EMAIL = re.compile(r"[\w.+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
# A name ending in one of these words, quoted or not, then ":" or "=": the rest of the line
# is hidden. That covers headers, settings, JSON members and signed address parameters.
KEYED = re.compile(
    r"(?i)([\"']?[\w-]*(?:authorization|cookie|auth-key|auth-email|api[_-]?key|access[_-]?key"
    r"|token|secret|password|signature|credential)[\"']?)(\s*[:=]\s*)\S.*"
)
BEARER = re.compile(r"(?i)\b(bearer)\s+\S+")

# Lines Wrangler 4.135.0 printed in the retained runs of November 22 to 29, 2026.
UUID_TEXT = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
PAGES_LINE = re.compile(
    r".*Deployment complete!.*https://([0-9a-f]{8})\."
    + re.escape(driver.PROJECT)
    + r"\.pages\.dev(?![\w.-]).*"
)
VERSION_LINE = re.compile(r"Worker Version ID:\s+(" + UUID_TEXT + r")")
CURRENT_START, CURRENT_END = "Your current deployment has", "Fetching versions"
SHARE_LINE = re.compile(r"\W*\((\d+(?:\.\d+)?)%\)\s+(" + UUID_TEXT + r")")
DEPLOYED_LINE = re.compile(
    r"\W*SUCCESS\s+Deployed\s+(\S+)\s+version\s+(" + UUID_TEXT + r")\s+at\s+100%(?:\s+\(.*\))?"
)


def stamp(instant: datetime) -> str:
    """Times are kept to the microsecond, so a command that follows a gate within the same
    second is still seen to follow it."""
    return instant.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def now() -> str:
    return stamp(driver.clock())


def scrub(line: str) -> str:
    """A sign-in address or a credential in the tool's output is not for a screen or a log."""
    line = EMAIL.sub("<email>", line)
    line = KEYED.sub(lambda found: found[1] + found[2] + "<hidden>", line)
    return BEARER.sub(lambda found: found[1] + " <hidden>", line)


def show(line: str, stream: TextIO | None = None) -> None:
    """Print a line wherever output goes, replacing what that place cannot encode."""
    stream = sys.stdout if stream is None else stream
    encoding = getattr(stream, "encoding", None) or "utf-8"
    stream.write(line.encode(encoding, errors="replace").decode(encoding, errors="replace") + "\n")
    stream.flush()


def only(found: set[Any]) -> Any:
    return next(iter(found)) if len(found) == 1 else None


def observe(stage: str, lines: list[str]) -> dict[str, Any]:
    """The few facts a stage is recorded with, read from whole lines of the tool's output.
    A fact the output does not state exactly once is left empty, and the driver refuses it."""
    if stage in driver.PAGES_STAGES:
        return {"pages_deployment": only({m[1] for m in map(PAGES_LINE.fullmatch, lines) if m})}
    if stage == "worker-version":
        return {"worker_version": only({m[1] for m in map(VERSION_LINE.fullmatch, lines) if m})}
    deployed: set[tuple[str, str]] = set()
    replaced: list[dict[str, Any]] = []
    inside = False
    for line in lines:
        if CURRENT_START in line:
            inside = True
        elif CURRENT_END in line:
            inside = False
        elif inside and (share := SHARE_LINE.fullmatch(line)):
            percent = float(share[1])
            replaced.append(
                {"version": share[2], "percent": int(percent) if percent.is_integer() else percent}
            )
        if done := DEPLOYED_LINE.fullmatch(line):
            deployed.add((done[1], done[2]))
    one = only(deployed)
    return {
        "deployed": {"worker": one[0], "version": one[1]} if one else None,
        "replaced": replaced,
    }


def quiet_folder(release: Path) -> Path:
    """Wrangler reads configuration from the folder it runs in and from those above it. It
    runs in the release folder, which must have none, so only the arguments decide."""
    for folder in (release, *release.parents):
        for name in CONFIGURATION_NAMES:
            tool.require(
                not (folder / name).exists(),
                "Wrangler would pick up the configuration at " + str(folder / name),
            )
    tool.require(
        not (release / "functions").exists(),
        "A functions folder beside the release would be published as code",
    )
    return release


def write(path: Path, value: dict[str, Any], *, new: bool) -> None:
    target = path if new else path.with_name(path.name + ".partial")
    with target.open("x" if new else "w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    if not new:
        os.replace(target, path)


def stop(process: Any) -> None:
    """End a command that was cut short. A second interruption ends it at once."""
    try:
        process.terminate()
        process.wait(timeout=10)
    except BaseException:  # noqa: BLE001 -- whatever interrupts the wait, the command must end
        process.kill()
        process.wait()


def run(
    release: Path, stage: str, receipt: Path, hosting: Path | None = None, *, echo: bool = True
) -> int:
    """Run the stage's command and write its receipt. Returns the command's exit status,
    130 for a run that was cut short and 127 for one that could not start."""
    folder = tool.checked(release)
    receipt = tool.checked(receipt)
    partial = tool.checked(receipt.with_name(receipt.name + ".partial"))
    # What lies in the release folder is published or archived, and a file put there could
    # be read by the tool as configuration.
    tool.require(not receipt.is_relative_to(folder), "Keep the receipt outside the release folder")
    tool.require(
        receipt.name.lower() not in CONFIGURATION_NAMES,
        "A receipt with that name would be read by Wrangler as configuration",
    )
    tool.require(receipt.parent.is_dir(), "The receipt's folder does not exist")
    tool.require(
        not receipt.exists() and not partial.exists(),
        "A receipt already exists there; each run gets its own",
    )
    plan = driver.runnable(folder, stage, hosting)
    quiet_folder(folder)
    tool.require(
        os.environ.get("CLOUDFLARE_ACCOUNT_ID") in (None, "", plan["account_id"]),
        "CLOUDFLARE_ACCOUNT_ID names a different account from the release's",
    )
    environment = {
        name: value for name, value in os.environ.items() if name.upper() not in DROPPED_SETTINGS
    }
    environment.update(
        WRANGLER_SEND_METRICS="false", CI="true", CLOUDFLARE_ACCOUNT_ID=plan["account_id"]
    )
    # The command's start is taken here, after the release has been verified, which can
    # take minutes: it is the start the receipt records and every time check uses.
    started = driver.clock()
    # A command follows the gate before it. Checked now, because afterwards is too late: a
    # receipt that starts before that gate's recorded time is refused.
    not_before = plan.pop("not_before")
    tool.require(
        not_before is None or started >= driver.moment(not_before),
        "The gate before this stage is dated later than now (" + str(not_before) + ")",
    )
    # The reading of the account must still be fresh at this moment, not only when the
    # verification began.
    read_by = plan.pop("read_by")
    tool.require(
        read_by is None or started <= driver.moment(read_by),
        "The hosting check is now more than 15 minutes old; read the account again",
    )
    value: dict[str, Any] = {
        "schema": SCHEMA,
        "outcome": "started",
        **plan,
        "account_source": ACCOUNT_SOURCE,
        "started_at": stamp(started),
    }
    attempt = None
    if value["schema"] == driver.WORKER_ONLY_RECEIPT_SCHEMA:
        # Preserve even an interrupted first deploy inside the retained release. The
        # caller's receipt remains separate and is never reused by another command.
        number = len(list(folder.glob("command-*.json"))) + 1
        attempt = folder / f"command-{number:04d}.json"
    # The receipt exists before anything runs, so no outcome goes unrecorded.
    write(receipt, value, new=True)
    if attempt is not None:
        write(attempt, value, new=True)
    clock = time.monotonic()
    lines: list[str] = []

    def finish(outcome: str, code: int | None) -> None:
        value.update(
            outcome=outcome,
            exit_code=code,
            finished_at=now(),
            seconds=round(time.monotonic() - clock, 3),
            observed=observe(stage, lines) if outcome == "completed" else {},
            output_lines=len(lines),
        )
        try:
            write(receipt, value, new=False)
            if attempt is not None:
                write(attempt, value, new=False)
        except OSError:
            status = "" if code is None else " with exit status " + str(code)
            show(
                'The receipt could not be completed and still says "started". The command '
                "itself was: " + outcome + status + ".",
                sys.stderr,
            )
            raise

    try:
        if attempt is not None and read_by is not None and driver.clock() > driver.moment(read_by):
            finish("not-started", None)
            raise ValueError(
                "The hosting check is now more than 15 minutes old; read the account again"
            )
        process = subprocess.Popen(  # noqa: S603 -- the driver's own command, no shell
            plan["argv"],
            cwd=folder,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=environment,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as error:
        finish("not-started", None)
        show("The command could not be started: " + type(error).__name__, sys.stderr)
        return 127
    cut_short: BaseException | None = None
    code: int | None = None
    try:
        if process.stdout is None:  # pragma: no cover - PIPE was requested above
            raise RuntimeError("The command's output could not be read")
        for raw in process.stdout:
            line = ANSI.sub("", raw).strip()
            lines.append(line)
            if echo:
                try:
                    show(scrub(line))
                except (OSError, ValueError):
                    echo = False  # Nowhere left to show it; the command still runs to its end.
        code = process.wait()
    except BaseException as error:  # noqa: BLE001 -- the receipt must say the run was cut short
        cut_short = error
        stop(process)
    finally:
        if process.stdout is not None:
            process.stdout.close()
    if cut_short is not None:
        finish("interrupted", None)
        show(
            "The command was cut short and may or may not have taken effect. Check the "
            "account before running this stage again; a repeat needs a new receipt file.",
            sys.stderr,
        )
        if not isinstance(cut_short, KeyboardInterrupt):
            raise cut_short
        return 130
    finish("completed", code)
    if code == 0 and not all(value["observed"].values()):
        show(
            "The command succeeded, but its output did not state everything this stage is "
            'recorded with (see "observed" in the receipt), so this receipt will be refused. '
            "Check the account before doing anything else.",
            sys.stderr,
        )
    return 0 if code is None else code


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--stage", choices=driver.ALL_STAGES, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument(
        "--hosting",
        type=Path,
        help="traffic-changing stages: a hosting check read in the last 15 minutes",
    )
    args = parser.parse_args(arguments)
    return run(args.release, args.stage, args.receipt, args.hosting)


if __name__ == "__main__":
    sys.exit(main())
