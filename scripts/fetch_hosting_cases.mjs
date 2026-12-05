#!/usr/bin/env node
// Request comparison cases against one host and record exactly what came back.
//
// Owner tool. It sends GET and HEAD, and an empty POST to static addresses only, to record
// that the host refuses it. Redirects are not followed, and every request carries a client
// name that the traffic policy leaves out of visit counts. The case file is checked before
// the first request, so no other method, header or service address can be sent.
//
//   node scripts/fetch_hosting_cases.mjs --base https://host --cases cases.json \
//     --set sample --output rows.jsonl [--rate 4] [--concurrency 4] [--limit N]
//
// The output is JSON Lines: one "meta" line, one "row" line per case, one "summary" line
// with the request count and time window so the probe can be subtracted from analytics.
import { createHash } from 'node:crypto';
import { createWriteStream } from 'node:fs';
import { readFile } from 'node:fs/promises';
import http from 'node:http';
import https from 'node:https';
import { resolve } from 'node:path';
import { Transform, Writable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { fileURLToPath } from 'node:url';
import zlib from 'node:zlib';
import { withoutInspectionAnalytics } from './pilot_inspection.mjs';

export const SCHEMA = 'maimai-hosting-rows/1';
export const USER_AGENT = 'Maimai-Verification/1 (hosting comparison)';
// What a current browser offers, so the encoding a visitor would get is the one recorded.
// zstd is offered only where this Node can decode it.
export const ACCEPT_ENCODING = zlib.createZstdDecompress ? 'gzip, deflate, br, zstd' : 'gzip, deflate, br';
const KEEP_HTML_BYTES = 8 * 1024 * 1024;

const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex');

// null: nothing to decode. undefined: an encoding this tool cannot decode.
function decoderFor(encoding) {
  if (!encoding || encoding === 'identity') return null;
  if (encoding === 'gzip' || encoding === 'x-gzip') return zlib.createGunzip();
  if (encoding === 'deflate') return zlib.createInflate();
  if (encoding === 'br') return zlib.createBrotliDecompress();
  if (encoding === 'zstd' && zlib.createZstdDecompress) return zlib.createZstdDecompress();
  return undefined;
}

// An attribute by its exact name: `lang` must not be found inside `data-lang`.
const attribute = (tag, name) => {
  const found = new RegExp(`(?:^|[\\s"'])${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i').exec(tag || '');
  return found ? (found[1] ?? found[2] ?? found[3]) : null;
};

// One value as itself, none as null, and several as the list they are: a second
// canonical or robots tag changes what a search engine reads, so it must not be hidden.
const single = (values) => (values.length > 1 ? values : values[0] ?? null);

// The facts a search engine reads from a page, for a side-by-side comparison.
export function pageFacts(html) {
  const text = html.replace(/<!--[\s\S]*?-->/g, '');
  const tags = (pattern) => text.match(pattern) || [];
  const named = (pattern, key, wanted, value) => tags(pattern)
    .filter((tag) => (attribute(tag, key) || '').toLowerCase() === wanted)
    .map((tag) => attribute(tag, value));
  return {
    title: single([...text.matchAll(/<title[^>]*>([\s\S]*?)<\/title>/gi)].map((found) => found[1].trim())),
    lang: single(tags(/<html\b[^>]*>/gi).map((tag) => attribute(tag, 'lang'))),
    canonical: single(named(/<link\b[^>]*>/gi, 'rel', 'canonical', 'href')),
    og_url: single(named(/<meta\b[^>]*>/gi, 'property', 'og:url', 'content')),
    robots: single(named(/<meta\b[^>]*>/gi, 'name', 'robots', 'content')),
    hreflang: tags(/<link\b[^>]*>/gi)
      .filter((tag) => (attribute(tag, 'rel') || '').toLowerCase() === 'alternate' && attribute(tag, 'hreflang'))
      .map((tag) => `${attribute(tag, 'hreflang')} ${attribute(tag, 'href')}`)
      .sort(),
  };
}

// Pages inserts its analytics tag into pages as it serves them. Removing it byte for byte
// lets the rest of the page be compared with the release file.
export function withoutPagesAnalytics(bytes) {
  const plain = withoutInspectionAnalytics(bytes);
  return { blocks: plain.pagesBlocks, bytes: plain.pagesBlocks ? plain.bytes : bytes };
}

function requestOnce(base, target, method, headers, agent) {
  return new Promise((resolve, reject) => {
    const client = base.protocol === 'https:' ? https : http;
    const started = performance.now();
    const request = client.request({
      protocol: base.protocol, hostname: base.hostname, port: base.port || undefined,
      method, path: target, headers, agent, timeout: 90000,
    }, (response) => {
      readBody(response, method).then(
        (body) => resolve({
          status: response.statusCode,
          headers: pairs(response.rawHeaders),
          ms: Math.round(performance.now() - started),
          ...body,
        }),
        reject,
      );
    });
    request.on('timeout', () => request.destroy(new Error('timeout')));
    request.on('error', reject);
    request.end();
  });
}

function pairs(raw) {
  const rows = [];
  for (let index = 0; index < raw.length; index += 2) rows.push([raw[index].toLowerCase(), raw[index + 1]]);
  return rows;
}

async function readBody(response, method) {
  const encoding = String(response.headers['content-encoding'] || '').trim().toLowerCase();
  // These answers name an encoding but carry no body to decode.
  const empty = method === 'HEAD' || [204, 304].includes(response.statusCode);
  const html = /^text\/html\b/i.test(String(response.headers['content-type'] || ''));
  const digest = createHash('sha256');
  const kept = [];
  let wire = 0;
  let size = 0;
  const counter = new Transform({ transform(chunk, _encoding, done) { wire += chunk.length; done(null, chunk); } });
  const sink = new Writable({
    write(chunk, _encoding, done) {
      digest.update(chunk);
      size += chunk.length;
      if (html && size <= KEEP_HTML_BYTES) kept.push(chunk);
      done();
    },
  });
  const decoder = empty ? null : decoderFor(encoding);
  await pipeline(...[response, counter, decoder, sink].filter(Boolean));
  const body = { encoding: encoding || null, decoded: decoder !== undefined, bytes_wire: wire, bytes: size, sha256: digest.digest('hex') };
  if (html && size && size <= KEEP_HTML_BYTES && decoder !== undefined) {
    const plain = withoutPagesAnalytics(Buffer.concat(kept));
    body.html = {
      pages_analytics_blocks: plain.blocks,
      bytes_plain: plain.bytes.length,
      sha256_plain: sha256(plain.bytes),
      ...pageFacts(plain.bytes.toString('utf8')),
    };
  }
  return body;
}

// The only requests this tool may send. A case file is data, so it is checked before the
// first request: a wrong file must not be able to turn a read-only probe into anything else.
const METHODS = new Set(['GET', 'HEAD', 'POST']);
const CASE_HEADERS = new Set(['accept-encoding', 'range']);
// Addresses answered by the site's own services. An empty POST is sent only to static
// addresses, to record that the host refuses it; never to a service.
const SERVICE_PATH = /^\/+(api|cdn-cgi)(\/|$)|^\/+__/i;

function postPath(path, where) {
  // Check every decoding layer: a proxy and its origin may decode separately.
  for (;;) {
    const normalized = path.normalize('NFKC');
    for (const candidate of [path, normalized]) {
      const segments = candidate.split('/');
      if (/%(?:2f|5c)/i.test(candidate) || /[\\;?#\x00-\x1f\x7f-\x9f]/.test(candidate) ||
          /(?:^|\/)\.{1,2}(?:\/|$)/.test(candidate) ||
          segments.some((segment, index) => /^[.\s]|[.\s]$/u.test(segment) &&
            !(segment === '.well-known' && index === 1 && segments.slice(2).some(Boolean)))) {
        throw new Error(`Unsafe POST path in ${where}`);
      }
      if (SERVICE_PATH.test(candidate)) throw new Error(`POST to a service address in ${where}`);
    }
    if (normalized !== path) throw new Error(`Unsafe POST path in ${where}`);
    let decoded;
    try { decoded = decodeURIComponent(path); }
    catch { throw new Error(`Undecodable POST path in ${where}`); }
    if (decoded === path) break;
    path = decoded;
  }
  // Dot segments and backslashes have already been refused rather than repaired.
  return path.replace(/\/+/g, '/').toLowerCase();
}

export function validateCases(cases) {
  if (!Array.isArray(cases) || !cases.length) throw new Error('The case file holds no cases');
  const names = new Set();
  for (const item of cases) {
    const where = `case ${JSON.stringify(item?.name)}`;
    if (typeof item?.name !== 'string' || !item.name || names.has(item.name)) throw new Error(`Missing or repeated name: ${where}`);
    names.add(item.name);
    if (!METHODS.has(item.method)) throw new Error(`Method not allowed in ${where}: ${item.method}`);
    if (typeof item.path !== 'string' || !/^\/(?!\/)[\x21-\x22\x24-\x7e]*$/.test(item.path)) throw new Error(`Not a plain request path in ${where}`);
    if (item.method === 'POST' && SERVICE_PATH.test(postPath(item.path, where))) throw new Error(`POST to a service address in ${where}`);
    for (const [name, value] of Object.entries(item.headers || {})) {
      if (!CASE_HEADERS.has(name.toLowerCase()) || typeof value !== 'string' || /[\r\n]/.test(value)) throw new Error(`Header not allowed in ${where}: ${name}`);
    }
    if (!Array.isArray(item.sets)) throw new Error(`No sets in ${where}`);
  }
}

// gate() waits for the next permitted start; it is called before every request, the
// revalidation included, so the rate covers everything sent.
export async function fetchCase(base, item, agent, gate = async () => {}) {
  // Lower-case names, so a case can replace the offered encodings but never add a second
  // copy of a header, and never the client name.
  const headers = { accept: '*/*', 'accept-encoding': ACCEPT_ENCODING };
  for (const [name, value] of Object.entries(item.headers || {})) headers[name.toLowerCase()] = value;
  headers['user-agent'] = USER_AGENT;
  if (item.method === 'POST') headers['content-length'] = '0';
  const row = { kind: 'row', name: item.name, group: item.group, method: item.method, path: item.path, request_headers: item.headers || {}, requests: 0 };
  try {
    await gate();
    row.requests += 1;
    Object.assign(row, await requestOnce(base, item.path, item.method, headers, agent));
    if (item.conditional) {
      const etag = row.headers.find(([name]) => name === 'etag');
      if (!etag) row.revalidation = { skipped: 'no etag' };
      else {
        await gate();
        row.requests += 1;
        const { ms: _ms, ...again } = await requestOnce(base, item.path, item.method, { ...headers, 'if-none-match': etag[1] }, agent);
        row.revalidation = again;
      }
    }
  } catch (error) {
    row.error = `${error.code || error.name}: ${error.message}`;
  }
  return row;
}

export function parseBase(value) {
  const base = new URL(value);
  const local = ['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname);
  if (base.protocol !== 'https:' && !(base.protocol === 'http:' && local)) throw new Error('The base must be https, or http on this computer');
  if (base.pathname !== '/' || base.search || base.hash || base.username || base.password) throw new Error('The base must be an origin with no path, query or sign-in');
  return base;
}

export async function run({ base: baseText, cases, casesSha256 = null, set, output, rate = 4, concurrency = 4, limit = 0, log = () => {} }) {
  const base = parseBase(baseText);
  if (!(rate > 0) || !(concurrency >= 1)) throw new Error('Rate and concurrency must be positive');
  validateCases(cases);
  let selected = cases.filter((item) => !set || item.sets.includes(set));
  if (!selected.length) throw new Error(`No case belongs to the set ${JSON.stringify(set)}`);
  if (limit) selected = selected.slice(0, limit);
  const client = base.protocol === 'https:' ? https : http;
  const agent = new client.Agent({ keepAlive: true, maxSockets: concurrency });
  const stream = createWriteStream(output, { encoding: 'utf8' });
  let failed = null;
  stream.on('error', (error) => { failed = error; });
  const write = (value) => new Promise((resolve, reject) => {
    if (failed) reject(failed);
    else stream.write(`${JSON.stringify(value)}\n`, (error) => (error ? reject(error) : resolve()));
  });
  const started = new Date();
  // cases_sha256 ties these rows to the exact case file, and through it to one release.
  await write({ kind: 'meta', schema: SCHEMA, base: base.origin, set: set || null, cases: selected.length, limited: Boolean(limit), cases_sha256: casesSha256, user_agent: USER_AGENT, accept_encoding: ACCEPT_ENCODING, rate, concurrency, node: process.version, zstd: Boolean(zlib.createZstdDecompress), started: started.toISOString() });
  let next = 0;
  let slot = performance.now();
  let requests = 0;
  let errors = 0;
  let done = 0;
  // One shared clock spaces every start, so the rate holds however many workers run.
  const gate = async () => {
    slot = Math.max(slot + 1000 / rate, performance.now());
    const wait = slot - performance.now();
    if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait));
  };
  const worker = async () => {
    while (next < selected.length) {
      const item = selected[next++];
      const row = await fetchCase(base, item, agent, gate);
      requests += row.requests;
      if (row.error) errors += 1;
      await write(row);
      done += 1;
      if (done % 500 === 0) log(`${done} of ${selected.length} cases`);
    }
  };
  try {
    await Promise.all(Array.from({ length: Math.min(concurrency, selected.length) || 1 }, worker));
  } finally {
    agent.destroy();
  }
  const finished = new Date();
  const summary = { kind: 'summary', cases: done, requests, errors, started: started.toISOString(), finished: finished.toISOString(), elapsed_ms: finished - started };
  await write(summary);
  await new Promise((resolve, reject) => stream.end((error) => (error ? reject(error) : resolve())));
  return summary;
}

function options(argv) {
  const values = {};
  for (let index = 0; index < argv.length; index += 2) {
    const name = argv[index];
    if (!/^--(base|cases|set|output|rate|concurrency|limit)$/.test(name) || argv[index + 1] === undefined) throw new Error(`Unknown or incomplete option: ${name}`);
    values[name.slice(2)] = argv[index + 1];
  }
  for (const name of ['base', 'cases', 'output']) if (!values[name]) throw new Error(`--${name} is required`);
  return values;
}

async function main() {
  const values = options(process.argv.slice(2));
  const raw = await readFile(values.cases);
  const summary = await run({
    base: values.base,
    cases: JSON.parse(raw.toString('utf8')).cases,
    casesSha256: sha256(raw),
    set: values.set,
    output: values.output,
    rate: Number(values.rate || 4),
    concurrency: Number(values.concurrency || 4),
    limit: Number(values.limit || 0),
    log: (line) => console.error(line),
  });
  console.log(JSON.stringify(summary));
  if (summary.errors) process.exitCode = 1;
}

// Run only as a command, not when imported. Windows paths differ in case and form, so the
// two are compared after resolving both.
const same = (left, right) => (process.platform === 'win32' ? left.toLowerCase() === right.toLowerCase() : left === right);
if (process.argv[1] && same(resolve(fileURLToPath(import.meta.url)), resolve(process.argv[1]))) {
  main().catch((error) => { console.error(error.message); process.exitCode = 2; });
}
