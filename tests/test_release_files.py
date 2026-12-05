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
    def test_previously_plain_parent_redirect_is_outside_the_cached_check(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory).resolve() / "parent"
            parent.mkdir()
            path = parent / "input.json"
            path.write_text("{}", encoding="utf-8")
            lstat = Path.lstat
            for info in (
                SimpleNamespace(st_mode=stat.S_IFLNK),
                SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=0x20000000),
            ):
                release_files._PLAIN_DIRECTORIES.discard(str(parent))
                with (
                    self.subTest(info=info, cached=False),
                    patch.object(
                        Path,
                        "lstat",
                        autospec=True,
                        side_effect=lambda candidate, info=info: (
                            info if candidate == parent else lstat(candidate)
                        ),
                    ),
                    self.assertRaisesRegex(ValueError, "Filesystem redirects"),
                ):
                    release_files.raw_file(path)
                self.assertEqual(release_files.raw_file(path), b"{}")
                self.assertIn(str(parent), release_files._PLAIN_DIRECTORIES)
                with (
                    self.subTest(info=info),
                    patch.object(
                        Path,
                        "lstat",
                        autospec=True,
                        side_effect=lambda candidate, info=info: (
                            info if candidate == parent else lstat(candidate)
                        ),
                    ) as changed,
                ):
                    self.assertIs(parent.lstat(), info)
                    changed.reset_mock()
                    self.assertEqual(release_files.raw_file(path), b"{}")
                    self.assertNotIn(parent, [call.args[0] for call in changed.call_args_list])

    def test_raw_file_small_limit_boundaries_and_bytes(self):
        limit = 7
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "input.bin"
            for raw in (b"", b"\x00\xff\r\n", b"1234567", b"12345678"):
                path.write_bytes(raw)
                with self.subTest(size=len(raw)):
                    if len(raw) <= limit:
                        self.assertEqual(release_files.raw_file(path, limit), raw)
                    else:
                        with self.assertRaisesRegex(ValueError, "Input exceeds its read limit"):
                            release_files.raw_file(path, limit)
            path.write_bytes(b"")
            self.assertEqual(release_files.raw_file(path, 0), b"")
            path.write_bytes(b"x")
            with self.assertRaisesRegex(ValueError, "Input exceeds its read limit"):
                release_files.raw_file(path, 0)

    def test_raw_file_real_limit_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "input.bin"
            with path.open("wb") as stream:
                stream.truncate(release_files.MAX_FILE)
            self.assertEqual(release_files.raw_file(path), bytes(release_files.MAX_FILE))
            with path.open("ab") as stream:
                stream.write(b"x")
            with self.assertRaisesRegex(ValueError, "Input exceeds its read limit"):
                release_files.raw_file(path)

    def test_raw_file_bounds_each_request_and_total_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / "input.bin"
            limit = 2 * 64 * 1024
            for raw, bound in ((b"small", release_files.MAX_FILE), (bytes(limit + 10), limit)):
                path.write_bytes(raw)
                requests, returned = [], []
                with path.open("rb") as stream:
                    read = stream.read

                    def tracked(size, requests=requests, returned=returned, read=read):
                        requests.append(size)
                        block = read(size)
                        returned.append(len(block))
                        return block

                    with (
                        patch.object(Path, "open", return_value=stream),
                        patch.object(stream, "read", side_effect=tracked),
                    ):
                        if len(raw) <= bound:
                            self.assertEqual(release_files.raw_file(path, bound), raw)
                        else:
                            with self.assertRaisesRegex(ValueError, "Input exceeds its read limit"):
                                release_files.raw_file(path, bound)
                self.assertTrue(all(0 < size <= 64 * 1024 for size in requests))
                self.assertEqual(sum(returned), min(len(raw), bound + 1))

    def test_raw_file_refuses_directory_and_missing_file_before_open(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for path in (root, root / "missing"):
                with (
                    self.subTest(path=path),
                    patch.object(Path, "open", side_effect=AssertionError("opened invalid path")),
                    self.assertRaisesRegex(ValueError, "Expected a regular file"),
                ):
                    release_files.raw_file(path)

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
