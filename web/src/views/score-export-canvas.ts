import { paintAfterglowBest50, paintAfterglowAchievement } from './afterglow-painter';
import type { PlayerChart, PlayerRecord } from '../domain/player-data';
import { ratingTier } from './score-export-style';
import type { Best50Export, ExportPlayerRating } from '../domain/score-export';
import { retryableImport } from '../runtime/retry-import';

// A second try after a failed load asks for the file under a new address (retry-import.ts).
// Without it one failed load would leave every later image in this tab without the artwork.
// Exact reviewed nameplate bytes; the legacy background/character bundle is unused.
// Its source/hash remain recorded in docs/score-export-artwork-provenance.json.
const afterglowArtwork = retryableImport(() => import('./score-export-afterglow-artwork.json'));
const resultArtwork = retryableImport(() => import('./score-export-result-artwork.json'));

export interface ExportCanvasOptions {
  artworkFallback?(): void;
  translate(key: string, values?: readonly (string | number)[]): string;
  /** A verified public-artwork projection, never a URL from an imported player file. */
  jacketURL(chart: PlayerChart): string | undefined | Promise<string | undefined>;
  /** Accepted ordinary thumbnail, secured before optional larger-image upgrades. */
  jacketFallbackURL?(chart: PlayerChart): string | undefined | Promise<string | undefined>;
  /**
   * Starts loading whatever `jacketURL` will need for these charts, if anything. It waits
   * for nothing and reports nothing. Left out, `jacketURL` loads it when first asked.
   */
  prepareJackets?(charts: readonly PlayerChart[]): void;
  /**
   * `jacketURL` did not answer in time, or the cover it named did not load, so the image
   * has a smaller cover or none. When `jacketURL` gave no answer, nobody knows whether a
   * larger cover exists. Not called for other artwork, nor where `jacketURL` answers with
   * nothing or with the very address `jacketFallbackURL` gave, loaded or not.
   */
  jacketUpgradeFallback?(): void;
  /** Only reviewed, packaged interface artwork; never a provider image URL. */
  artworkURL?(key: string): string | undefined;
  versionLogoURL?(version: string): string | undefined;
  regionLabel?: string;
}
export interface AchievementExport {
  chart: PlayerChart;
  record: PlayerRecord;
  playerName: string;
  recordKind: 'pb' | 'play';
  /** Current profile rating, not the player's rating at the time of a historical play. */
  playerRating?: ExportPlayerRating | null;
  versionLabel?: string;
  regionLabel?: string;
  /** Legacy preference retained for compatible callers; Afterglow paints no partner. */
  partnerKey?: string;
}

async function jackets(
  document: Document,
  charts: readonly PlayerChart[],
  options: ExportCanvasOptions,
  version: string,
  rating?: number,
  // One clock for every image this export prepares.
  patience = 5000,
) {
  const view = document.defaultView;
  const loaded = new Map<string, HTMLImageElement>();
  if (!view) return loaded;
  const window = view;
  const deadline = Date.now() + patience;
  const queue: {
    key: string;
    source?: string;
    resolve?: () => ReturnType<ExportCanvasOptions['jacketURL']>;
    embedded: boolean;
    preferred?: boolean;
  }[] = [];
  const upgrades: typeof queue = [],
    loadedSources = new Map<string, string>(),
    reported = new Set<string>(),
    missed = new Set<string>(),
    // What each chart's ordinary thumbnail was said to be, and the charts for which the
    // larger cover turned out to be that same address.
    ordinary = new Map<string, string>(),
    plain = new Set<string>();
  let timer = 0;
  try {
    const artwork = await Promise.race([
      Promise.all([
        afterglowArtwork().then((module) => module.default),
        resultArtwork().then((module) => module.default),
      ]).then(([common, result]) => ({ ...common, ...result })),
      new Promise<undefined>((resolve) => {
        // Five seconds, as ever, on the five-second clock. A longer clock gives the
        // interface artwork more of it and still leaves three seconds for the covers.
        timer = window.setTimeout(() => resolve(undefined), Math.max(5000, patience - 3000));
      }),
    ]);
    if (!artwork) options.artworkFallback?.();
    if (artwork)
      for (const [key, source] of Object.entries(artwork)) {
        queue.push({ key: 'art:' + key, source, embedded: true });
      }
  } catch {
    options.artworkFallback?.();
    /* The Afterglow layout remains usable without decorative artwork. */
  } finally {
    window.clearTimeout(timer);
  }
  // The larger covers are resolved by a script of their own, and they are asked for last.
  // Fetched only then, that script spent the time its covers needed, and on a slow first
  // export the image kept its small thumbnail. A caller that passes this starts the
  // script here: after the interface artwork, which it would otherwise slow down on a
  // thin line, and beside the embedded images and the thumbnails.
  try {
    options.prepareJackets?.(charts);
  } catch {
    /* The resolver is asked for again when a cover needs it. */
  }
  const keys = ['fc', 'fc+', 'ap', 'ap+', 'fs', 'fs+', 'fdx', 'fdx+', 'sync'].map(
    (badge) => 'badge:' + badge,
  );
  if (rating !== undefined && rating >= 0 && rating <= 99999)
    keys.push('rating:' + ratingTier(rating));
  for (const key of keys) {
    try {
      queue.push({ key: 'art:' + key, source: options.artworkURL?.(key), embedded: true });
    } catch {
      /* The artwork projection is optional. */
    }
  }
  try {
    if (version)
      queue.push({
        key: 'art:version',
        source: options.versionLogoURL?.(version),
        embedded: false,
      });
  } catch {
    /* Unknown releases retain their written version label. */
  }
  // The resolver may load a script. Once it has failed for one chart it is not asked again
  // in this export: the charts already waiting share that failure, the rest take it at
  // once, and the next export starts afresh. Without this, each group of waiting charts
  // would ask for the script again, and an export could come out with larger jackets for
  // some charts only.
  let resolverFailed = false;
  for (const chart of new Map(charts.map((chart) => [chart.chartID, chart])).values()) {
    const preferred = {
      key: 'jacket:' + chart.chartID,
      resolve: async () => {
        if (resolverFailed) throw new Error('Artwork resolution failed earlier in this export.');
        try {
          return await options.jacketURL(chart);
        } catch (error) {
          resolverFailed = true;
          throw error;
        }
      },
      embedded: false,
      preferred: true,
    };
    if (options.jacketFallbackURL) {
      queue.push({
        ...preferred,
        preferred: false,
        resolve: () => options.jacketFallbackURL?.(chart),
      });
      upgrades.push(preferred);
    } else queue.push(preferred);
  }
  async function loadAttempt(item: (typeof queue)[number], failed: () => void) {
    let remaining = deadline - Date.now();
    if (!item.source && !item.resolve) return;
    if (remaining <= 0) {
      failed();
      return;
    }
    let source = item.source;
    if (item.resolve) {
      let resolverTimer = 0;
      try {
        source = await Promise.race([
          Promise.resolve().then(item.resolve),
          new Promise<never>((_, reject) => {
            resolverTimer = window.setTimeout(
              () => reject(new Error('Artwork resolution timed out.')),
              remaining,
            );
          }),
        ]);
      } catch {
        failed();
        return;
      } finally {
        window.clearTimeout(resolverTimer);
      }
      if (!source) return;
      if (item.preferred === false) ordinary.set(item.key, source);
      else if (item.preferred && ordinary.get(item.key) === source) plain.add(item.key);
      remaining = deadline - Date.now();
      if (remaining <= 0) {
        failed();
        return;
      }
    }
    let url: URL | undefined,
      dataURL = '';
    try {
      if (!source) return;
      if (
        item.embedded &&
        source.length <= 6 * 1024 * 1024 &&
        /^data:image\/(?:png|webp);base64,[A-Za-z0-9+/]+=*$/.test(source)
      )
        dataURL = source;
      else {
        url = new URL(source, document.baseURI);
        if (
          url.origin !== window.location.origin ||
          !/^https?:$/.test(url.protocol) ||
          url.username ||
          url.password ||
          url.search ||
          url.hash ||
          !/\/media\/[a-f0-9]{64}\.webp$/.test(url.pathname)
        ) {
          failed();
          return;
        }
      }
    } catch {
      failed();
      return;
    }
    const identity = url?.href || dataURL;
    if (loadedSources.get(item.key) === identity) return;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), remaining);
    let accepted = false;
    try {
      if (url) {
        const response = await window.fetch(url, {
          credentials: 'omit',
          mode: 'same-origin',
          redirect: 'error',
          referrerPolicy: 'no-referrer',
          signal: controller.signal,
        });
        if (!response.ok || controller.signal.aborted || Date.now() >= deadline) return;
        const blob = await response.blob();
        if (
          !blob.type.startsWith('image/') ||
          blob.size > 4 * 1024 * 1024 ||
          controller.signal.aborted ||
          Date.now() >= deadline
        )
          return;
        // The hosted image policy allows self/data, not blob URLs. Only bytes from
        // the verified public artwork request reach this local decoder.
        dataURL = await new Promise<string>((resolve) => {
          const reader = new FileReader();
          const finish = (result: string) => {
            reader.onload = null;
            reader.onerror = null;
            reader.onabort = null;
            controller.signal.removeEventListener('abort', abort);
            resolve(result);
          };
          const abort = () => {
            reader.abort();
            finish('');
          };
          reader.onload = () => finish(typeof reader.result === 'string' ? reader.result : '');
          reader.onerror = () => finish('');
          reader.onabort = () => finish('');
          controller.signal.addEventListener('abort', abort, { once: true });
          if (controller.signal.aborted) abort();
          else reader.readAsDataURL(blob);
        });
      }
      if (!dataURL) return;
      const image = document.createElement('img');
      image.decoding = 'async';
      image.referrerPolicy = 'no-referrer';
      const decoded = await new Promise<boolean>((resolve) => {
        const finish = (success: boolean) => {
          image.onload = null;
          image.onerror = null;
          controller.signal.removeEventListener('abort', abort);
          resolve(success);
        };
        const abort = () => {
          image.removeAttribute('src');
          finish(false);
        };
        image.onload = () => finish(image.naturalWidth > 0 && image.naturalHeight > 0);
        image.onerror = () => finish(false);
        controller.signal.addEventListener('abort', abort, { once: true });
        if (controller.signal.aborted) abort();
        else image.src = dataURL;
      });
      if (decoded && !controller.signal.aborted && Date.now() < deadline) {
        loaded.set(item.key, image);
        loadedSources.set(item.key, identity);
        accepted = true;
      }
    } catch {
      /* Artwork failure cannot prevent a score export. */
    } finally {
      if (!accepted) failed();
      window.clearTimeout(timeout);
    }
  }
  async function load(item: (typeof queue)[number]) {
    const failed = () => {
      if (!reported.has(item.key)) options.artworkFallback?.();
      reported.add(item.key);
      if (item.preferred && !plain.has(item.key) && !missed.has(item.key)) {
        missed.add(item.key);
        options.jacketUpgradeFallback?.();
      }
    };
    await loadAttempt(item, failed);
  }
  async function drain(pending: typeof queue) {
    await Promise.all(
      Array.from({ length: Math.min(6, pending.length) }, async () => {
        let item: (typeof queue)[number] | undefined;
        while ((item = pending.shift())) await load(item);
      }),
    );
  }
  // Secure ordinary jackets for every chart before spending bandwidth on larger
  // images. Upgrades share the original deadline and replace only after decode;
  // failure or late completion keeps the settled thumbnail. Extremely slow
  // thumbnail loads can still reach the deadline and retain neutral placeholders.
  await drain(queue);
  await drain(upgrades);
  return loaded;
}

/** Local image preparation precedes the synchronous Afterglow painter. */
export async function renderBest50(
  document: Document,
  model: Best50Export,
  options: ExportCanvasOptions,
) {
  const images = await jackets(
    document,
    [...model.old, ...model.new].map((entry) => entry.chart),
    options,
    model.version.logoVersion || '',
    model.totalRating,
  );
  return paintAfterglowBest50(document, model, images, options);
}

export async function renderAchievement(
  document: Document,
  input: AchievementExport,
  options: ExportCanvasOptions,
) {
  const profileRating =
    input.playerRating &&
    Number.isSafeInteger(input.playerRating.value) &&
    input.playerRating.value >= 0
      ? input.playerRating.value
      : undefined;
  // One cover spans almost half the width of this image, so it is worth a longer wait than the
  // fifty small covers of a Best 50.
  const images = await jackets(document, [input.chart], options, '', profileRating, 10000);
  return paintAfterglowAchievement(document, input, images, options);
}
