import json
import tempfile
import unittest
from pathlib import Path

from scripts.build_import_metadata import build


def inputs(folder, lxns_songs, fish_songs):
    folder = Path(folder)
    (folder / "lxns-metadata.json").write_text(json.dumps({"songs": lxns_songs}), encoding="utf-8")
    (folder / "fish-metadata.json").write_text(json.dumps(fish_songs), encoding="utf-8")
    return folder


def lxns_song(sid, title, artist):
    charts = [{"difficulty": i} for i in range(4)]
    return {"id": sid, "title": title, "artist": artist, "difficulties": {"standard": charts}}


def fish_song(sid, title, artist):
    return {
        "id": str(sid),
        "type": "SD",
        "title": title,
        "level": ["1"] * 4,
        "basic_info": {"artist": artist},
    }


class ImportMetadataBuilderTests(unittest.TestCase):
    def test_removed_tracker_rows_are_kept_and_reviewed_artists_apply(self):
        previous = {
            "tables": {
                "lxns": {
                    "7:STD": ["Retired", "Someone", "", 15],
                    "8:STD": ["Stale", "Old", "", 15],
                },
                "diving-fish": {"7:STD": ["Retired", "Someone", "", 15]},
            }
        }
        equivalents = {
            "songs": [
                {
                    "title": "Fictional",
                    "format": "STD",
                    "trackerArtist": "A B",
                    "catalogArtist": "A feat. B",
                    "ids": {"lxns": "9", "diving-fish": "9"},
                }
            ]
        }
        with tempfile.TemporaryDirectory() as folder:
            source = inputs(
                folder,
                [lxns_song(8, "Stale", "New"), lxns_song(9, "Fictional", "A B")],
                [fish_song(9, "Fictional", "A B")],
            )
            result = build(
                source,
                include_file_providers=False,
                captured_on="2026-12-21",
                previous=previous,
                equivalents=equivalents,
            )
            self.assertEqual(result["capturedOn"], "2026-12-21")
            lxns, fish = result["tables"]["lxns"], result["tables"]["diving-fish"]
            self.assertEqual(lxns["7:STD"], ["Retired", "Someone", "", 15])
            self.assertEqual(fish["7:STD"], ["Retired", "Someone", "", 15])
            # A row still on the list is never replaced by its older copy.
            self.assertEqual(lxns["8:STD"][1], "New")
            self.assertEqual(lxns["9:STD"][:2], ["Fictional", "A feat. B"])
            self.assertEqual(fish["9:STD"][:2], ["Fictional", "A feat. B"])
            # Carried over from a snapshot that already holds the catalog spelling.
            again = build(
                source,
                include_file_providers=False,
                previous={"tables": {"lxns": {}, "diving-fish": {}}},
                equivalents=equivalents,
            )
            self.assertEqual(again["tables"]["lxns"]["9:STD"][1], "A feat. B")

    def test_a_reviewed_artist_that_no_longer_reads_as_reviewed_stops_the_build(self):
        equivalents = {
            "songs": [
                {
                    "title": "Fictional",
                    "format": "STD",
                    "trackerArtist": "A B",
                    "catalogArtist": "A feat. B",
                    "ids": {"lxns": "9"},
                }
            ]
        }
        with tempfile.TemporaryDirectory() as folder:
            source = inputs(folder, [lxns_song(9, "Fictional", "Somebody else")], [])
            with self.assertRaisesRegex(ValueError, "no longer applies"):
                build(source, include_file_providers=False, equivalents=equivalents)


if __name__ == "__main__":
    unittest.main()
