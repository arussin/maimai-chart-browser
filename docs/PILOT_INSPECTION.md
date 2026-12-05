# Offline-tested pilot inspection tools

Owner-run commands (these commands make network requests; fixture tests do not):

```text
node scripts/check_pilot_delivery.mjs C:\DevCache\RETAINED_PACKAGE DEPLOYMENT_UUID
node scripts/check_pilot_delivery.mjs C:\DevCache\RETAINED_PACKAGE --origin https://maimai.party
node scripts/check_pilot_delivery.mjs C:\DevCache\RETAINED_PACKAGE --origin https://staging.maimai.party
```

The legacy UUID form still selects its eight-character Pages preview and
production. Repeat `--origin` to compare more than one host. Explicit origins
must be bare HTTPS production, staging, or a single ASCII DNS label under
`maimai-party.pages.dev`, without credentials, ports, paths, queries or fragments.
The preview label is 1–63 lowercase letters, digits or hyphens, starting and
ending with a letter or digit; `xn--` punycode labels are refused, including
Unicode hostnames the URL parser converts to that form. The legacy UUID requires
lowercase hexadecimal groups of exactly 8-4-4-4-12 characters.
There are no cookie, header, token or login options. Delivery requests omit
credentials and referrers and refuse redirects, including an Access login
redirect. Staging is protected by Access: adding its hostname does not confer
access, and these tools do not automate sign-in or import an owner's session.

`profile_pilot_browser.mjs` keeps its `PILOT_PROFILE_URL`,
`PILOT_PROFILE_OUTPUT` and fresh browser-context interface. Its hostname
allowlist is production, staging, the same single-label Pages previews, and
`127.0.0.1`. Remote URLs require HTTPS and an empty parsed port (the URL parser
normalizes HTTPS's default port); loopback permits HTTP or HTTPS with any port.
Embedded URL credentials are refused. Its analytics and account/proxy blocking
is unchanged. No test launches it or points a browser/request at staging.

For HTML only, the comparator removes a validated Pages comment-wrapped block
from the response only. It requires exact `<!-- Cloudflare Pages Analytics -->`
markers around one lowercase `<script` followed by ASCII HTML whitespace, an
empty body and the exact `</script>` closing tag. Attribute syntax must be ASCII,
whitespace-separated and completely parsed, with matched single or double
quotes on values and no duplicate names. Attribute names are matched without
regard to ASCII case, including when rejecting duplicates. Attribute order may
vary, but the set must match `web_analytics.approved_attributes`: exactly bare
`defer`, `src` equal to `https://static.cloudflareinsights.com/beacon.min.js`, and
`data-cf-beacon` containing a JSON object with only one `token` string of exactly
32 lowercase hexadecimal characters. Duplicate JSON keys, extra attributes,
event handlers, nonempty bodies, malformed quotes and `<script-x` fail recognition.
JSON spacing and valid JSON string escapes are accepted; HTML entity spellings
are not decoded by this helper. Unrecognized blocks remain in the response bytes.

The position of an approved Pages block is not checked: it can be removed at any
byte offset, not just immediately before `</body>`. This project has not established
where Pages inserts it on every page. Use the full hosting comparison for that
assessment; this helper's byte match does not establish safe HTML placement.

The retained file is never normalized and must match `public-inventory.json`.
A build-time tag is counted only in the exact `web_analytics.beacon_tag` form:
attributes in order `defer`, single-quoted `src`, then single-quoted
`data-cf-beacon='{"token": "..."}'` with that exact spacing and a lowercase
32-hex token. More than one retained build-time tag fails. Build-time tags are
never stripped from either side: missing, changed, moved or unexpectedly added
tags fail byte comparison. One Pages block is allowed only when the retained
file has no build-time tag; a Pages block beside a retained build-time tag is
the forbidden two-tag state. Two Pages blocks always fail.

Removal strips only matched bytes, never nearby whitespace. The remaining
response bytes must equal the retained file exactly. Non-HTML files are compared
unchanged. Every other byte difference fails, including malformed/unrecognized tags.
Invalid UTF-8 is preserved for comparison instead of being silently replaced.
The receipt records the response hash after Pages removal, retained hash,
original inventory hash, retained-byte verification, excluded Pages block count
and form, and whether the retained file has a build-time tag. It never records
the tag or token.

The pilot's existing response-status, cache and security-header checks still
apply. This is a bounded pilot check, not the full production/staging comparison,
browser acceptance or deployment-convergence evidence.

Run `node --test scripts/pilot_inspection.test.mjs` for pure fixture tests.
`tests/test_pilot_inspection.py` includes them in the Python suite when Node is
available; browser CI runs them explicitly as well. Neither test starts a
server or sends a request.
