"""Small real-file fixtures across release helpers and their imported aliases."""

from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts import prepare_data_release as data
from scripts import prepare_interface_release as tool
from scripts import prepare_staging_site as staging
from scripts import release_files

_CHECKED = release_files.checked


@contextmanager
def fixture_files(*, bypass_paths=False):
    """Patch the shared globals as well as every preparation alias.

    Only test-owned paths may bypass resolution. Nest the default context to
    restore real redirect checks inside a flow fixture that bypasses them.
    """
    checked = (lambda path: Path(path).absolute()) if bypass_paths else _CHECKED
    with ExitStack() as stack:
        for module in (release_files, tool, data, staging):
            stack.enter_context(patch.object(module, "checked", checked))
        yield
