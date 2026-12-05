# Offline-tested pilot inspection tools

Owner-run commands (these commands make network requests; fixture tests do not):

```text
node scripts/check_pilot_delivery.mjs C:\DevCache\RETAINED_PACKAGE DEPLOYMENT_UUID
node scripts/check_pilot_delivery.mjs C:\DevCache\RETAINED_PACKAGE --origin https://maimai.party
node scripts/check_pilot_delivery.mjs C:\DevCache\RETAINED_PACKAGE --origin https://staging.maimai.party
```

The legacy UUID form still selects its eight-character Pages preview and
production. Repeat `--origin` to compare more than one host. Explicit origins
must be bare HTTPS production, staging, or a subdomain of
`maimai-party.pages.dev`, without credentials, ports, paths, queries or fragments.
There are no cookie, header, token or login options. Delivery requests omit
credentials and referrers and refuse redirects, including an Access login
redirect. Staging is protected by Access: adding its hostname does not confer
access, and these tools do not automate sign-in or import an owner's session.

`profile_pilot_browser.mjs` keeps its `PILOT_PROFILE_URL`,
`PILOT_PROFILE_OUTPUT` and fresh browser-context interface. Its hostname
allowlist is production, staging, `*.maimai-party.pages.dev`, and `127.0.0.1`;
embedded URL credentials are refused. Its analytics and account/proxy blocking
is unchanged. No test launches it or points a browser/request at staging.

For HTML only, the delivery comparator strips exactly two forms:

- The existing Pages form: exact `<!-- Cloudflare Pages Analytics -->` comments
  around one empty, lowercase `script` element whose `src` is exactly
  `https://static.cloudflareinsights.com/beacon.min.js`, single or double quoted.
  As before, other attributes and their order inside that Pages script are
  ignored; the markers, source, empty body and closing tag must match. This is
  comparison normalization, not validation of the injected script's attributes.
- The exact `web_analytics.beacon_tag` build output: a lowercase empty script,
  attributes in order `defer`, single-quoted `src` with that same URL, then
  single-quoted `data-cf-beacon` containing `{"token": "..."}` with exactly that
  spacing and a 32-character lowercase hexadecimal value. No additional
  attributes, whitespace or script body is accepted in this form.

Stripping removes only the matched bytes, never nearby whitespace. Non-HTML
files are compared unchanged. Both response and retained HTML are normalized;
the retained original must first match `public-inventory.json`. More than one
recognized block fails. If the retained page contains a recognized tag, the
response must have that identical tag: a missing or changed token does not pass.
Every other byte difference fails, including malformed/unrecognized tags.
Invalid UTF-8 is preserved for comparison instead of being silently replaced.
The receipt records normalized hashes, original inventory hash, retained-byte
verification, excluded block count and form; it does not record tag values.

The pilot's existing response-status, cache and security-header checks still
apply. This is a bounded pilot check, not the full production/staging comparison,
browser acceptance or deployment-convergence evidence.

Run `node --test scripts/pilot_inspection.test.mjs` for pure fixture tests.
`tests/test_pilot_inspection.py` includes them in the Python suite when Node is
available; browser CI runs them explicitly as well. Neither test starts a
server or sends a request.
