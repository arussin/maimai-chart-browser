"""Local release file checks shared by preparation and hosting evidence."""

import json
import os
import stat
from pathlib import Path

MAX_FILE = 25 * 1024**2
STAGING_BROWSER_RECEIPT = "staging-build.json"
STAGING_SITE_SCHEMA = "maimai-staging-site-1"
_PLAIN_DIRECTORIES: set[str] = set()


def require(value, message):
    if not value:
        raise ValueError(message)


def checked(path):
    """Plain directories are cached for this process, so callers must keep ancestors unchanged;
    replacing a checked parent with a redirect is not detected on later checks.
    """
    path = Path(os.path.abspath(path))
    require(not str(path).startswith("\\\\"), "Use an ordinary local path")
    for part in (path, *path.parents):
        key = str(part)
        # A directory already seen to be an ordinary directory in this run is not
        # re-examined for every file beneath it. Files are always examined.
        if key in _PLAIN_DIRECTORIES:
            break
        if not part.exists() and not part.is_symlink():
            continue
        info = part.lstat()
        require(
            not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_reparse_tag", 0) & 0x20000000,
            "Filesystem redirects are not permitted: " + str(part),
        )
        if stat.S_ISDIR(info.st_mode):
            _PLAIN_DIRECTORIES.add(key)
    return path.resolve()


def raw_file(path, limit=MAX_FILE):
    path = checked(path)
    require(path.is_file(), "Expected a regular file: " + str(path))
    blocks, size = [], 0
    with path.open("rb") as stream:
        while size <= limit and (block := stream.read(min(64 * 1024, limit + 1 - size))):
            blocks.append(block)
            size += len(block)
    require(size <= limit, "Input exceeds its read limit: " + str(path))
    return b"".join(blocks)


def read(path, limit=MAX_FILE):
    return json.loads(raw_file(path, limit).decode("utf-8-sig"))


def is_staging_site(base):
    """Whether a release folder is a staging site. Either mark is enough, so a folder
    that has lost one of them is still known for what it is."""
    marker = base / "planner-input" / STAGING_BROWSER_RECEIPT
    if marker.exists() or marker.is_symlink():
        return True
    record = base / "preparation.json"
    if not record.exists() and not record.is_symlink():
        return False
    value = read(record)
    return isinstance(value, dict) and (
        value.get("schema") in (STAGING_SITE_SCHEMA, "maimai-staging-rehearsal-1")
        or value.get("environment") == "staging-rehearsal"
    )
