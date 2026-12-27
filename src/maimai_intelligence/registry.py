"""Persistent inventory and evidence ledger, independent of transcription availability.

Only explicit acceptance functions change identity. Normalized metadata is a
candidate lookup, never an ID or an implicit provider mapping authorization.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from .identity_policy import normalized
from .metadata_policy import BUILTIN_CONTEXT, PolicyContext
from .snapshots import MAX_BYTES, atomic_json, canonical, read_json

VERSION = "maimai-registry-1"
# How the tables are stored. The registry itself, and its digest, stay at VERSION.
SPLIT_VERSION = "maimai-registry-split-1"
PARTS = "0123456789abcdef"
# MAX_BYTES bounds every stored file. These bound what the files add up to.
MAX_TABLE_BYTES = 256 * 1024 * 1024
MAX_REGISTRY_BYTES = 512 * 1024 * 1024
TABLES = ("songs", "charts", "observations", "mappings", "legacy-ids", "sources")
DIFFICULTIES = {"BASIC", "ADVANCED", "EXPERT", "MASTER", "RE:MASTER"}
STATES = {"available", "missing", "unreviewed", "ambiguous", "unsupported", "not_prepared"}


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def new_id(kind):
    return kind + ":" + str(uuid4())


def empty():
    return {"schema_version": VERSION, **{key: {} for key in TABLES}}


def _id(value, kind):
    try:
        return (
            value.startswith(kind + ":")
            and str(UUID(value.split(":", 1)[1])) == value[len(kind) + 1 :]
        )
    except (ValueError, AttributeError):
        return False


def capture_time(source: dict[str, Any]) -> datetime:
    """When an official capture was made, comparable however its time was written."""
    captured = source.get("captured_at")
    if not isinstance(captured, str):
        raise ValueError("Official observation time is missing")
    parsed = datetime.fromisoformat(captured.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Official observation time requires a timezone")
    return parsed.astimezone(UTC)


def official_captures(sources: dict[str, Any]) -> dict[str, list[str]]:
    """Accepted SEGA capture IDs by provider, oldest first."""
    result: dict[str, list[str]] = {}
    for source_id, source in sources.items():
        if source.get("provider") in {"sega-jp", "sega-intl"}:
            result.setdefault(source["provider"], []).append(source_id)
    for captures in result.values():
        times = {source_id: capture_time(sources[source_id]) for source_id in captures}
        if len(set(times.values())) != len(times):
            raise ValueError("Different official captures need different observation times")
        captures.sort(key=times.__getitem__)
    return result


def collapse_repeated_observations(value: dict[str, Any]) -> None:
    """Store an unchanged official observation once, on the newest capture that repeats it.

    The kept row names the first capture of its unbroken run in `first_snapshot_id`, so
    every capture between the two still accounts for it. A value that changed, or that
    skipped a capture, keeps its own row. The newest capture always stays complete.
    """
    observations = value["observations"]
    for captures in official_captures(value["sources"]).values():
        held: dict[str, dict[tuple[str, str], list[dict[str, Any]]]] = {
            source_id: {} for source_id in captures
        }
        for row in observations.values():
            if row["snapshot_id"] in held:
                held[row["snapshot_id"]].setdefault((row["subject_id"], row["field"]), []).append(
                    row
                )
        for older, newer in zip(captures, captures[1:], strict=False):
            for key, earlier in held[older].items():
                later = held[newer].get(key, [])
                # Two source rows can reach one chart. Without a single pair there is
                # no unambiguous run, so both captures keep their rows.
                if len(earlier) != 1 or len(later) != 1 or "first_snapshot_id" in later[0]:
                    continue
                if any(
                    earlier[0].get(k) != later[0].get(k)
                    for k in ("value", "region", "game_release", "effective_date")
                ):
                    continue
                later[0]["first_snapshot_id"] = earlier[0].get("first_snapshot_id", older)
                del observations[earlier[0]["observation_id"]]


def _official_run(
    observation: dict[str, Any], position: dict[str, tuple[str, int]]
) -> tuple[str, int, int] | None:
    """The provider and the first and last capture an official observation covers."""
    last = position.get(observation["snapshot_id"])
    if "first_snapshot_id" not in observation:
        return (last[0], last[1], last[1]) if last else None
    named = observation["first_snapshot_id"]
    first = position.get(named) if isinstance(named, str) else None
    if last is None or first is None or first[0] != last[0] or first[1] >= last[1]:
        raise ValueError("Invalid official observation run")
    return last[0], first[1], last[1]


def _official_counts(
    value: dict[str, Any], captures: dict[str, list[str]]
) -> dict[tuple[str, str], int]:
    """Check official runs and count the rows covering each capture, by field."""
    position = {
        source_id: (provider, index)
        for provider, ordered in captures.items()
        for index, source_id in enumerate(ordered)
    }
    runs: dict[tuple[str, str, str], list[tuple[int, int, object]]] = {}
    steps: dict[tuple[str, str], list[int]] = {}
    for observation in value["observations"].values():
        run = _official_run(observation, position)
        if run is None:
            continue
        provider, first, last = run
        field = observation["field"]
        runs.setdefault((provider, observation["subject_id"], field), []).append(
            (first, last, observation["value"])
        )
        change = steps.setdefault((provider, field), [0] * (len(captures[provider]) + 1))
        change[first] += 1
        change[last + 1] -= 1
    for spans in runs.values():
        spans.sort(key=lambda span: span[:2])
        for before, after in zip(spans, spans[1:], strict=False):
            # Two source rows can reach one chart in one capture. A run never shares one.
            if after[0] <= before[1] and (before[0] < before[1] or after[0] < after[1]):
                raise ValueError("Overlapping official observation runs")
    for (provider, subject, field), spans in runs.items():
        if field == "level" and (provider, subject, "listing") not in runs:
            raise ValueError("Incomplete official chart listing")
        if field != "listing":
            continue
        # Once observed, a chart is listed or explicitly not observed in every later capture.
        if spans[-1][1] != len(captures[provider]) - 1 or any(
            after[0] != before[1] + 1 for before, after in zip(spans, spans[1:], strict=False)
        ):
            raise ValueError("Incomplete official chart listing")
        if any(state not in {"listed", "not_observed_in_latest_capture"} for *_, state in spans):
            raise ValueError("Invalid official chart listing")
        listed = _covered((first, last) for first, last, state in spans if state == "listed")
        levels = runs.get((provider, subject, "level"), [])
        if listed != _covered((first, last) for first, last, _ in levels):
            raise ValueError("Incomplete official chart listing")
    counts = {}
    for (provider, field), change in steps.items():
        total = 0
        for source_id, step in zip(captures[provider], change, strict=False):
            total += step
            counts[source_id, field] = total
    return counts


def _covered(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Join ordered spans that touch, so equal coverage compares equal."""
    result: list[tuple[int, int]] = []
    for first, last in spans:
        if result and first <= result[-1][1] + 1:
            result[-1] = (result[-1][0], max(last, result[-1][1]))
        else:
            result.append((first, last))
    return result


def validate(
    value: dict[str, Any], *, policy_context: PolicyContext = BUILTIN_CONTEXT
) -> dict[str, Any]:
    if value.get("schema_version") != VERSION or set(value) != {"schema_version", *TABLES}:
        raise ValueError("Unsupported registry schema")
    if any(not isinstance(value[key], dict) for key in TABLES):
        raise ValueError("Invalid registry tables")
    slots = set()
    for sid, song in value["songs"].items():
        if not _id(sid, "song") or song.get("song_id") != sid or not song.get("evidence"):
            raise ValueError("Invalid accepted song identity")
        if song.get("redirect") and song["redirect"] not in value["songs"]:
            raise ValueError("Unknown song redirect")
    for cid, chart in value["charts"].items():
        slot = (
            chart.get("song_id"),
            chart.get("format"),
            chart.get("difficulty"),
            chart.get("variant_id"),
        )
        if (
            not _id(cid, "chart")
            or chart.get("chart_id") != cid
            or slot[0] not in value["songs"]
            or slot[1] not in {"STD", "DX"}
            or slot[2] not in DIFFICULTIES
            or not slot[3]
            or not chart.get("evidence")
            or (not chart.get("redirect") and slot in slots)
        ):
            raise ValueError("Invalid or duplicate accepted chart variant")
        if chart.get("redirect"):
            if chart["redirect"] not in value["charts"]:
                raise ValueError("Unknown chart redirect")
        else:
            slots.add(slot)
    for kind in ("songs", "charts"):
        for key in value[kind]:
            seen = set()
            while value[kind][key].get("redirect"):
                if key in seen:
                    raise ValueError("Registry redirect cycle")
                seen.add(key)
                key = value[kind][key]["redirect"]
    subjects = value["songs"].keys() | value["charts"].keys()
    policies = policy_context.policies
    for oid, observation in value["observations"].items():
        if (
            observation.get("subject_id") not in subjects
            or observation.get("snapshot_id") not in value["sources"]
            or observation.get("region") not in {None, "JP", "INTL"}
            or observation.get("observation_id") != oid
        ):
            raise ValueError("Orphaned registry observation")
        if observation.get("policy") == "metadata-waterfall-1":
            from .metadata_policy import FIELDS, number

            provider = value["sources"][observation["snapshot_id"]].get("provider")
            if (
                provider not in policies
                or observation["field"] not in FIELDS
                or observation.get("priority") != policies[provider].priority
                or number(observation["value"], observation["field"]) is None
                or observation["subject_id"] not in value["charts"]
                or not observation.get("evidence")
            ):
                raise ValueError("Invalid supplemental metadata observation")
        if observation["field"] == "listing":
            if observation["value"] not in {
                "listed",
                "not_observed_in_latest_capture",
                "announced",
                "removed",
                "unknown",
            }:
                raise ValueError("Unknown listing observation state")
            if observation["value"] in {"removed", "announced"} and (
                value["sources"][observation["snapshot_id"]].get("provider") != "sega-notice"
                or not observation.get("evidence")
                or not observation.get("effective_date")
            ):
                raise ValueError(
                    "Removal and announcement require explicit dated official notice evidence"
                )
    from .official_contract import PARSER, URLS

    official_counts = _official_counts(value, official_captures(value["sources"]))
    for source_id, source in value["sources"].items():
        binding = policy_context.binding(source.get("provider", ""))
        if binding is not None and (
            source.get("parser") != binding.parser_revision or source.get("url") != binding.url
        ):
            raise ValueError("Supplemental source parser revision or URL differs")
        if source.get("provider") not in {"sega-jp", "sega-intl"}:
            continue
        region = source.get("region")
        if (
            region not in URLS
            or source.get("url") != URLS[region]
            or source.get("parser") != PARSER
            or source.get("snapshot_id") != source_id
            or source.get("acquisition") != "complete_validated_capture"
            or not re.fullmatch(r"[0-9a-f]{64}", source.get("sha256", ""))
            or official_counts.get((source_id, "metadata"), 0) != source.get("ordinary_rows")
            or official_counts.get((source_id, "level"), 0) != source.get("chart_slots")
        ):
            raise ValueError("Incomplete or inconsistent accepted official snapshot")
    foreign = set()
    for mapping in value["mappings"].values():
        key = (mapping.get("provider"), mapping.get("game"), mapping.get("provider_id"))
        if mapping.get("state") not in {"accepted", "candidate", "rejected"}:
            raise ValueError("Unknown mapping state")
        if mapping["state"] != "accepted":
            continue
        if (
            mapping.get("subject_id") not in subjects
            or key in foreign
            or not mapping.get("evidence")
            or not mapping.get("acceptance_basis")
            or mapping.get("snapshot_id") not in value["sources"]
        ):
            raise ValueError("Invalid or conflicting accepted mapping")
        foreign.add(key)
        chart = value["charts"].get(mapping["subject_id"])
        if chart and (mapping.get("format"), mapping.get("difficulty")) != (
            chart["format"],
            chart["difficulty"],
        ):
            raise ValueError("Provider mapping changes chart variant")
    for release in value["legacy-ids"].values():
        for identity in release.values():
            if identity.get("chart_id") not in value["charts"] or not re.fullmatch(
                r"[0-9a-f]{64}", identity.get("source_hash", "")
            ):
                raise ValueError("Invalid legacy chart identity")
    from .enrichment import validate_enrichment

    return validate_enrichment(value)


def table_part(key: str) -> str:
    """The part file that holds a record, spread evenly by a hash of its key."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[0]


def _part_paths(table: str) -> dict[str, str]:
    return {part: f"{table}/{part}.json" for part in PARTS}


def _table_parts(rows: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any], bytes]]:
    """Each part of a table with its records and stored bytes, within the file limit."""
    split: dict[str, dict[str, Any]] = {part: {} for part in PARTS}
    for key, row in rows.items():
        split[table_part(key)][key] = row
    for part, held in split.items():
        raw = canonical(held) + b"\n"
        if len(raw) > MAX_BYTES:
            raise ValueError("Registry table part exceeds its byte budget")
        yield part, held, raw


def _check_table_bytes(sizes: dict[str, int]) -> None:
    """Bound each complete table and the registry, however many files store them."""
    if any(size > MAX_TABLE_BYTES for size in sizes.values()):
        raise ValueError("Registry table exceeds its byte budget")
    if sum(sizes.values()) > MAX_REGISTRY_BYTES:
        raise ValueError("Registry exceeds its total byte budget")


def check_registry_bytes(value: dict[str, Any]) -> None:
    """Refuse a registry that `write_registry` could not store."""
    _check_table_bytes(
        {table: sum(len(raw) for _, _, raw in _table_parts(value[table])) for table in TABLES}
    )


def _part_bytes(ref: object, expected: str) -> int:
    if (
        not isinstance(ref, dict)
        or ref.get("path") != expected
        or type(ref.get("bytes")) is not int
        or not 0 < ref["bytes"] <= MAX_BYTES
    ):
        raise ValueError("Invalid registry reference")
    return ref["bytes"]


def _read_part(root: Path, ref: dict[str, Any]) -> dict[str, Any]:
    path = (root / ref["path"]).resolve()
    # Compare text: Windows paths ignore case, and other systems would not find the file.
    if not path.is_relative_to(root) or path.relative_to(root).as_posix() != ref["path"]:
        raise ValueError("Registry reference leaves its directory")
    with path.open("rb") as stream:
        raw = stream.read(ref["bytes"] + 1)
    if len(raw) != ref["bytes"] or hashlib.sha256(raw).hexdigest() != ref.get("sha256"):
        raise ValueError("Registry integrity mismatch")
    return json.loads(raw)


def read_registry(
    directory: Path | str, *, policy_context: PolicyContext = BUILTIN_CONTEXT
) -> dict[str, Any]:
    """Read a registry stored as split tables, or as the earlier single files."""
    root = Path(directory).resolve()
    manifest = read_json(root / "manifest.json")
    files = manifest.get("files")
    layout = manifest.get("schema_version")
    if (
        layout not in {VERSION, SPLIT_VERSION}
        or not isinstance(files, dict)
        or set(files) != set(TABLES)
    ):
        raise ValueError("Incomplete registry manifest")
    # Check every reference and the totals before reading any table.
    sizes = {}
    for table, refs in files.items():
        if layout == VERSION:
            sizes[table] = _part_bytes(refs, table + ".json")
            continue
        if not isinstance(refs, dict) or set(refs) != set(PARTS):
            raise ValueError("Incomplete registry manifest")
        sizes[table] = sum(
            _part_bytes(refs[part], path) for part, path in _part_paths(table).items()
        )
    _check_table_bytes(sizes)
    result: dict[str, Any] = {"schema_version": VERSION}
    for table in TABLES:
        if layout == VERSION:
            result[table] = _read_part(root, files[table])
            continue
        rows: dict[str, Any] = {}
        for part in PARTS:
            held = _read_part(root, files[table][part])
            if not isinstance(held, dict) or any(table_part(key) != part for key in held):
                raise ValueError("Registry record is stored in the wrong part")
            rows.update(held)
        # Catalog lists follow record order, so restore the order of a single file.
        result[table] = dict(sorted(rows.items()))
    return validate(result, policy_context=policy_context)


def write_registry(
    value: dict[str, Any], directory: Path | str, *, policy_context: PolicyContext = BUILTIN_CONTEXT
) -> Path:
    """Write a fresh candidate. Existing registries are never partially overwritten."""
    validate(value, policy_context=policy_context)
    root = Path(directory)
    if root.exists() and any(root.iterdir()):
        raise ValueError("Use a fresh registry destination")
    entries: dict[str, dict[str, Any]] = {}
    contents = {}
    for table in TABLES:
        paths = _part_paths(table)
        entries[table] = {}
        for part, held, raw in _table_parts(value[table]):
            entries[table][part] = {
                "path": paths[part],
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            contents[paths[part]] = held
    _check_table_bytes(
        {table: sum(ref["bytes"] for ref in refs.values()) for table, refs in entries.items()}
    )
    for path, rows in contents.items():
        atomic_json(root / path, rows)
    # The manifest is written last, so an interrupted write never looks complete.
    atomic_json(root / "manifest.json", {"schema_version": SPLIT_VERSION, "files": entries})
    return root


def resolve(value: dict[str, Any], subject: str) -> str:
    table = value["charts"] if subject.startswith("chart:") else value["songs"]
    while table[subject].get("redirect"):
        subject = table[subject]["redirect"]
    return subject


def accept_mapping(
    value: dict[str, Any],
    *,
    provider: str,
    provider_id: str,
    subject_id: str,
    snapshot_id: str,
    evidence: Any,
    acceptance_basis: str = "reviewed",
    game: str = "maimaidx",
    **metadata: Any,
) -> None:
    if not evidence or snapshot_id not in value["sources"]:
        raise ValueError("Mapping acceptance requires captured evidence")
    key = digest([provider, game, provider_id])
    old = value["mappings"].get(key)
    if (
        old
        and old["state"] == "accepted"
        and resolve(value, old["subject_id"]) != resolve(value, subject_id)
    ):
        raise ValueError("Accepted provider identity cannot be silently redirected")
    row = {
        "provider": provider,
        "game": game,
        "provider_id": provider_id,
        "subject_id": subject_id,
        "snapshot_id": snapshot_id,
        "evidence": evidence,
        "acceptance_basis": acceptance_basis,
        "state": "accepted",
        **metadata,
    }
    if subject_id in value["charts"]:
        chart = value["charts"][subject_id]
        row.update(format=chart["format"], difficulty=chart["difficulty"])
    value["mappings"][key] = row


def source_mapping(value, provider, provider_id):
    mapping = value["mappings"].get(digest([provider, "maimaidx", provider_id]))
    return (
        resolve(value, mapping["subject_id"])
        if mapping and mapping["state"] == "accepted"
        else None
    )


def admit_song(value, metadata, *, evidence, basis):
    sid = new_id("song")
    value["songs"][sid] = {
        "song_id": sid,
        "metadata": deepcopy(metadata),
        "evidence": evidence,
        "acceptance_basis": basis,
        "status": "accepted",
    }
    return sid


def admit_chart(value, song_id, format_, difficulty, *, evidence, variant_id="ordinary"):
    song_id = resolve(value, song_id)
    for chart in value["charts"].values():
        if not chart.get("redirect") and (
            chart["song_id"],
            chart["format"],
            chart["difficulty"],
            chart["variant_id"],
        ) == (song_id, format_, difficulty, variant_id):
            return chart["chart_id"]
    cid = new_id("chart")
    value["charts"][cid] = {
        "chart_id": cid,
        "song_id": song_id,
        "format": format_,
        "difficulty": difficulty,
        "variant_id": variant_id,
        "evidence": evidence,
    }
    return cid


def merge_songs(value, source, target, *, evidence):
    """Reviewed correction only; conflicting chart slots require their own decision."""
    source, target = resolve(value, source), resolve(value, target)
    if source == target:
        return
    if not evidence:
        raise ValueError("Song merge needs review evidence")
    left = [c for c in value["charts"].values() if c["song_id"] == source and not c.get("redirect")]
    right = {
        (c["format"], c["difficulty"], c["variant_id"])
        for c in value["charts"].values()
        if c["song_id"] == target and not c.get("redirect")
    }
    if any((c["format"], c["difficulty"], c["variant_id"]) in right for c in left):
        raise ValueError("Overlapping chart identities require explicit chart reconciliation")
    for chart in left:
        chart["song_id"] = target
    value["songs"][source].update(redirect=target, redirect_evidence=evidence)


def analysis_fingerprint(row, implementation, *, parser, analyzer):
    """Metadata-free key; full container hash conservatively includes timing context."""
    if not row.get("body_sha256") or not row.get("source_raw_sha256"):
        raise ValueError("Analysis needs body and container context hashes")
    return digest(
        {
            "schema": "analysis-input-2",
            "input_id": row.get("input_id"),
            "body": row["body_sha256"],
            "container": row["source_raw_sha256"],
            "start": row.get("body_byte_start"),
            "end": row.get("body_byte_end"),
            "format": row["format"],
            "difficulty": row["difficulty"],
            "parser": parser,
            "analyzer": analyzer,
            "implementation": implementation,
        }
    )


def select_transcription(
    value: dict[str, Any],
    chart_id: str,
    row: dict[str, Any],
    *,
    snapshot_id: str,
    evidence: Any,
    legacy_chart_id: str,
    analysis_state: str = "not_prepared",
    provider: str = "neskol-input",
    acceptance_basis: str = "reviewed",
) -> str:
    """Select a reviewed source revision while keeping the persistent chart identity."""
    chart_id = resolve(value, chart_id)
    chart = value["charts"][chart_id]
    if (row.get("format"), row.get("difficulty")) != (chart["format"], chart["difficulty"]):
        raise ValueError("Transcription selection changes chart variant")
    if not evidence or snapshot_id not in value["sources"] or analysis_state not in STATES:
        raise ValueError("Transcription selection needs accepted provenance and explicit state")
    if not re.fullmatch(r"[0-9a-f]{64}", row.get("body_sha256", "")) or not re.fullmatch(
        r"[0-9a-f]{64}", row.get("source_raw_sha256", "")
    ):
        raise ValueError("Transcription selection needs body and container hashes")
    history = chart.setdefault("transcription_history", {})
    if chart.get("transcription"):
        history[digest(chart["transcription"])] = deepcopy(chart["transcription"])
    selected = {
        "legacy_chart_id": legacy_chart_id,
        "source_hash": row["body_sha256"],
        "container_hash": row["source_raw_sha256"],
        "snapshot_id": snapshot_id,
        "input_id": row["input_id"],
        "context": {k: row[k] for k in ("body_byte_start", "body_byte_end") if k in row},
        "evidence": evidence,
    }
    chart["transcription"] = selected
    chart["analysis_state"] = analysis_state
    from maimai_analyzer.catalog_navigation import source_constant

    chart["source_metadata"] = {
        "chart_constant": source_constant(row.get("source_level")),
        "source_path": row.get("source_path"),
        "bpm": None,
    }
    history[digest(selected)] = deepcopy(selected)
    accept_mapping(
        value,
        provider=provider,
        acceptance_basis=acceptance_basis,
        provider_id=row["input_id"],
        subject_id=chart_id,
        snapshot_id=snapshot_id,
        evidence=evidence,
        assertion={k: row[k] for k in ("title", "artist", "format", "difficulty")},
    )
    value["legacy-ids"].setdefault(snapshot_id, {})[legacy_chart_id] = {
        "chart_id": chart_id,
        "song_id": chart["song_id"],
        "source_hash": row["body_sha256"],
    }
    return chart_id


def bootstrap(value, data, release, *, source_inventory=(), select_current=False):
    """Import verified accepted release identities without reclassifying past review."""
    result = deepcopy(value)
    snapshot = "legacy:" + digest(data)
    result["sources"][snapshot] = {
        "provider": "legacy_published",
        "revision": release,
        "sha256": digest(data),
        "acquisition": "verified_retained_release",
    }
    rows = {row["input_id"]: row for row in source_inventory}
    by_song = {}
    for old_release in result["legacy-ids"].values():
        for old in old_release.values():
            by_song[old["song_id"]] = result["charts"][resolve(result, old["chart_id"])]["song_id"]
    aliases = result["legacy-ids"].setdefault(release, {})
    for profile in data["catalog"]:
        if profile.get("version") != "challenge-profile-1-experimental" or not profile.get(
            "source_hash"
        ):
            raise ValueError("Bootstrap requires genuine accepted legacy profiles")
        sid = by_song.get(profile["song_id"])
        if sid is None:
            sid = admit_song(
                result,
                {k: deepcopy(profile[k]) for k in ("title", "artist", "aliases") if k in profile},
                evidence=snapshot,
                basis="reviewed_supplement",
            )
            by_song[profile["song_id"]] = sid
        cid = source_mapping(result, "neskol-input", profile.get("input_id", profile["chart_id"]))
        if cid is None:
            cid = admit_chart(
                result, sid, profile["format"], profile["difficulty"], evidence=snapshot
            )
        legacy = {
            "chart_id": cid,
            "source_hash": profile["source_hash"],
            "song_id": profile["song_id"],
        }
        if profile["chart_id"] in aliases and aliases[profile["chart_id"]] != legacy:
            raise ValueError("Legacy release identity changed")
        aliases[profile["chart_id"]] = legacy
        chart = result["charts"][cid]
        # Bootstrap order is historical -> current. Only explicit bootstrap selects a revision.
        row = rows.get(profile.get("input_id"), {})
        selected_transcription = {
            "legacy_chart_id": profile["chart_id"],
            "source_hash": profile["source_hash"],
            "container_hash": row.get("source_raw_sha256"),
            "snapshot_id": snapshot,
            "input_id": profile.get("input_id"),
            "context": {k: row[k] for k in ("body_byte_start", "body_byte_end") if k in row},
        }
        if select_current or "transcription" not in chart:
            chart["transcription"] = selected_transcription
            chart["legacy_level"] = profile.get("level")
        navigation = data.get("navigation", {}).get("charts", {}).get(profile["chart_id"], {})
        if (select_current or "source_metadata" not in chart) and navigation.get(
            "source_hash"
        ) == profile["source_hash"]:
            chart["source_metadata"] = {
                k: deepcopy(navigation[k])
                for k in ("bpm", "chart_constant", "source_path", "genre", "version")
                if k in navigation
            }
        if not select_current and source_mapping(
            result, "neskol-input", profile.get("input_id", profile["chart_id"])
        ):
            continue
        accept_mapping(
            result,
            provider="neskol-input",
            provider_id=profile.get("input_id", profile["chart_id"]),
            subject_id=cid,
            snapshot_id=snapshot,
            evidence="Accepted retained release " + release,
            acceptance_basis="legacy_published",
        )
    for pid, row in data.get("provider_mapping", {}).get("charts", {}).items():
        if source_mapping(result, "kamaitachi", pid) and not select_current:
            continue
        if row["chart_id"] in aliases and aliases[row["chart_id"]]["source_hash"] == row.get(
            "source_hash"
        ):
            accept_mapping(
                result,
                provider="kamaitachi",
                provider_id=pid,
                subject_id=aliases[row["chart_id"]]["chart_id"],
                snapshot_id=snapshot,
                evidence="Published mapping in " + release,
                acceptance_basis="legacy_published",
                metadata=deepcopy(row),
                method=row.get("method", "published"),
            )
    for old, row in data.get("mai_notes", {}).get("charts", {}).items():
        if source_mapping(result, "mai-notes", row["id"]) and not select_current:
            continue
        if old in aliases and aliases[old]["source_hash"] == row.get("source_hash"):
            accept_mapping(
                result,
                provider="mai-notes",
                provider_id=row["id"],
                subject_id=aliases[old]["chart_id"],
                snapshot_id=snapshot,
                evidence="Published player link in " + release,
                acceptance_basis="legacy_published",
                metadata=deepcopy(data["mai_notes"] | {"charts": {}}),
                available=True,
            )
    return validate(result)


def metadata_candidates(value, title, artist):
    key = (normalized(title), normalized(artist))
    return sorted(
        sid
        for sid, song in value["songs"].items()
        if not song.get("redirect")
        and (normalized(song["metadata"].get("title")), normalized(song["metadata"].get("artist")))
        == key
    )
