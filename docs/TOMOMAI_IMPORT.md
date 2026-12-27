# Tomomai file imports

Read from Tomomai's public source at `d68dc0fc0aa2420ad793ce02f4609e6e37ff364a`
(13 December 2026) and its public code and chart lists on 27 December 2026. No
visitor's file was available; the usage counter records only an error category.

## Accepted files

| File | Where it comes from | Identity |
|---|---|---|
| Site download | A player's own profile, **Developer** tab, **Export Snapshot as JSON** | Title and artist; it has no chart ID |
| Current API | `/api/v1/games/maimai/snapshots/latest` and `/recents` | Eight-character chart ID |
| Older API | Files saved before Tomomai moved its API in October 2026 | Eight-character chart ID |

- The download keeps `displayName`, `region` and `fetchedAt` under `metadata`. Its
  region must agree with the one selected in the dialog.
- The current API sends integer codes for difficulty, chart type, combo and sync,
  and names scores `scoreValue` and `secondaryScore`. Codes are only ever appended
  upstream; an unknown code rejects the file.
- Tomomai files Utage as a difficulty of an ordinary STD or DX chart. Those scores
  are left out and counted, as for other importers. They no longer reject the file.
- A response naming another game is rejected: CHUNITHM codes would otherwise read
  as maimai charts. The old API addresses answer 410 with an error body, which is
  not a score file.
- Outside the site download a missing chart ID still rejects the file.

## Matching

A score matches a catalog chart on exact title, artist, format and difficulty.
Tomomai writes some official names with other character widths (`!` for `！`, `~`
for `～`, `II` for `Ⅱ`), so its leftover charts get a second pass that compares
NFKC-folded text. Case, wording and punctuation must still agree, both sides must
be unique, and other providers keep the exact rule.

Measured on 27 December with Tomomai's full chart list and catalog
`research-f59e3526782e`: 6,607 of 6,632 ordinary charts match, against 6,085 with
the exact rule alone. No two charts on either side fold together. The rest stay
saved and unmatched; they include one song with no artist and one with a blank
title.

## Importing both kinds of file

A download and an API response name the same chart differently. When both belong to
one saved player, `runtime/import-align.ts` keeps the chart ID already saved, so
the chart stays one entry. It joins only an ID with a no-ID entry whose complete
metadata is unique on both sides. Two different Tomomai IDs are never joined.
