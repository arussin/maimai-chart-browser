// The fetch tool records what a host really sent: every header, the decoded body's hash,
// and the request count. A local server stands in for the host; nothing leaves this computer.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import http from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import zlib from 'node:zlib';

import { AUTOMATION_EXACT, AUTOMATION_PATTERNS } from '../community-badge/traffic-policy.mjs';
import { ACCEPT_ENCODING, SCHEMA, USER_AGENT, fetchCase, pageFacts, parseBase, run, validateCases, withoutPagesAnalytics } from './fetch_hosting_cases.mjs';

const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');
const TAG = `<!-- Cloudflare Pages Analytics --><script defer src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{"token": "0123456789abcdef0123456789abcdef"}'></script><!-- Cloudflare Pages Analytics -->`;
const PAGE = '<!doctype html><html data-lang="xx" lang="ja"><head><title> 曲 | maimai.party </title>'
  + '<!-- <link rel="canonical" href="https://maimai.party/commented/"> -->'
  + '<link rel="canonical" href="https://maimai.party/ja/songs/a/">'
  + '<meta property="og:url" content="https://maimai.party/ja/songs/a/">'
  + '<link rel="alternate" hreflang="ko" href="https://maimai.party/ko/songs/a/">'
  + '<link rel="alternate" hreflang="en" href="https://maimai.party/en/songs/a/">'
  + '</head><body>曲</body></html>';
const DATA = Buffer.from(JSON.stringify({ chart: 'x'.repeat(4000) }));
const one = (name, path, extra = {}) => ({ name, group: 'variant', method: 'GET', path, sets: ['sample'], ...extra });

function host(seen) {
  return http.createServer((request, response) => {
    seen.push({ method: request.method, url: request.url, headers: request.headers });
    const offered = String(request.headers['accept-encoding'] || '');
    if (request.url === '/data.json') {
      response.setHeader('ETag', '"data-1"');
      if (request.headers['if-none-match'] === '"data-1"') { response.writeHead(304, { 'Cache-Control': 'no-cache' }).end(); return; }
      response.setHeader('Content-Type', 'application/json');
      response.setHeader('Vary', 'accept-encoding');
      if (request.method === 'HEAD') { response.setHeader('Content-Encoding', 'br'); response.writeHead(200).end(); return; }
      if (offered === 'identity') { response.end(DATA); return; }
      if (offered === 'gzip') { response.setHeader('Content-Encoding', 'gzip'); response.end(zlib.gzipSync(DATA)); return; }
      if (offered === 'deflate') { response.setHeader('Content-Encoding', 'deflate'); response.end(zlib.deflateSync(DATA)); return; }
      if (offered === 'zstd' && zlib.zstdCompressSync) { response.setHeader('Content-Encoding', 'zstd'); response.end(zlib.zstdCompressSync(DATA)); return; }
      response.setHeader('Content-Encoding', ' BR ');
      response.end(zlib.brotliCompressSync(DATA));
      return;
    }
    if (request.url === '/ja/songs/a/') {
      response.setHeader('Content-Type', 'text/html; charset=utf-8');
      response.setHeader('Content-Encoding', 'gzip');
      response.end(zlib.gzipSync(Buffer.from(PAGE.replace('</body>', `${TAG}</body>`))));
      return;
    }
    if (request.url === '/ja/songs/a?x=1') { response.writeHead(308, { Location: '/ja/songs/a/?x=1' }).end(); return; }
    if (request.url === '/twice') { response.writeHead(200, [['Set-Cookie', 'a=1'], ['Set-Cookie', 'b=2'], ['X-Test', 'one']]).end('ok'); return; }
    if (request.url === '/odd') { response.writeHead(200, { 'Content-Encoding': 'snappy' }).end('raw'); return; }
    if (request.url === '/broken') { response.writeHead(200, { 'Content-Encoding': 'gzip' }).end('not gzip'); return; }
    if (request.method === 'POST') { response.writeHead(405).end(); return; }
    response.writeHead(404, { 'Cache-Control': 'no-store', 'Content-Type': 'text/html' }).end('<title>Page not found</title>');
  });
}

test('rows record headers, decoded bodies, page facts, revalidation and the request count', async () => {
  const seen = [];
  const server = host(seen);
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const folder = await mkdtemp(join(tmpdir(), 'hosting-fetch-'));
  try {
    const cases = [
      one('br', '/data.json'),
      one('gzip', '/data.json', { headers: { 'Accept-Encoding': 'gzip' } }),
      one('deflate', '/data.json', { headers: { 'accept-encoding': 'deflate' } }),
      one('identity', '/data.json', { headers: { 'Accept-Encoding': 'identity' } }),
      one('head', '/data.json', { method: 'HEAD' }),
      one('conditional', '/data.json', { conditional: true }),
      one('page', '/ja/songs/a/', { conditional: true, sets: ['sample', 'sweep'] }),
      one('redirect', '/ja/songs/a?x=1'),
      one('twice', '/twice'),
      one('odd', '/odd'),
      one('broken', '/broken'),
      one('post', '/data.txt', { method: 'POST' }),
      one('missing', '/zz-missing'),
      one('sweep-only', '/never', { sets: ['sweep'] }),
    ];
    if (zlib.zstdCompressSync) cases.push(one('zstd', '/data.json', { headers: { 'Accept-Encoding': 'zstd' } }));
    const output = join(folder, 'rows.jsonl');
    const base = `http://127.0.0.1:${server.address().port}`;
    const summary = await run({ base, cases, casesSha256: 'digest', set: 'sample', output, rate: 500, concurrency: 3 });
    const lines = (await readFile(output, 'utf8')).trim().split('\n').map((line) => JSON.parse(line));
    const [meta] = lines;
    const rows = Object.fromEntries(lines.filter((line) => line.kind === 'row').map((row) => [row.name, row]));
    const header = (row, name) => row.headers.filter(([key]) => key === name).map(([, value]) => value);

    assert.deepEqual(
      { kind: meta.kind, schema: meta.schema, base: meta.base, set: meta.set, cases: meta.cases, limited: meta.limited, cases_sha256: meta.cases_sha256, user_agent: meta.user_agent },
      { kind: 'meta', schema: SCHEMA, base, set: 'sample', cases: cases.length - 1, limited: false, cases_sha256: 'digest', user_agent: USER_AGENT },
    );
    assert.equal(lines.at(-1).kind, 'summary');
    assert.equal(rows['sweep-only'], undefined);
    assert.ok(seen.every((request) => request.headers['user-agent'] === USER_AGENT));
    assert.equal(seen.find((request) => request.url === '/twice').headers['accept-encoding'], ACCEPT_ENCODING);
    assert.equal(ACCEPT_ENCODING.includes('zstd'), Boolean(zlib.createZstdDecompress));

    for (const name of ['br', 'gzip', 'deflate', 'identity', ...(zlib.zstdCompressSync ? ['zstd'] : [])]) {
      assert.equal(rows[name].sha256, sha(DATA), name);
      assert.equal(rows[name].bytes, DATA.length, name);
      assert.equal(rows[name].decoded, true, name);
      assert.equal(rows[name].encoding, name === 'identity' ? null : name, name);
    }
    assert.deepEqual(rows.gzip.request_headers, { 'Accept-Encoding': 'gzip' });
    assert.deepEqual(rows.br.request_headers, {});
    assert.ok(rows.br.bytes_wire < DATA.length);
    assert.equal(rows.identity.bytes_wire, DATA.length);
    assert.deepEqual(header(rows.br, 'vary'), ['accept-encoding']);
    assert.deepEqual([rows.head.status, rows.head.bytes, rows.head.encoding, rows.head.error], [200, 0, 'br', undefined]);
    // The second, conditional answer is kept whole: status, headers and body.
    assert.deepEqual([rows.conditional.revalidation.status, rows.conditional.revalidation.bytes, rows.conditional.requests], [304, 0, 2]);
    assert.deepEqual(header(rows.conditional.revalidation, 'cache-control'), ['no-cache']);

    assert.equal(rows.page.html.pages_analytics_blocks, 1);
    assert.equal(rows.page.html.sha256_plain, sha(Buffer.from(PAGE)));
    assert.equal(rows.page.html.bytes_plain, Buffer.byteLength(PAGE));
    assert.notEqual(rows.page.sha256, rows.page.html.sha256_plain);
    assert.deepEqual(
      { title: rows.page.html.title, lang: rows.page.html.lang, canonical: rows.page.html.canonical, og_url: rows.page.html.og_url, robots: rows.page.html.robots, hreflang: rows.page.html.hreflang },
      { title: '曲 | maimai.party', lang: 'ja', canonical: 'https://maimai.party/ja/songs/a/', og_url: 'https://maimai.party/ja/songs/a/', robots: null, hreflang: ['en https://maimai.party/en/songs/a/', 'ko https://maimai.party/ko/songs/a/'] },
    );
    assert.deepEqual(rows.page.revalidation, { skipped: 'no etag' });

    assert.deepEqual([rows.redirect.status, header(rows.redirect, 'location')], [308, ['/ja/songs/a/?x=1']]);
    assert.deepEqual(header(rows.twice, 'set-cookie'), ['a=1', 'b=2']);
    assert.deepEqual([rows.odd.decoded, rows.odd.encoding, rows.odd.sha256], [false, 'snappy', sha('raw')]);
    assert.match(rows.broken.error, /Z_DATA_ERROR|incorrect header/);
    assert.deepEqual([rows.post.status, seen.find((request) => request.method === 'POST').headers['content-length']], [405, '0']);
    assert.deepEqual([rows.missing.status, header(rows.missing, 'cache-control'), rows.missing.html.title], [404, ['no-store'], 'Page not found']);
    assert.equal(summary.cases, cases.length - 1);
    assert.equal(summary.requests, cases.length - 1 + 1);
    assert.equal(summary.errors, 1);
    assert.deepEqual(Object.keys(rows.br).sort(), ['bytes', 'bytes_wire', 'decoded', 'encoding', 'group', 'headers', 'kind', 'method', 'ms', 'name', 'path', 'request_headers', 'requests', 'sha256', 'status']);

    // A set that selects nothing is an error, not an empty success.
    await assert.rejects(run({ base, cases, set: 'smple', output, rate: 500 }), /No case belongs to the set/);
    const limited = await run({ base, cases, set: 'sample', output, rate: 500, limit: 2 });
    assert.equal(limited.cases, 2);

    // Every request waits for the shared gate, the conditional second request included.
    let waits = 0;
    const gated = await fetchCase(new URL(base), cases[5], undefined, async () => { waits += 1; });
    assert.deepEqual([waits, gated.requests, gated.revalidation.status], [2, 2, 304]);
  } finally {
    await new Promise((resolve) => server.close(resolve));
    await rm(folder, { recursive: true, force: true });
  }
});

test('a case file cannot make the tool send anything but its own probes', () => {
  const good = one('ok', '/en/songs/a//index.html');
  validateCases([good, one('post', '/media/zz-missing.webp', { method: 'POST' }), one('range', '/a', { headers: { Range: 'bytes=0-99' } })]);
  const refused = [
    [[], /no cases/],
    [[good, good], /repeated name/],
    [[one('', '/a')], /repeated name/],
    [[one('delete', '/a', { method: 'DELETE' })], /Method not allowed/],
    [[one('put', '/a', { method: 'PUT' })], /Method not allowed/],
    [[{ ...good, method: undefined }], /Method not allowed/],
    [[one('service', '/api/support/checkout', { method: 'POST' })], /service address/],
    [[one('usage', '/__usage', { method: 'POST' })], /service address/],
    [[one('edge', '/cdn-cgi/rum', { method: 'POST' })], /service address/],
    [[one('absolute', 'https://other.example/a')], /plain request path/],
    [[one('other-host', '//other.example/a')], /plain request path/],
    [[one('unescaped', '/曲')], /plain request path/],
    [[one('space', '/a b')], /plain request path/],
    [[one('agent', '/a', { headers: { 'User-Agent': 'Mozilla/5.0' } })], /Header not allowed/],
    [[one('host', '/a', { headers: { Host: 'other.example' } })], /Header not allowed/],
    [[one('cookie', '/a', { headers: { Cookie: 'a=1' } })], /Header not allowed/],
    [[one('split', '/a', { headers: { Range: 'bytes=0-1\r\nX-A: b' } })], /Header not allowed/],
    [[{ ...good, sets: undefined }], /No sets/],
  ];
  for (const [cases, message] of refused) assert.throws(() => validateCases(cases), message);
  // GET to a service address is still a read and stays allowed.
  validateCases([one('read', '/api/community-badge.svg')]);
});

test('the client name is one the traffic policy leaves out of visit counts', () => {
  // SQL LIKE as the analytics filter applies it: % matches any run of characters.
  const like = (pattern) => new RegExp(`^${pattern.split('%').map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('.*')}$`);
  assert.ok(AUTOMATION_PATTERNS.some((pattern) => like(pattern).test(USER_AGENT)) || AUTOMATION_EXACT.includes(USER_AGENT));
  assert.ok(!AUTOMATION_PATTERNS.some((pattern) => like(pattern).test('Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0 Safari/537.36')));
});

test('POST service spellings and ambiguous paths are refused at every decoding layer', () => {
  for (const path of [
    '/%61pi/x', '/a/../api/x', '//api', '/API/', '/%2e%2e/api',
    '/cdn-cgi%2fx', '/%5f%5fusage', '/%2561pi/x', '/%255f%255fusage',
    '/%252fapi', '/a\\..\\api', '/%5capi', '/a/%252e%252e/api',
    '/a//API/x/../../../api', '/api?x=1', '/CDN-CGI', '/%41PI/x',
    '/static%2ffile', '/static%255cfile', '/static/../file', '/static/./file',
    '/static/%2e/file', '/static/%00file', '/static/%250afile', '/static/%7ffile',
    '/static/%C2%85file', '/static/%', '/static/%GG', '/static/%C0%AF',
    '/api;x', '/api;x/support/checkout', '/api;x/y', '/cdn-cgi;x/rum', '/cdn-cgi;x/y',
    '/api.', '/api./x', '/api./y', '/cdn-cgi.', '/a/..;x/api',
    '/api%3bx', '/api%2e', '/a/..%3bx/api', '/static;parameter',
    '/%EF%BD%81pi/x', '/%EF%BD%81pi', '/%EF%BC%8E%EF%BC%8E/api',
    '/%EF%BC%8Fapi', '/%EF%BC%BF%EF%BC%BFusage', '/%EF%BD%81sset',
    '/%20api', '/api%20', '/%C2%A0api', '/a/%20file', '/a/file%20',
    '/a/.file', '/a/file.', '/a/%2efile', '/a/file%2e',
    '/#/api', '/%23/api', '/api#x', '/api%23x', '/api%3fx',
    '/?/api', '/static?/api', '/static?x=1', '/static%3fx=1',
    '/static/%2523/api', '/static%253Fx=1', '/static%253bparameter',
    '/static/%C0%80', '/static/%E0%80%AF', '/static/%ED%A0%80', '/%25',
  ]) {
    // Also exercise encoded punctuation and a further proxy decoding layer.
    const encoded = path.replace(/[;.]/g, (character) => character === ';' ? '%3B' : '%2E');
    for (const spelling of new Set([path, encoded, encoded.replaceAll('%', '%25')])) {
      assert.throws(() => validateCases([one('post', spelling, { method: 'POST' })]),
        /service address|POST path|plain request path/, spelling);
    }
  }
  for (const path of ['/media/a.webp', '/en/songs/%E6%9B%B2/', '/%256dedia/a.webp', '/a//b']) {
    validateCases([one('post', path, { method: 'POST' })]);
  }
});

test('POST allows only the exact top-level .well-known folder at every decoding layer', () => {
  for (const path of [
    '/.well-known/security.txt', '/.well-known/a/x', '/.well-known//x',
    '/.well-known/api', '/.well-known/cdn-cgi/rum', '/.well-known/__usage',
    '/%2Ewell-known/x', '/%252ewell-known/x', '/%2Ewell%2Dknown/x',
    '/.well-known/%E6%9B%B2',
  ]) {
    assert.doesNotThrow(() => validateCases([one('post', path, { method: 'POST' })]), path);
  }
  for (const path of [
    '/.', '/..', '/.well-known', '/.well-known/', '/.well-known//',
    '/a/.well-known/x', '/.well-known/.well-known/x',
    '/.Well-known/x', '/.WELL-KNOWN/x', '/.well-known./x', '/.well-known /x',
    '/..well-known/x', '/.other/x', '/well-known./x', '/ well-known/x',
    '/.well-known/.', '/.well-known/..', '/.well-known/../api',
    '/.well-known/.file', '/.well-known/file.', '/.well-known/ file', '/.well-known/file ',
    '/.well-known%2e/x', '/.well-known/%2efile',
    '/%EF%BC%8Ewell-known/x', '/.well-known/%EF%BC%8E/x',
    '/.well-known/%EF%BC%8E%EF%BC%8E/api', '/.well-known/%EF%BD%81',
    '/.well-known/%C2%A0x', '/.well-known/x%C2%A0',
  ]) {
    const encoded = path.replace(/[. ]/g, (character) => character === '.' ? '%2E' : '%20');
    for (const spelling of new Set([path, encoded, encoded.replaceAll('%', '%25')])) {
      assert.throws(() => validateCases([one('post', spelling, { method: 'POST' })]),
        /POST path|plain request path/, spelling);
    }
  }
  // A leading dot must already form the exact exception at this decoding layer.
  assert.throws(() => validateCases([one('post', '/.well%2Dknown/x', { method: 'POST' })]), /POST path/);
});

test('every method refuses raw fragments while read queries remain allowed', () => {
  for (const method of ['GET', 'HEAD', 'POST']) {
    for (const path of ['/#/api', '/static#fragment', '/static#']) {
      assert.throws(() => validateCases([one('fragment', path, { method })]), /plain request path/);
    }
  }
  for (const method of ['GET', 'HEAD']) {
    validateCases([one('query', '/static?x=1', { method })]);
  }
});

test('unapproved Pages blocks remain body differences, including attribute bypasses', () => {
  for (const tag of [
    TAG.replace(' defer ', ' defer onload="alert(1)" '),
    TAG.replace(' defer ', ' defer extra '),
    TAG.replace(' defer ', ' defer="" '),
    TAG.replace(' defer ', ' '),
    TAG.replace(' defer ', ' defer SRC="https://evil.example/a.js" '),
    TAG.replace(' defer ', ' defer SRC="https://static.cloudflareinsights.com/beacon.min.js" '),
    TAG.replace(' defer ', ' defer\u00a0'),
    TAG.replace(' defer ', ' defer\x00'),
    TAG.replace("src='https://static.cloudflareinsights.com/beacon.min.js'",
      `src="https://evil.example/a.js" data-x="src='https://static.cloudflareinsights.com/beacon.min.js'"`),
    TAG.replace('beacon.min.js', 'beacon.min.js?changed'),
    TAG.replace('"token": ', '"extra": true, "token": '),
    TAG.replace('"token": ', '"token": "0123456789abcdef0123456789abcdef", "token": '),
    TAG.replace('0123456789abcdef0123456789abcdef', 'invalid'),
    TAG.replace('<script ', '<script-x '),
    TAG.replace('</script>', 'alert(1)</script>'),
  ]) {
    const bytes = Buffer.from(PAGE + tag);
    const plain = withoutPagesAnalytics(bytes);
    assert.deepEqual(plain, { blocks: 0, bytes }, tag);
    assert.notEqual(sha(plain.bytes), sha(Buffer.from(PAGE)), tag);
  }
  const reordered = TAG.replace(/<script.*?<\/script>/,
    `<script data-cf-beacon='{"to\\u006ben":"0123456789abcdef0123456789abcdef"}' src="https://static.cloudflareinsights.com/beacon.min.js" defer ></script>`);
  const original = Buffer.concat([Buffer.from([0xff]), Buffer.from(PAGE)]);
  assert.deepEqual(withoutPagesAnalytics(Buffer.concat([original, Buffer.from(reordered)])),
    { blocks: 1, bytes: original });
});

test('the base must be a bare https origin, or this computer', () => {
  assert.equal(parseBase('https://example.com').origin, 'https://example.com');
  assert.equal(parseBase('http://127.0.0.1:8000/').port, '8000');
  for (const value of ['http://example.com', 'https://example.com/path', 'https://example.com/?x=1', 'https://user:secret@example.com', 'ftp://example.com']) {
    assert.throws(() => parseBase(value), /base must be/, value);
  }
});

test('the analytics tag is removed byte for byte and page facts read exact, visible tags', () => {
  const original = Buffer.from(PAGE);
  const tagged = Buffer.from(PAGE.replace('</body>', `${TAG}</body>`));
  assert.deepEqual(withoutPagesAnalytics(tagged), { blocks: 1, bytes: original });
  assert.equal(withoutPagesAnalytics(original).bytes, original);
  assert.equal(withoutPagesAnalytics(original).blocks, 0);
  assert.deepEqual(pageFacts('plain text'), { title: null, lang: null, canonical: null, og_url: null, robots: null, hreflang: [] });
  assert.equal(pageFacts('<meta name="robots" content="noindex">').robots, 'noindex');
  assert.equal(pageFacts('<html data-lang="xx">').lang, null);
  // A second tag is reported, not hidden behind the first.
  const doubled = '<link rel="canonical" href="/a"><link rel="canonical" href="/b"><meta name="robots" content="index"><meta name="robots" content="noindex">';
  assert.deepEqual([pageFacts(doubled).canonical, pageFacts(doubled).robots], [['/a', '/b'], ['index', 'noindex']]);
});

// Pins existing comparison behavior; no fetcher change is required.
test('a build-time tag survives comparison and an extra Pages insertion is counted', () => {
  const buildTag = `<script defer src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{"token": "${'0'.repeat(32)}"}'></script>`;
  const original = Buffer.from(PAGE.replace('</body>', `${buildTag}</body>`));
  assert.deepEqual(withoutPagesAnalytics(original), { blocks: 0, bytes: original });
  const doubled = Buffer.from(original.toString().replace('</body>', `${TAG}</body>`));
  assert.deepEqual(withoutPagesAnalytics(doubled), { blocks: 1, bytes: original });
});
