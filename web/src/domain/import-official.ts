/** Read-only adapters for documented public score export contracts. */
export interface ImportRow {
  kind?: 'pb' | 'play' | 'observation';
  sourceGenre?: string;
  playID?: string;
  maxDxScore?: number | null;
  maxCombo?: number | null;
  fast?: number | null;
  slow?: number | null;
  miss?: number | null;
  good?: number | null;
  great?: number | null;
  perfect?: number | null;
  pcrit?: number | null;
  sourceID: string;
  sourceSongID: string;
  title: string;
  artist: string;
  format: 'STD' | 'DX';
  difficulty: string;
  achievement: number;
  rate?: number | null;
  lamp: string;
  sync: string;
  dxScore: number | null;
  constant: number | null;
  level: string;
  timeAchieved: number | null;
}

export interface ImportResult {
  rows: ImportRow[];
  /** Provider-selected CN pools, including their exact score observations. */
  best50?: { old: ImportRow[]; new: ImportRow[] };
  capturedAt: number | null;
  displayName: string | null;
  coverage: 'partial' | 'unknown' | 'full';
  excludedUtage?: number;
  sourceRegion?: 'jp' | 'intl' | 'cn';
}

export type OfficialImportProvider = 'diving-fish' | 'lxns';
type JsonObject = Record<string, unknown>;
const DIFFICULTIES = ['BASIC', 'ADVANCED', 'EXPERT', 'MASTER', 'RE:MASTER'];
const MAX_ROWS = 100_000;

class UnsupportedUtage extends Error {}

/** Which kind of rule a score document broke. A fixed list, for diagnostics only. */
type RecordCheck =
  'record_shape' | 'record_identity' | 'record_chart' | 'record_score' | 'record_time';
const RECORD_CHECKS: readonly string[] = [
  'record_shape',
  'record_identity',
  'record_chart',
  'record_score',
  'record_time',
];
// The same tag runtime/diagnostic-error.ts reads. A symbol cannot arrive in an
// imported document, and only the category is attached: never the message, a
// value, a title or a row number.
const diagnosticTag = Symbol.for('maimai.party.diagnostic-error-v1');

function rejected(check: RecordCheck, message: string): Error {
  const error = new Error(message);
  Object.defineProperty(error, diagnosticTag, { value: { reason: check, stage: 'decode' } });
  return error;
}

function recordCheck(error: unknown): RecordCheck | null {
  if (!error || typeof error !== 'object' || !(diagnosticTag in error)) return null;
  const reason = (error as Record<symbol, { reason?: unknown } | undefined>)[diagnosticTag]?.reason;
  return typeof reason === 'string' && RECORD_CHECKS.includes(reason)
    ? (reason as RecordCheck)
    : null;
}

/** Classify by the helper's own fixed field label, never by a supplied value. */
function checkFor(name: string): RecordCheck {
  if (/\bID\b|title|artist|name|genre/i.test(name)) return 'record_identity';
  if (/difficulty|chart type|level/i.test(name)) return 'record_chart';
  if (/timestamp/i.test(name)) return 'record_time';
  return 'record_score';
}

function object(value: unknown): JsonObject {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw rejected('record_shape', 'Expected a score object.');
  }
  return value as JsonObject;
}

function array(value: unknown): unknown[] {
  if (!Array.isArray(value) || value.length > MAX_ROWS) {
    throw rejected('record_shape', 'Expected a score list containing at most 100,000 records.');
  }
  return value;
}

function text(value: unknown, name: string, required = false): string {
  if (value == null && !required) return '';
  if (typeof value !== 'string' || value.length > 2000 || (required && !value.trim())) {
    throw rejected(checkFor(name), `Invalid ${name}.`);
  }
  return value;
}

function songTitle(value: unknown, allowEmpty = false): string {
  // U+3000 is a real song title. Preserve supplied text; only a validated stable
  // source ID (Tomomai) lets an empty title remain a valid, unmatched score.
  if (
    typeof value !== 'string' ||
    (!allowEmpty && value.length === 0) ||
    /[\x00-\x1f\uD800-\uDFFF]/u.test(value)
  )
    throw rejected('record_identity', 'Invalid song title.');
  return text(value, 'song title');
}

function number(value: unknown, name: string, min: number, max: number): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < min || value > max) {
    throw rejected(checkFor(name), `Invalid ${name}.`);
  }
  return value;
}

function integer(value: unknown, name: string, min: number, max: number): number {
  const result = number(value, name, min, max);
  if (!Number.isSafeInteger(result)) throw rejected(checkFor(name), `Invalid ${name}.`);
  return result;
}

function optionalNumber(
  value: unknown,
  name: string,
  max: number,
  integral = false,
): number | null {
  if (value == null) return null;
  return integral ? integer(value, name, 0, max) : number(value, name, 0, max);
}

function percentage(value: unknown): number {
  const percent = number(value, 'achievement percentage', 0, 101);
  const ticks = Math.round(percent * 10000);
  if (Math.abs(percent * 10000 - ticks) > 0.000001) {
    throw rejected('record_score', 'Achievement percentage has more than four decimal places.');
  }
  return ticks;
}

function numericID(value: unknown): string {
  if (typeof value === 'string' && /^\d{1,12}$/.test(value)) return String(Number(value));
  return String(integer(value, 'song ID', 0, 999_999_999_999));
}

function constant(value: unknown): number | null {
  if (value == null) return null;
  const decimal = number(value, 'chart constant', 0, 20);
  const tenths = Math.round(decimal * 10);
  if (Math.abs(decimal * 10 - tenths) > 0.000001)
    throw rejected('record_score', 'Invalid chart constant precision.');
  return tenths;
}

function maiConstant(value: unknown): number | null {
  if (value == null) return null;
  const level = number(value, 'chart constant', -20, 20);
  return level < 0 ? null : constant(level);
}

function difficulty(value: unknown, indexed = false): string {
  if (indexed) {
    if (value === 5 || value === 10)
      throw rejected('record_chart', 'Utage charts are not supported by this importer.');
    return DIFFICULTIES[integer(value, 'difficulty index', 0, 4)];
  }
  const name = text(value, 'difficulty', true).toUpperCase().replace(/[:\s]/g, '');
  if (name === 'UTAGE' || name.startsWith('【')) {
    throw rejected('record_chart', 'Utage charts are not supported by this importer.');
  }
  const index = ['BASIC', 'ADVANCED', 'EXPERT', 'MASTER', 'REMASTER'].indexOf(name);
  if (index < 0) throw rejected('record_chart', 'Invalid difficulty.');
  return DIFFICULTIES[index];
}

function format(value: unknown, indexed = false): 'STD' | 'DX' {
  if (indexed) {
    if (value === 2) throw new UnsupportedUtage('Utage charts are not supported by this importer.');
    if (value === 0) return 'STD';
    if (value === 1) return 'DX';
  } else {
    const name = text(value, 'chart type', true).toUpperCase();
    if (name === 'UTAGE') {
      throw new UnsupportedUtage('Utage charts are not supported by this importer.');
    }
    if (['SD', 'STD', 'STANDARD'].includes(name)) return 'STD';
    if (name === 'DX') return 'DX';
  }
  throw rejected('record_chart', 'Invalid chart type.');
}

function flag(value: unknown, sync = false): string {
  if (value == null || value === '') return '';
  const name = text(value, sync ? 'sync status' : 'combo status').toUpperCase();
  if (name === 'NONE') return '';
  const names: Record<string, string> = sync
    ? {
        FS: 'FS',
        FSP: 'FS+',
        'FS+': 'FS+',
        FSD: 'FSD',
        FDX: 'FSD',
        FSDP: 'FSD+',
        'FSD+': 'FSD+',
        'FDX+': 'FSD+',
        SYNC: 'SYNC PLAY',
      }
    : {
        FC: 'FULL COMBO',
        FCP: 'FULL COMBO+',
        'FC+': 'FULL COMBO+',
        AP: 'ALL PERFECT',
        APP: 'ALL PERFECT+',
        'AP+': 'ALL PERFECT+',
      };
  if (!(name in names))
    throw rejected('record_score', `Invalid ${sync ? 'sync' : 'combo'} status.`);
  return names[name];
}

function timestamp(value: unknown): number | null {
  if (value == null) return null;
  // Explicit offsets keep importing independent of the browser's local timezone.
  if (
    typeof value !== 'string' ||
    !/^\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d{1,3})?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.test(
      value,
    )
  )
    throw rejected('record_time', 'Expected an ISO timestamp with an explicit timezone.');
  const date = Date.parse(value);
  if (!Number.isFinite(date) || date < 0) throw rejected('record_time', 'Invalid timestamp.');
  const day = value.slice(0, 10);
  const calendar = new Date(`${day}T00:00:00Z`);
  if (!Number.isFinite(calendar.getTime()) || calendar.toISOString().slice(0, 10) !== day)
    throw rejected('record_time', 'Invalid timestamp calendar date.');
  return date;
}

function row(
  fields: Partial<ImportRow> & Pick<ImportRow, 'format' | 'difficulty' | 'achievement'>,
): ImportRow {
  const result: ImportRow = {
    sourceID: '',
    sourceSongID: '',
    title: '',
    artist: '',
    lamp: '',
    sync: '',
    dxScore: null,
    constant: null,
    level: '',
    timeAchieved: null,
    ...fields,
  };
  if (!result.title && !result.sourceSongID)
    throw rejected('record_identity', 'Score has no song identity.');
  if (!result.sourceID) {
    result.sourceID = JSON.stringify([
      result.sourceSongID || result.title,
      result.format,
      result.difficulty,
    ]);
  }
  return result;
}

function mapRows(
  values: unknown[],
  convert: (value: JsonObject) => ImportRow,
): Pick<ImportResult, 'rows' | 'excludedUtage'> {
  const rows: ImportRow[] = [];
  let excludedUtage = 0;
  array(values).forEach((value, index) => {
    try {
      rows.push(convert(object(value)));
    } catch (error) {
      if (error instanceof UnsupportedUtage) {
        excludedUtage++;
        return;
      }
      // Keep the inner rule's category; the row number is for the player only.
      throw rejected(
        recordCheck(error) ?? 'record_score',
        `Record ${index + 1}: ${error instanceof Error ? error.message : 'Invalid score.'}`,
      );
    }
  });
  if (!rows.length && excludedUtage)
    throw rejected(
      'record_chart',
      'This export contains only unsupported Utage charts. Nothing was imported.',
    );
  return { rows, excludedUtage };
}

function divingFish(input: unknown): ImportResult {
  const data = object(input);
  const b50 = data.charts == null ? null : object(data.charts);
  const scores = b50 ? [...array(b50.sd), ...array(b50.dx)] : array(data.records);
  const convert = (score: JsonObject) =>
    row({
      sourceSongID: numericID(score.song_id),
      title: text(score.title, 'song title'),
      format: format(score.type),
      difficulty: difficulty(score.level_index, true),
      achievement: percentage(score.achievements),
      rate: optionalNumber(score.ra, 'chart rating', 1000, true),
      lamp: flag(score.fc),
      sync: flag(score.fs, true),
      dxScore: optionalNumber(score.dxScore, 'DX score', 100_000_000, true),
      constant: constant(score.ds),
      level: text(score.level, 'level'),
    });
  // Older accepted file exports may omit ratings. Keep their PB import usable,
  // but only retain a B50 selection when every selected row has its own rating.
  const pools =
    data.best50 !== undefined
      ? data.best50
      : b50 && scores.every((score) => object(score).ra != null)
        ? { old: b50.sd, new: b50.dx }
        : undefined;
  return {
    capturedAt: null,
    displayName: text(data.nickname, 'display name') || null,
    coverage: b50 ? 'partial' : 'unknown',
    ...mapRows(scores, convert),
    ...(pools === undefined ? {} : { best50: best50Pools(pools, convert) }),
  };
}

function lxns(input: unknown): ImportResult {
  // Personal OAuth full scores, with optional independently selected B50 rows.
  const envelope = object(input);
  if (envelope.success !== true || envelope.code !== 200)
    throw rejected('record_shape', 'LXNS response was not successful.');
  const convert = (score: JsonObject) => {
    const sourceSongID = String(integer(score.id, 'song ID', 0, 999_999_999_999));
    if (!['standard', 'dx', 'utage'].includes(String(score.type)))
      throw rejected('record_chart', 'Invalid chart type.');
    const chartFormat = format(score.type);
    if (!('achievements' in score))
      throw rejected('record_score', 'LXNS simplified scores contain no achievement percentage.');
    const dxRating = optionalNumber(score.dx_rating, 'DX Rating', Number.MAX_SAFE_INTEGER);
    return row({
      sourceSongID,
      title: text(score.song_name, 'song title'),
      format: chartFormat,
      difficulty: difficulty(score.level_index, true),
      achievement: percentage(score.achievements),
      // LXNS documents DX Rating as a float whose displayed value is floored.
      rate: dxRating === null ? null : Math.floor(dxRating),
      lamp: flag(score.fc),
      sync: flag(score.fs, true),
      dxScore: optionalNumber(score.dx_score, 'DX score', 100_000_000, true),
      level: text(score.level, 'level'),
      // upload_time and last_played_time are not the time this PB was achieved.
      timeAchieved: timestamp(score.play_time),
    });
  };
  return {
    capturedAt: null,
    displayName: null,
    coverage: 'unknown',
    ...mapRows(array(envelope.data), convert),
    ...(envelope.best50 === undefined ? {} : { best50: best50Pools(envelope.best50, convert) }),
  };
}

function best50Pools(value: unknown, convert: (score: JsonObject) => ImportRow) {
  const pools = object(value);
  if (Object.keys(pools).length !== 2 || !('old' in pools) || !('new' in pools))
    throw rejected('record_shape', 'Invalid provider Best 50 pools.');
  const seen = new Set<string>();
  const read = (name: 'old' | 'new', maximum: number) => {
    const values = array(pools[name]);
    if (values.length > maximum)
      throw rejected('record_shape', 'Invalid provider Best 50 pool size.');
    return values.map((value) => {
      const score = convert(object(value));
      if (
        score.rate == null ||
        !Number.isSafeInteger(score.rate) ||
        score.rate < 0 ||
        score.rate > 1000
      )
        throw rejected('record_score', 'Provider Best 50 is missing a chart rating.');
      if (seen.has(score.sourceID))
        throw rejected('record_identity', 'Duplicate provider Best 50 chart.');
      seen.add(score.sourceID);
      return score;
    });
  };
  return { old: read('old', 35), new: read('new', 15) };
}

/** Input is already parsed JSON. This module never requests or stores credentials. */
export function parseOfficialExport(
  provider: OfficialImportProvider,
  input: unknown,
): ImportResult {
  let result: ImportResult;
  if (provider === 'diving-fish') result = divingFish(input);
  else if (provider === 'lxns') result = lxns(input);
  else throw rejected('record_shape', 'Unsupported official-network score export.');
  if (result.excludedUtage) result.coverage = 'partial';
  return result;
}

function maiTools(input: unknown): ImportResult {
  return {
    capturedAt: null,
    displayName: null,
    coverage: 'unknown',
    ...mapRows(array(input), (score) =>
      row({
        title: songTitle(score.songName),
        sourceSongID:
          score.songName === 'Link' &&
          typeof score.genre === 'string' &&
          /niconico|ニコニコ/i.test(score.genre)
            ? 'Link (2)'
            : songTitle(score.songName),
        sourceGenre: text(score.genre, 'genre'),
        format: format(score.chartType, true),
        difficulty: difficulty(score.difficulty, true),
        achievement: percentage(score.achievement),
        lamp: flag(score.fcap),
        // Negative mai-tools levels mean an estimated constant, not exact metadata.
        constant: maiConstant(score.level),
      }),
    ),
  };
}

export type DXRatingSheetLookup = (id: string) =>
  | {
      songID: string;
      title: string;
      artist: string;
      type: string;
      difficulty: string;
    }
  | undefined;

function dxrating(input: unknown, lookup?: DXRatingSheetLookup): ImportResult {
  return {
    capturedAt: null,
    displayName: null,
    coverage: 'unknown',
    ...mapRows(array(input), (score) => {
      const sheetID = text(score.sheetId, 'DXRating sheet ID', true);
      if (/^dsht_[23456789abcdefghjkmnpqrstvwxyz]{10}$/.test(sheetID)) {
        if (!lookup) throw rejected('record_identity', 'DXRating sheet lookup is unavailable.');
        const supplied = score.identity;
        // StoredPlay optional fields can be malformed in old saved data. Only
        // a complete public identity is evidence; never derive titles from IDs.
        const identity =
          supplied && typeof supplied === 'object' && !Array.isArray(supplied)
            ? (supplied as JsonObject)
            : undefined;
        const validIdentity =
          identity &&
          typeof identity.songId === 'string' &&
          /^dsng_[23456789abcdefghjkmnpqrstvwxyz]{10}$/.test(identity.songId) &&
          typeof identity.type === 'string' &&
          ['std', 'dx', 'utage', 'utage2p'].includes(identity.type) &&
          typeof identity.difficulty === 'string' &&
          (['basic', 'advanced', 'expert', 'master', 'remaster'].includes(identity.difficulty) ||
            (identity.type.startsWith('utage') && /^【.+】$/.test(identity.difficulty)));
        const known = lookup(sheetID);
        if (known && validIdentity) {
          const sheet = known;
          if (
            identity.songId !== sheet.songID ||
            identity.type !== sheet.type ||
            identity.difficulty !== sheet.difficulty
          ) {
            throw rejected('record_identity', 'DXRating identity disagrees with its sheet ID.');
          }
        }
        const sheet =
          known ??
          (validIdentity
            ? {
                songID: identity.songId as string,
                title: '',
                artist: '',
                type: identity.type as string,
                difficulty: identity.difficulty as string,
              }
            : undefined);
        if (!sheet)
          throw rejected('record_identity', 'Unknown DXRating sheet ID. Refresh the lookup.');
        return row({
          sourceID: sheetID,
          sourceSongID: sheet.songID,
          title: sheet.title,
          artist: sheet.artist,
          format: format(sheet.type),
          difficulty: difficulty(sheet.difficulty),
          achievement: percentage(score.achievementRate),
          lamp: flag(score.comboFlag),
          sync: flag(score.syncFlag, true),
          dxScore: optionalNumber(score.dxScore, 'DX score', 100_000_000, true),
        });
      }
      const pieces = sheetID.split('__dxrt__');
      if (pieces.length !== 3 || !pieces[0])
        throw rejected('record_identity', 'Invalid DXRating sheet ID.');
      const [songID, type, diff] = pieces;
      if (score.identity != null) {
        const identity = object(score.identity);
        if (identity.songId !== songID || identity.type !== type || identity.difficulty !== diff) {
          throw rejected('record_identity', 'DXRating identity disagrees with its sheet ID.');
        }
      }
      return row({
        sourceID: sheetID,
        sourceSongID: songID,
        // Retain unknown native title IDs; enrichment resolves known disambiguators.
        title: songID,
        format: format(type),
        difficulty: difficulty(diff),
        achievement: percentage(score.achievementRate),
        lamp: flag(score.comboFlag),
        sync: flag(score.syncFlag, true),
      });
    }),
  };
}

function tomomaiChartID(value: unknown): string {
  const id = text(value, 'Tomomai song ID', true);
  // Public API catalogue IDs distinguish a stable chart from a versioned instance.
  const match = /^([A-Za-z0-9_-]{8})(?::[jic]-?(?:0|[1-9]\d*))?$/.exec(id);
  if (!match) throw rejected('record_identity', 'Invalid Tomomai song ID.');
  return match[1];
}

/** A song from Tomomai's JSON download, which names songs but carries no chart ID. */
function tomomaiNamedSong(song: JsonObject): string {
  const title = songTitle(song.songName, true),
    artist = text(song.artist, 'song artist');
  if (!title.trim() && !artist.trim())
    throw rejected('record_identity', 'Tomomai song has no ID, title or artist.');
  return JSON.stringify([title, artist]);
}

/** False for a real Tomomai chart ID, which is what an API response supplies. */
export function isTomomaiNamedSong(songID: string): boolean {
  return !/^[A-Za-z0-9_-]{8}$/.test(songID);
}

// GET /api/v1/games/maimai/codes: a code is its key's index and keys are only appended.
const TOMOMAI_DIFFICULTIES = ['basic', 'advanced', 'expert', 'master', 'remaster', 'utage'];
const TOMOMAI_TYPES = ['std', 'dx'];
const TOMOMAI_COMBOS = ['none', 'fc', 'fc+', 'ap', 'ap+'];
const TOMOMAI_SYNCS = ['none', 'sync', 'fs', 'fs+', 'fdx', 'fdx+'];

/** Names from the JSON download and older API; integer codes from the current API. */
function tomomaiKey(value: unknown, keys: readonly string[], name: string): unknown {
  return typeof value === 'number' ? keys[integer(value, name, 0, keys.length - 1)] : value;
}

function tomomai(input: unknown): ImportResult {
  const data = object(input);
  // Tomomai also serves CHUNITHM, whose codes would read as maimai charts.
  if (data.game != null && data.game !== 'maimai')
    throw rejected('record_shape', 'This Tomomai file is not from maimai.');
  const recent = 'plays' in data;
  if (!recent && data.songs === null)
    throw rejected('record_shape', 'Tomomai response does not include song scores.');
  // The site's own "Export Snapshot as JSON" keeps its header under metadata.
  const download = !recent && data.metadata != null;
  const header = download ? object(data.metadata) : data;
  const scores = array(recent ? data.plays : data.songs);
  // An API response rates only a Best 50; the download rates every song.
  const b50 = !recent && !download && scores.some((score) => 'rating' in object(score));
  const region = download ? header.region : undefined;
  if (region != null && region !== 'jp' && region !== 'intl' && region !== 'cn')
    throw rejected('record_shape', 'Invalid Tomomai game region.');
  return {
    capturedAt: recent ? null : timestamp(header.fetchedAt),
    displayName: text(header.displayName, 'display name') || null,
    ...(region == null ? {} : { sourceRegion: region }),
    coverage: recent || b50 ? 'partial' : 'unknown',
    ...mapRows(scores, (score) => {
      const song = recent ? object(score.song) : score;
      const coded = 'scoreValue' in score;
      const chartDifficulty = tomomaiKey(song.difficulty, TOMOMAI_DIFFICULTIES, 'difficulty');
      // Tomomai files Utage as a difficulty of an ordinary STD or DX chart.
      if (typeof chartDifficulty === 'string' && chartDifficulty.toLowerCase() === 'utage')
        throw new UnsupportedUtage('Utage charts are not supported by this importer.');
      const details = recent && score.details != null ? object(score.details) : null;
      const result = row({
        kind: recent ? 'observation' : 'pb',
        sourceSongID:
          download && song.songId == null ? tomomaiNamedSong(song) : tomomaiChartID(song.songId),
        title: songTitle(song.songName, true),
        artist: text(song.artist, 'song artist'),
        sourceGenre: text(song.genre, 'genre'),
        format: format(tomomaiKey(song.type, TOMOMAI_TYPES, 'chart type')),
        difficulty: difficulty(chartDifficulty),
        achievement: integer(
          coded ? score.scoreValue : score.achievement,
          'achievement ticks',
          0,
          1_010_000,
        ),
        lamp: flag(
          coded ? tomomaiKey(score.comboStatus, TOMOMAI_COMBOS, 'combo status') : score.fc,
        ),
        sync: flag(
          coded ? tomomaiKey(score.syncStatus, TOMOMAI_SYNCS, 'sync status') : score.fs,
          true,
        ),
        dxScore: optionalNumber(
          coded ? score.secondaryScore : score.dxScore,
          'DX score',
          100_000_000,
          true,
        ),
        constant:
          song.levelPrecise == null
            ? null
            : integer(song.levelPrecise, 'scaled chart constant', 0, 200),
        level: text(song.level, 'level'),
        timeAchieved: recent ? timestamp(text(score.playedAt, 'play timestamp', true)) : null,
      });
      if (recent) {
        // The current API moved these into details and reports an unknown maximum as 0.
        const playlog = details
          ? details.playlog == null
            ? null
            : object(details.playlog)
          : score.notes == null
            ? null
            : object(score.notes);
        const maximum = optionalNumber(
          details ? details.maxDxScore : score.maxDxScore,
          'maximum DX score',
          100_000_000,
          true,
        );
        result.maxDxScore = details && maximum === 0 ? null : maximum;
        const combo = details ? playlog?.maxCombo : score.maxCombo;
        if (typeof combo === 'number')
          result.maxCombo = integer(combo, 'maximum combo', 0, 100_000_000);
        else if (combo != null) {
          const count = text(combo, 'maximum combo');
          if (!/^\d{1,8}$/.test(count)) throw rejected('record_score', 'Invalid maximum combo.');
          result.maxCombo = integer(Number(count), 'maximum combo', 0, 100_000_000);
        }
        if (playlog) {
          const notes = details ? object(playlog.notes) : playlog;
          result.fast = optionalNumber(playlog.fast, 'fast count', 100_000_000, true);
          result.slow = optionalNumber(playlog.late, 'late count', 100_000_000, true);
          const groups = ['tap', 'hold', 'slide', 'touch', 'break'].map((name) =>
            object(notes[name]),
          );
          for (const [inputName, outputName] of [
            ['cPerfect', 'pcrit'],
            ['perfect', 'perfect'],
            ['great', 'great'],
            ['good', 'good'],
            ['miss', 'miss'],
          ] as const) {
            const counts = groups.map((group) =>
              optionalNumber(group[inputName], `${inputName} count`, 100_000_000, true),
            );
            result[outputName] = counts.some((count) => count == null)
              ? null
              : counts.reduce<number>((sum, count) => sum + (count ?? 0), 0);
          }
        }
      }
      return result;
    }),
  };
}

function jietng(input: unknown): ImportResult {
  const data = object(input);
  if (data.format !== 'JiETNGExport' || data.schema_version !== 2)
    throw rejected('record_shape', 'Choose a native JiETNG version-2 JSON export.');
  if (data.maimai_version !== 'jp' && data.maimai_version !== 'intl')
    throw rejected('record_shape', 'Invalid JiETNG game region.');
  const generated = text(data.generated_at, 'JiETNG export timestamp', true);
  let capturedAt: number | null;
  if (/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$/.test(generated)) {
    // The current producer emits local wall-clock time with no timezone.
    // Validate calendar syntax without treating the appended Z as real provenance.
    timestamp(generated + 'Z');
    capturedAt = null;
  } else capturedAt = timestamp(generated);
  const profile = object(data.profile);
  const records = object(data.records);
  const scores = [
    ...array(records.best).map((score) => ({ best: score })),
    ...array(records.recent).map((score) => ({ recent: score })),
  ];
  return {
    capturedAt,
    displayName: text(profile.name, 'display name') || null,
    sourceRegion: data.maimai_version,
    coverage: 'unknown',
    ...mapRows(scores, (wrapped) => {
      const best = Object.hasOwn(wrapped, 'best');
      const score = object(best ? wrapped.best : wrapped.recent);
      const title = songTitle(score.title);
      const result = row({
        kind: best ? 'pb' : 'observation',
        sourceSongID: title,
        sourceGenre: 'dxrating-title',
        title,
        format: format(score.type),
        difficulty: difficulty(score.difficulty),
        achievement: percentage(score.achievement),
        lamp: flag(score.combo),
        sync: flag(score.sync, true),
        dxScore: optionalNumber(score.dx_score, 'DX score', 100_000_000, true),
        maxDxScore: optionalNumber(score.dx_score_max, 'maximum DX score', 100_000_000, true),
        // The producer writes zero when metadata lookup fails.
        constant: score.internal_level === 0 ? null : constant(score.internal_level),
      });
      if (result.dxScore != null && result.maxDxScore != null && result.dxScore > result.maxDxScore)
        throw rejected('record_score', 'DX score exceeds its maximum.');
      return result;
    }),
  };
}

/** File-only schemas are deliberately separate from the live OAuth response contract. */
export function parseOfficialFileExport(
  provider: 'mai-tools' | 'dxrating' | 'tomomai' | 'jietng',
  input: unknown,
  dxratingLookup?: DXRatingSheetLookup,
): ImportResult {
  let result: ImportResult;
  switch (provider) {
    case 'mai-tools':
      result = maiTools(input);
      break;
    case 'dxrating':
      result = dxrating(input, dxratingLookup);
      break;
    case 'tomomai':
      result = tomomai(input);
      break;
    case 'jietng':
      result = jietng(input);
      break;
    default:
      throw rejected('record_shape', 'Unsupported official-network file export.');
  }
  if (result.excludedUtage) result.coverage = 'partial';
  return result;
}
