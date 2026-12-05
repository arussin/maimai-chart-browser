"""The fixture cache must defer invalid requests to the production builder."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from maimai_intelligence import public_release
from tests import release_fixture_snapshot as fixtures


class PipelineFixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.browser = self.root / "browser"
        self.previous = self.root / "previous" / "public"
        self.output = self.root / "run" / "public"
        self.browser.mkdir()
        self.previous.mkdir(parents=True)
        self.enterContext(patch.object(fixtures, "_PIPELINES", {}))

    def seed(self, preserve=False):
        key = (
            fixtures.FixtureTree.read(self.browser),
            fixtures.FixtureTree.read(self.previous),
            preserve,
        )
        fixtures._PIPELINES[key] = fixtures.FixtureTree((), ((Path("cached"), b"clean"),))

    def test_absent_and_empty_outputs_restore_without_building(self):
        self.seed()
        with patch.object(public_release, "build_public_release") as build:
            fixtures.pipeline_public(self.browser, self.previous, self.output, False)
            self.assertEqual((self.output / "cached").read_bytes(), b"clean")
            (self.output / "cached").unlink()
            fixtures.pipeline_public(self.browser, self.previous, self.output, False)
            self.assertEqual((self.output / "cached").read_bytes(), b"clean")
            build.assert_not_called()

    def test_non_bool_preserve_defers_even_when_equal_to_cached_bool(self):
        self.seed(False)
        self.seed(True)
        cached = fixtures._PIPELINES.copy()

        def build(browser, output, **kwargs):
            output.mkdir(parents=True, exist_ok=True)
            (output / "cached").write_bytes(b"builder")

        for preserve in (0, 1, [], None):
            with (
                self.subTest(preserve=preserve),
                patch.object(public_release, "build_public_release", side_effect=build) as builder,
            ):
                fixtures.pipeline_public(self.browser, self.previous, self.output, preserve)
                self.assertIs(builder.call_args.kwargs["preserve_web_analytics"], preserve)
                self.assertEqual((self.output / "cached").read_bytes(), b"builder")
                self.assertEqual(fixtures._PIPELINES, cached)
                self.assertNotIn(None, fixtures._PIPELINES)
                (self.output / "cached").unlink()

    def test_nonempty_or_file_output_is_not_overwritten(self):
        self.seed()
        self.output.mkdir(parents=True)
        keep = self.output / "unique"
        keep.write_bytes(b"keep")
        with self.assertRaisesRegex(ValueError, "fresh release directory"):
            fixtures.pipeline_public(self.browser, self.previous, self.output, False)
        self.assertEqual(keep.read_bytes(), b"keep")
        file = self.root / "file"
        file.write_bytes(b"keep")
        with self.assertRaises(NotADirectoryError):
            fixtures.pipeline_public(self.browser, self.previous, file, False)
        self.assertEqual(file.read_bytes(), b"keep")

    def test_overlapping_inputs_defer_to_builder(self):
        self.seed()
        cached = fixtures._PIPELINES.copy()
        for output in (self.browser, self.browser / "nested", self.browser.parent):
            with (
                self.subTest(output=output),
                self.assertRaisesRegex(
                    ValueError, "Public release must be separate from retained preview"
                ),
            ):
                fixtures.pipeline_public(self.browser, self.previous, output, False)
            self.assertFalse((output / "cached").exists())
            self.assertEqual(fixtures._PIPELINES, cached)

    def test_previous_overlap_success_does_not_enter_cache(self):
        self.seed()
        cached = fixtures._PIPELINES.copy()

        def build(browser, output, **kwargs):
            output.mkdir(parents=True, exist_ok=True)
            (output / "cached").write_bytes(b"builder")

        for output in (self.previous, self.previous / "nested", self.previous.parent):
            with (
                self.subTest(output=output),
                patch.object(public_release, "build_public_release", side_effect=build),
            ):
                fixtures.pipeline_public(self.browser, self.previous, output, False)
                self.assertEqual((output / "cached").read_bytes(), b"builder")
                self.assertEqual(fixtures._PIPELINES, cached)
                self.assertNotIn(None, fixtures._PIPELINES)
                (output / "cached").unlink()

    def test_previous_parent_path_cannot_enter_cache(self):
        for root in (self.output.parent, self.previous.parent):
            for spelling in (str(root), root.as_posix(), str(root).replace("\\", "\\\\")):

                def build(*args, spelling=spelling, **kwargs):
                    self.output.mkdir(parents=True, exist_ok=True)
                    (self.output / "leak").write_bytes(spelling.encode())

                with (
                    self.subTest(spelling=spelling),
                    patch.object(public_release, "build_public_release", side_effect=build),
                    self.assertRaises(AssertionError),
                ):
                    fixtures.pipeline_public(self.browser, self.previous, self.output, False)
                self.assertEqual(fixtures._PIPELINES, {})
                (self.output / "leak").unlink()
