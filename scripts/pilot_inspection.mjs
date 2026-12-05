// Pure inspection helpers. Importing this module never opens a browser or a socket.
import {createHash} from 'node:crypto';

const PAGES = /<!-- Cloudflare Pages Analytics --><script(?=[\t\n\f\r ])((?:[^"'<>]|"[^"]*"|'[^']*')*)><\/script><!-- Cloudflare Pages Analytics -->/g;
const BUILT = /<script defer src='https:\/\/static\.cloudflareinsights\.com\/beacon\.min\.js' data-cf-beacon='\{"token": "[0-9a-f]{32}"\}'><\/script>/g;
const PREVIEW_HOST = /^(?!xn--)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.maimai-party\.pages\.dev$/;
const BEACON = 'https://static.cloudflareinsights.com/beacon.min.js';
const sha = bytes => createHash('sha256').update(bytes).digest('hex');

export function approvedPilotTarget(target) {
  if (target.username || target.password) return false;
  if (target.hostname === '127.0.0.1') return ['http:', 'https:'].includes(target.protocol);
  return target.protocol === 'https:' && !target.port && (
    target.hostname === 'maimai.party' || target.hostname === 'staging.maimai.party' ||
    PREVIEW_HOST.test(target.hostname));
}

export function deliveryArguments(args) {
  const [root, ...rest] = args;
  if (!/^C:\\DevCache\\/i.test(root || '')) throw Error('Expected retained DevCache package');
  if (rest.length === 1 && rest[0].length === 36 && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(rest[0])) {
    return {root, deployment: rest[0], origins: [
      'https://' + rest[0].slice(0, 8) + '.maimai-party.pages.dev', 'https://maimai.party']};
  }
  const origins = [];
  for (let i = 0; i < rest.length; i += 2) {
    if (rest[i] !== '--origin' || !rest[i + 1]) throw Error('Expected --origin HTTPS_ORIGIN');
    const url = new URL(rest[i + 1]);
    if (!approvedPilotTarget(url) || url.hostname === '127.0.0.1' ||
        url.protocol !== 'https:' || url.port || url.pathname !== '/' || url.search || url.hash ||
        ![url.origin, url.origin + '/'].includes(rest[i + 1])) {
      throw Error('Expected an approved bare HTTPS origin without credentials');
    }
    origins.push(url.origin);
  }
  if (!origins.length || new Set(origins).size !== origins.length) throw Error('Expected distinct origins');
  return {root, deployment: null, origins};
}

function approvedPagesAttributes(source) {
  if (/[^\t\n\f\r\x20-\x7e]/.test(source)) return false;
  const attribute = /[\t\n\f\r ]+([a-zA-Z_:][a-zA-Z0-9_:.-]*)(?:[\t\n\f\r ]*=[\t\n\f\r ]*(?:"([^"]*)"|'([^']*)'))?/y;
  const attrs = new Map();
  let offset = 0;
  while (offset < source.length) {
    if (/^[\t\n\f\r ]*$/.test(source.slice(offset))) break;
    attribute.lastIndex = offset;
    const match = attribute.exec(source);
    if (!match) return false;
    const name = match[1].toLowerCase();
    if (attrs.has(name)) return false;
    attrs.set(name, match[2] ?? match[3] ?? null);
    offset = attribute.lastIndex;
  }
  // Mirror web_analytics.approved_attributes, including duplicate JSON key refusal.
  if (attrs.size !== 3 || !attrs.has('defer') || attrs.get('defer') !== null ||
      attrs.get('src') !== BEACON || typeof attrs.get('data-cf-beacon') !== 'string') return false;
  // Exactly one JSON string pair: JSON.parse alone would silently accept duplicate keys.
  const pair = /^[\t\n\r ]*\{[\t\n\r ]*("(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*")[\t\n\r ]*:[\t\n\r ]*("(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*")[\t\n\r ]*\}[\t\n\r ]*$/.exec(attrs.get('data-cf-beacon'));
  if (!pair || JSON.parse(pair[1]) !== 'token') return false;
  const token = JSON.parse(pair[2]);
  return token.length === 32 && /^[0-9a-f]{32}$/.test(token);
}

export function withoutInspectionAnalytics(bytes) {
  let pagesBlocks = 0;
  // Latin-1 preserves every original byte, including invalid UTF-8. No HTML reserialization.
  const text = bytes.toString('latin1').replace(PAGES, (tag, attributes) => {
    if (!approvedPagesAttributes(attributes)) return tag;
    pagesBlocks += 1;
    return '';
  });
  return {bytes: pagesBlocks ? Buffer.from(text, 'latin1') : bytes, pagesBlocks};
}

export function compareDeliveryBytes(received, retained, inventoryHash, html) {
  const actual = html ? withoutInspectionAnalytics(received) : {bytes: received, pagesBlocks: 0};
  const buildTags = html ? [...retained.toString('latin1').matchAll(BUILT)].length : 0;
  const retainedVerified = sha(retained) === inventoryHash;
  return {
    sha256: sha(actual.bytes), expected: sha(retained),
    retainedVerified,
    retainedHasBuildTag: buildTags > 0,
    analyticsBlocksExcluded: actual.pagesBlocks,
    analyticsFormsExcluded: Array(actual.pagesBlocks).fill('pages'),
    verified: retainedVerified && buildTags <= 1 && actual.pagesBlocks <= (buildTags ? 0 : 1) &&
      actual.bytes.equals(retained),
  };
}
