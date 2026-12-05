"""Redirect refusals must come from the shared file checks, including aliases."""

import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import prepare_data_release as data
from scripts import prepare_interface_release as tool
from scripts import prepare_staging_site as staging
from scripts import release_files


class ReleaseFiles(unittest.TestCase):
    def test_readers_refuse_redirects_in_the_shared_helper(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "preparation.json"
            path.write_text("{}", encoding="utf-8")
            readers = {
                "raw_file": release_files.raw_file,
                "read": release_files.read,
                "interface.read": tool.read,
                "catalog.read": data.read,
                "staging.read": staging.read,
                "is_staging_site": lambda path: release_files.is_staging_site(path.parent),
            }
            lstat = Path.lstat
            for name, reader in readers.items():
                reader(path)
                for info in (
                    SimpleNamespace(st_mode=stat.S_IFLNK),
                    SimpleNamespace(st_mode=stat.S_IFREG, st_reparse_tag=0x20000000),
                ):
                    with (
                        self.subTest(reader=name, info=info),
                        patch.object(
                            Path,
                            "lstat",
                            autospec=True,
                            side_effect=lambda candidate, info=info: (
                                info if candidate == path else lstat(candidate)
                            ),
                        ),
                        self.assertRaisesRegex(ValueError, "Filesystem redirects"),
                    ):
                        reader(path)
