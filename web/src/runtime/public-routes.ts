import model from '../../../src/maimai_intelligence/assets/public-routes.json' with { type: 'json' };
const encodeIdentity = (value: string) =>
  encodeURIComponent(value).replace(
    /[!'()*]/g,
    (character) => '%' + character.charCodeAt(0).toString(16).toUpperCase(),
  );
/** Public chart fragments carry a selection, never a second canonical song URL. */
export const chartFragment = (chartID: string): string => '#chart-' + encodeIdentity(chartID);
export function chartFromFragment(fragment: string): string | undefined {
  if (!fragment.startsWith('#chart-')) return undefined;
  try {
    return decodeURIComponent(fragment.slice(7)) || undefined;
  } catch {
    return undefined;
  }
}
const escaped = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
// A static host treats .../index as another name for the folder above it, so no page may
// have this slug. The same list as RESERVED_SLUGS in route_model.py, which keeps such a slug
// out of every published ledger; a test holds the two together.
export const RESERVED_SLUGS: ReadonlySet<string> = new Set(['index']);
export const reservedSlug = (slug: string): boolean => RESERVED_SLUGS.has(slug);
// Every spelling of a slug in an address: each character as itself or percent-escaped, the
// escape's hex digits in either case. The navigation code tests addresses with the pattern
// alone, so the pattern must refuse an escaped spelling too.
const everySpelling = (slug: string) =>
  Array.from(slug, (character) => {
    const code = character.charCodeAt(0);
    if (code > 0x7f) throw Error('A reserved slug is plain ASCII');
    const hex = code
      .toString(16)
      .padStart(2, '0')
      .replace(/[a-f]/g, (digit) => '[' + digit + digit.toUpperCase() + ']');
    return '(?:' + escaped(character) + '|%' + hex + ')';
  }).join('');
export const routePattern = new RegExp(
  '^/(' +
    Object.keys(model.locales).map(escaped).join('|') +
    ')/(' +
    model.kinds.map(escaped).join('|') +
    ')/(?!(?:' +
    [...RESERVED_SLUGS].map(everySpelling).join('|') +
    ')/$)[^/]+/$',
);
export function publicPath(locale: string, kind: 'songs' | 'versions', slug: string): string {
  if (
    !Object.hasOwn(model.locales, locale) ||
    !model.kinds.includes(kind) ||
    !slug ||
    reservedSlug(slug) ||
    /[/?#\\]/.test(slug)
  )
    throw Error('Invalid canonical public route');
  return '/' + locale + '/' + kind + '/' + encodeIdentity(slug) + '/';
}
