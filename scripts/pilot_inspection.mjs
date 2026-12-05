// Pure inspection helpers. Importing this module never opens a browser or a socket.
import {createHash} from 'node:crypto';

const PAGES = /<!-- Cloudflare Pages Analytics --><script\b[^>]*src=['"]https:\/\/static\.cloudflareinsights\.com\/beacon\.min\.js['"][^>]*><\/script><!-- Cloudflare Pages Analytics -->/g;
const BUILT = /<script defer src='https:\/\/static\.cloudflareinsights\.com\/beacon\.min\.js' data-cf-beacon='\{"token": "[0-9a-f]{32}"\}'><\/script>/g;
const sha = bytes => createHash('sha256').update(bytes).digest('hex');

export function approvedPilotTarget(target) {
  return !target.username && !target.password && (
    target.hostname === 'maimai.party' || target.hostname === 'staging.maimai.party' ||
    target.hostname.endsWith('.maimai-party.pages.dev') || target.hostname === '127.0.0.1');
}

export function deliveryArguments(args) {
  const [root, ...rest] = args;
  if (!/^C:\\DevCache\\/i.test(root || '')) throw Error('Expected retained DevCache package');
  if (rest.length === 1 && /^\w{8}-[a-f0-9-]{27}$/.test(rest[0])) {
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

export function withoutInspectionAnalytics(bytes) {
  const tags = [];
  // Latin-1 preserves every original byte, including invalid UTF-8. No HTML reserialization.
  let text = bytes.toString('latin1');
  for (const [form, pattern] of [['pages', PAGES], ['build', BUILT]]) {
    text = text.replace(pattern, tag => { tags.push({form, tag}); return ''; });
  }
  return {bytes: Buffer.from(text, 'latin1'), tags};
}

export function compareDeliveryBytes(received, retained, inventoryHash, html) {
  const actual = html ? withoutInspectionAnalytics(received) : {bytes: received, tags: []};
  const expected = html ? withoutInspectionAnalytics(retained) : {bytes: retained, tags: []};
  // A retained tag is part of the release contract: missing/changed tags must fail too.
  const retainedTagMatches = !expected.tags.length ||
    (actual.tags.length === 1 && actual.tags[0].tag === expected.tags[0].tag);
  return {
    sha256: sha(actual.bytes), expected: sha(expected.bytes),
    retainedVerified: sha(retained) === inventoryHash,
    analyticsBlocksExcluded: actual.tags.length,
    analyticsFormsExcluded: actual.tags.map(item => item.form),
    verified: sha(retained) === inventoryHash && actual.tags.length <= 1 &&
      expected.tags.length <= 1 && retainedTagMatches && actual.bytes.equals(expected.bytes),
  };
}
