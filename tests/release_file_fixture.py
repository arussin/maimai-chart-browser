"""Small real-file fixtures across release helpers and their imported aliases."""

from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts import prepare_data_release as data
from scripts import prepare_interface_release as tool
from scripts import prepare_staging_site as staging
from scripts import release_files

_CHECKED = release_files.checked


def bounded_fixture_file(path, limit=release_files.MAX_FILE):
    """Keep path and size checks without allocating 25 MiB for each tiny file."""
    path = release_files.checked(path)
    release_files.require(path.is_file(), "Expected a regular file: " + str(path))
    blocks, size = [], 0
    with path.open("rb") as stream:
        while block := stream.read(min(64 * 1024, limit + 1 - size)):
            blocks.append(block)
            size += len(block)
            release_files.require(size <= limit, "Input exceeds its read limit: " + str(path))
    return b"".join(blocks)


@contextmanager
def fixture_files(*, bypass_paths=False):
    """Patch the shared globals as well as every preparation alias.

    Only test-owned paths may bypass resolution. Nest the default context to
    restore real redirect checks inside a flow fixture that bypasses them.
    """
    checked = (lambda path: Path(path).absolute()) if bypass_paths else _CHECKED
    with ExitStack() as stack:
        for module in (release_files, tool, data, staging):
            stack.enter_context(patch.object(module, "raw_file", bounded_fixture_file))
            stack.enter_context(patch.object(module, "checked", checked))
        yield
