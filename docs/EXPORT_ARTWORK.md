# Export-sized song artwork

PNG generation uses a separate reviewed export index. Canonical chart/song IDs,
accepted catalogs, regional projections and the ordinary 128px jacket assets remain
unchanged. The browser loads the export resolver only while generating an image;
image requests remain same-origin, content-addressed WebP with omitted credentials.
There are no runtime calls to external artwork providers.

`assets/export-artwork/manifest.json` binds each override to a canonical song UUID,
JP or INTL region, exact selected title/artist, and the accepted thumbnail hash.
A changed identity or thumbnail invalidates the override. CN, PRIVATE and unknown
regions keep their accepted existing image; this index does not claim a reviewed
China catalog projection. A jacketless song requires its own explicit binding.
Missing overrides keep the thumbnail. Generation prepares ordinary thumbnails for
all charts before starting optional larger-image upgrades. Both phases share one
image-preparation deadline and at most six concurrent jobs: five seconds for a
Best 50, ten for an achievement image, whose single cover spans almost half its
width (552 of 1,200 pixels). The interface-artwork scripts are waited for at most
five seconds in a Best 50 and seven in an achievement image. For an achievement
image of a JP or INTL chart the export resolver is requested as soon as that wait
ends, so its download overlaps the embedded images and the thumbnail instead of
starting after them; whatever it still needs once the thumbnail has settled comes
out of the same deadline. A Best 50 requests the resolver after its thumbnails, as
before, and charts of other regions never request it. When the larger cover of an
achievement image could not be resolved or loaded in time, its dialog says the
cover may not be at full size and suggests creating the image again; a Best 50
keeps the plain message. A decoded
thumbnail stays available if an upgrade fails, times out or finishes too late;
identical ordinary and preferred URLs reuse the same image without another fetch.
Missing or failed thumbnails can still receive a reviewed larger image when time
remains. Very slow thumbnail or preceding interface-artwork loads can still leave
neutral placeholders. PNG encoding and preview decoding follow image preparation
and are outside that deadline.

Image bytes are intentionally absent from the source package. The reviewed input
store for this release is `C:\Dev\maimai\artwork-inputs\export-jackets-20261017`.
It retains source URLs, original hashes and dimensions, comparison evidence,
converted file hashes and per-song missing/fallback outcomes. The approved
50-song handoff remains recoverable in its `seed/` records; it is a reference set,
not the production coverage definition. The current coverage receipt is in
`coverage.json`; full acquisition evidence is in `provenance.json`.

## Release and preview assembly

The owner `scripts.update_catalog prepare` and `refresh` workflows require all
reviewed images. Pass `--export-artwork-source PATH`, or let them use the verified
previous public release. Initial owner runs need an explicit store. Missing or
changed artwork fails preparation; the selected paths and hashes are retained in
attempt/readiness receipts for replay. See [catalog updates](CATALOG_UPDATES.md).
The lower-level planner and ordinary lab fixtures keep their opt-in behavior below.

Supply the reviewed source explicitly when preparing a release:

```python
plan = plan_public_release(
    accepted_browser,
    previous_public=retained_production,
    export_artwork_source=reviewed_export_input,
)
```

The planner reads the packaged index, verifies every referenced file in that
store, and merges only verified immutable media paths. Its ordinary 20,000-file
capacity guard remains mandatory. An over-capacity review artifact is not a
deployable release; paid-capacity review and deployment authorization remain
separate gates. No catalog payload or reference is rewritten for artwork.

Ordinary lab/test preparation does not copy this image corpus. A local demo may
explicitly copy only the reviewed paths it exercises:

```python
copy_export_artwork(reviewed_export_input, demo_output, paths=selected_media_paths)
```

Without an explicit source store, the release planner includes no larger image
bytes. The export loader prepares accepted thumbnails first, preserving local operation.
On such a site an achievement image of an indexed song keeps its thumbnail and the
dialog says the cover may not be at full size; creating the image again does not
change that until the larger images are supplied.
A production release claiming larger-art coverage must supply and validate the
complete store. Do not copy the full image store into source or every DevCache
snapshot, and do not infer coverage from a demo screenshot.

## Review bounds

The separate export inventory permits at most 2,048 assets, 4,096 regional
bindings, a 4 MiB index, 512 KiB per lossless WebP and 512 MiB total image bytes.
Dimensions must be greater than 128 and no more than 512 in either direction.
Ordinary thumbnail validation retains its existing 256 KiB bound. The acquisition
store has a separate 512 MiB total bound including metadata and evidence.

Acquisition uses public metadata and bounded image reads, records failures, never
upscales images, and does not infer identity from filenames or numerical IDs alone.
Current primary endpoints and the exact acquisition policy are retained with the
input receipts. Source image dimensions establish the available resolution; they
do not establish that every upstream file is an original unscaled master.

Song jackets belong to SEGA and their respective rights holders. Public access to
source images is provenance, not a grant of new ownership or a claim of licensing.
