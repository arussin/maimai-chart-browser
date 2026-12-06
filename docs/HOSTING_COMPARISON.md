# Comparing a host with a release

These owner tools answer one question: does a host serve a release the way the release
says, and the way production serves it today? They exist for the move from Cloudflare Pages
to a Worker with static assets, and work for any static host.

Nothing here deploys or changes an account. The fetch tool sends `GET` and `HEAD`, and an
empty `POST` to static addresses only, to record that the host refuses it. It follows no
redirect, and every request carries the client name
`Maimai-Verification/1 (hosting comparison)`, which the traffic policy leaves out of visit
counts. A case file is checked before the first request: no other method, no header beyond
`Accept-Encoding` and `Range`, and no `POST` to `/api/`, `/__…` or `/cdn-cgi/` can be sent.
A permalink slug entered by hand that is not in NFKC form would be accepted by the
ledger check and refused by the comparison fetcher, which stops the case file;
generated slugs cannot be non-NFKC.

## What is generated from the release

Everything comes from the release's own files, never from a hand-kept list.

- **Alternative page addresses** (`src/maimai_intelligence/hosting_addresses.py`). A static
  host serves each page at one address and redirects the other forms to it: `/x.html` and
  `/x/` for a flat page; `/dir`, `/dir/index.html`, `/dir/index` and `/dir/index/` for a
  folder page. Pages redirects them permanently (308). A Worker with static assets
  redirects them temporarily (307) unless something answers first. Two files that would
  claim one address, and a page in a language folder that is not a song or version page,
  are refused.
- **Redirect lines** for `_redirects`: one exact 308 line for each alternative form of a
  page outside the language folders (35 lines for the November 24 release). They are
  written into a release only on request (`--allow-redirects-change`, see
  [Owner publication](OWNER_PUBLICATION.md)), as a marked block at the top of
  `_redirects`. Later interface releases rewrite the block from their own file list;
  catalog releases carry it unchanged. **No release carries them yet**; see Limits for what
  they change on Pages.
- **Zone redirect rules** for the song and version pages, which are too many for one line
  each: four rules that answer 308 for `GET` and `HEAD` only, scoped to one hostname. They
  rely on two facts the release holds: a slug never contains a dot and is never `index`
  (`route_model.valid_permalink_slug` refuses it). The requests that add them to the zone,
  and the check of what the zone then holds, are in
  [The cutover's zone changes](HOSTING_CUTOVER.md).
- **Response headers**: what `_headers` gives each request path. Every matching rule
  applies in file order, and two rules setting one header send it twice, as production
  does. A rule written as a full address applies on that hostname only; `check` applies
  it when the host it is checking is that one. `X-Robots-Tag`, which a static host sends
  only when a rule says so, is expected to be absent wherever no rule gives it.
- **Comparison cases** (`scripts/hosting_cases.py`), in two sets:
  - `sweep`: every file, every page and every alternative form of every page, with the
    size, SHA-256 and headers the release determines. For a candidate that takes no
    visitors. About 74,000 cases for the November 24 release.
  - `sample`: a bounded selection per folder and per language and page kind, plus request
    variants: alternative forms with a query string, `HEAD` and `POST`; each `_redirects`
    line; missing addresses at each depth and, under each folder with a long cache
    lifetime, one for every file type that folder holds; `Accept-Encoding` variants;
    conditional and range requests; wrong case; doubled slashes; and the addresses around
    a language folder where a redirect rule could change today's answer. About 2,900
    cases, small enough to run against production.

The selection is repeatable: the seed defaults to the release's inventory hash, the same
value the release records as `inventory_sha256`. Where a folder has addresses that need
percent-encoding, one is always selected. A release with no page for some language and page
kind is refused.

## Commands

Run from the repository root with the project environment
(`tools\Use-DevelopmentEnvironment.ps1`) and `PYTHONPATH` set to `src` and the root. Write
outputs to a DevCache work folder, not into the source tree.

```powershell
# 1. Cases for one release. The folder is always hashed; --inventory adds a cross-check
#    against the release's recorded inventory.
python -m scripts.compare_hosting cases --public <release>\public `
  --inventory <release>\inventory.json.gz --output <work>\cases.json

# 2. Fetch. The rate is requests started per second, conditional second requests included.
node scripts/fetch_hosting_cases.mjs --base https://maimai.party `
  --cases <work>\cases.json --set sample --output <work>\production.jsonl --rate 4
node scripts/fetch_hosting_cases.mjs --base https://<version address> `
  --cases <work>\cases.json --set sweep --output <work>\candidate-sweep.jsonl `
  --rate 40 --concurrency 12

# 3a. One host against the release.
python -m scripts.compare_hosting check --cases <work>\cases.json `
  --rows <work>\candidate-sweep.jsonl --accepted <work>\accepted-candidate.json `
  --report <work>\candidate-sweep-report.json

# 3b. A candidate against production, on the same sample.
python -m scripts.compare_hosting pair --cases <work>\cases.json `
  --baseline <work>\production.jsonl --candidate <work>\candidate.jsonl `
  --accepted <work>\accepted-candidate.json --report <work>\pair-report.json

# The redirect lines and zone rules for a release.
python -m scripts.compare_hosting redirects --public <release>\public --host maimai.party
```

`check` and `pair` exit 0 only when no difference is left unexplained.

## What is compared

- **`check`** compares each answer with what the release determines: status, redirect
  target, the decoded body's SHA-256 and size, every header `_headers` gives that path,
  `Cache-Control: no-store` on a missing address, and that an offered `ETag` revalidates
  with 304. Cases the release cannot decide (a `POST`, a wrong-case address) carry no
  expectation; the report counts them as judged only in pairs.
- **`pair`** compares two hosts case by case: status, redirect target, decoded body, the
  facts a search engine reads from a page (title, language, canonical address, `og:url`,
  robots, the `hreflang` set; a repeated tag is reported, not hidden), transfer size, the
  conditional second answer, and **every response header**. Only what changes on every
  request is masked: the values of `date`, `cf-ray` and `age`, the timings in
  `server-timing`, the report address in `report-to`, and a cookie's value and expiry.
  Whether such a header is present, and a cookie's flags and path, still count.
- Bodies are decoded from gzip, deflate, brotli and zstd before hashing.
- The analytics tag that Pages inserts into pages is removed byte for byte before a page is
  hashed, and its presence is reported as its own difference (`pages-analytics-block`).
- A redirect is compared by where it leads. Whether `Location` is written as a path or a
  full address shows separately as `header:location`.

**Never acceptable**, in either mode, whatever an acceptance says: a case that was not
fetched, a failed request, a body in an encoding the tool cannot decode, a 5xx answer, and
a row whose method, path or request headers are not its case's.

**Refused outright**: an unknown or empty set; a fetch with no summary line, repeated or
out-of-place lines, or fewer rows than it counted; a fetch made from a different case file
(the fetch records the case file's SHA-256); a recorded inventory that differs from the
folder.

## Accepting a difference

A difference passes only through a written acceptance: a JSON list where every entry has
the exact `type`, the `host` it was written for, a `reason`, `accepted_by` and
`accepted_on`, and says which values it covers with at least one of `expected`, `actual`,
`expected_pattern`, `actual_pattern` (a regular expression that must match the whole value,
written as JSON) or, for sizes only, `within` (a fraction, at most 0.2). It may be narrowed
further with `group` and `name_pattern`.

```json
[
  {
    "type": "pages-analytics-block",
    "host": "https://maimai.party",
    "expected": 0,
    "actual": 1,
    "reason": "Pages inserts its analytics tag as it serves a page; the release file has none.",
    "accepted_by": "Adam",
    "accepted_on": "2026-12-01"
  }
]
```

An acceptance file is refused for any host but the one it names, so what was accepted on a
version address cannot pass on the production hostname. The report lists every difference
by type and group with counts and examples, how many each acceptance matched (one that
matched nothing is stale), and the coverage: cases asked, how many the release could judge,
rows fetched, errors, bodies hashed, encodings seen, and each run's request count and time
window so it can be subtracted from analytics.

## Limits

- **On Pages the redirect lines change one thing.** Pages already answers 308 for every one
  of those addresses by itself. Tried on November 29, 2026 on a stand-in site with one page
  of every shape, deployed with and without the generated lines and asked the same 846
  cases: every `GET` and `HEAD` answer was identical, header for header, and nothing
  looped. The one difference: a line in `_redirects` applies to every method, so a `POST`
  to an alternative address is redirected (308) where Pages alone refuses it (405). The
  release published on December 6, 2026 is the first to carry the lines.
- The lines assume `html_handling: "auto-trailing-slash"` on the Worker. With another
  setting some of them would redirect a page to itself.
- A Worker's version address cannot exercise zone rules, so there the song and version
  aliases answer 307. That takes an acceptance on a version address and must be zero on a
  hostname inside the zone.
- The zone rules redirect some addresses that have no page (a missing slug without its
  slash, `/en/songs/index.html`, a doubled slash before `index.html`). The sample asks each
  of them on both hosts so the differences are seen and accepted by name, not assumed.
- A `_headers` rule written for one hostname is checked by `check`, which knows the
  host. `pair` compares two hosts' answers as sent, so there a host rule shows as a
  difference between them, to be accepted by name. A hostname with a wildcard or a
  placeholder in such a rule is refused, because only the host's own matcher reads it.
- A preview or version address adds its own `X-Robots-Tag: noindex`, so a check
  against one reports it on every page until that is accepted for that address. On a
  Worker's version address it also replaces a stricter value from `_headers`
  (`noindex, nofollow` on the support pages). A Pages preview adds it to 200 answers only,
  so a `pair` of a preview with a version address reports it on every redirect, 304 and
  404.
- **On a 304 the two hosts send different headers.** A Worker repeats `ETag`,
  `Content-Type` and its default `Cache-Control` on a 304. Pages leaves each of them out
  unless `_headers` sets it. `pair` reports these as `revalidation-header:*`. Seen on
  November 29 and again on December 5, 2026; nothing a browser acts on.
- **A version address offers `zstd`.** Asked with a browser's `Accept-Encoding`, it answers
  `zstd` where Pages answers `br`, and small files are 5 to 8% larger on the wire
  (December 5, 2026: the home page 23,725 against 22,439 bytes). A hostname inside the zone
  did not offer `zstd` when measured, so compare transfer sizes with `Accept-Encoding: br`
  or on the production hostname, not from a browser-style request to a version address.
- A `pages.dev` preview sends no `cf-cache-status` at all, so a `pair` against one reports
  `[] -> ["HIT"]` on every answer the Worker serves.
- **Two first requests for one missing file can differ.** The sample asks a missing
  address with `GET` and `HEAD` at once. On production (Pages inside the zone, December 6,
  2026) three such addresses with a cacheable extension answered one of the two with
  `Cache-Control: max-age=14400` and `cf-cache-status: MISS`, and the other with
  `no-store`. Asked one after another, and for a new address three times, every answer
  was `no-store`. Read such a difference again before judging it, and look for it on the
  Worker inside the zone, where a cached 404 for a hashed file would matter.
- The reserved slug `index` is enforced where releases are built (Python). The browser's
  own route parser still accepts it; that changes with the next rebuilt browser assets.
- The fetch tool speaks HTTP/1.1 from one location.
- The sample shows how each kind of address behaves; only the sweep proves every file.
