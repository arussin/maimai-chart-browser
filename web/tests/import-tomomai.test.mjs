import { test } from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { loadModule } from './module.mjs';

// Shapes follow Tomomai d68dc0fc: maimai/export.ts (toMaimaiExport), the
// snapshots and recents routes, and packages/games codes.ts. Scores are fictional.
const globals = {
  crypto: webcrypto,
  TextEncoder,
  TextDecoder,
  Blob,
  DecompressionStream,
  CompressionStream,
  structuredClone,
  Date,
  Map,
  Set,
  Uint8Array,
  ArrayBuffer,
};
const { createPlayerDataCore } = await loadModule('views/player-data-core', globals);
const { readImportFile } = await loadModule('runtime/import-file', globals);
const { alignTomomaiCharts } = await loadModule('runtime/import-align', globals);
const { exactFileChartIndex } = await loadModule('domain/import-identities', globals);
const { parseOfficialFileExport } = await loadModule('domain/import-official', globals);
const core = createPlayerDataCore();
const options = { format: 'tomomai', username: 'Fictional', region: 'intl' };
const parse = (value) => parseOfficialFileExport('tomomai', value);
const read = (value, overrides = {}) => {
  const bytes = new TextEncoder().encode(JSON.stringify(value));
  return readImportFile(
    core,
    { size: bytes.length, lastModified: 1700000000000, arrayBuffer: async () => bytes.buffer },
    { ...options, ...overrides },
  );
};

const song = {
  songName: 'Fictional Chart',
  artist: 'Fictional Artist',
  cover: 'https://example.invalid/cover.webp',
  difficulty: 'master',
  level: '13+',
  levelPrecise: 137,
  type: 'dx',
  gameVersion: 'BUDDiES PLUS',
  achievement: 1001234,
  dxScore: 1023,
  fc: 'ap+',
  fs: 'sync',
  rating: 300,
};
const download = (songs, metadata = {}) => ({
  metadata: {
    id: 'snapshot',
    displayName: 'Demo',
    trophyType: 'normal',
    trophy: 'Fictional',
    region: 'intl',
    fetchedAt: '2026-12-26T12:30:00.000Z',
    gameVersion: 'maimai DX BUDDiES PLUS',
    rating: 15000,
    ...metadata,
  },
  songs,
  iconUrl: null,
});
const apiSong = {
  songId: 'Ab3xK9pQ:i11',
  songName: 'Fictional Chart',
  artist: 'Fictional Artist',
  cover: null,
  difficulty: 3,
  level: '13+',
  levelPrecise: 137,
  type: 1,
  genre: 'maimai',
  addedVersion: 11,
  scoreValue: 1005000,
  secondaryScore: 1100,
  comboStatus: 4,
  syncStatus: 1,
  clearStatus: 0,
};
const response = (songs, extra = {}) => ({
  game: 'maimai',
  id: 'snapshot',
  fetchedAt: '2026-12-27T12:30:00.000Z',
  displayName: 'Demo',
  details: { game: 'maimai', courseRankUrl: null, classRankUrl: null, stars: 0 },
  songs,
  events: null,
  ...extra,
});

test('the site download imports without chart IDs and reads its nested header', async () => {
  const result = parse(download([song, { ...song, difficulty: 'expert' }]));
  assert.equal(result.displayName, 'Demo');
  assert.equal(result.capturedAt, Date.parse('2026-12-26T12:30:00Z'));
  assert.equal(result.sourceRegion, 'intl');
  assert.equal(result.coverage, 'unknown');
  const [row] = result.rows;
  assert.deepEqual(
    [row.kind, row.title, row.artist, row.format, row.difficulty, row.achievement],
    ['pb', 'Fictional Chart', 'Fictional Artist', 'DX', 'MASTER', 1001234],
  );
  assert.deepEqual([row.lamp, row.sync, row.dxScore], ['ALL PERFECT+', 'SYNC PLAY', 1023]);
  assert.notEqual(row.sourceID, result.rows[1].sourceID);

  const data = await read(download([song]));
  assert.equal(core.current(data).pbs.size, 1);
  const chart = Object.values(data.charts)[0];
  assert.equal(
    exactFileChartIndex([{ ...chart, chart_id: 'one' }], data.charts).get('one')?.[0],
    chart.chartID,
  );
});

test('the download separates same-title songs by artist and keeps incomplete names unmatched', async () => {
  const data = await read(
    download([
      { ...song, songName: 'Link', artist: 'First' },
      { ...song, songName: 'Link', artist: 'Second', achievement: 990000 },
      { ...song, songName: '', artist: 'x0o0x_' },
      { ...song, songName: 'No artist', artist: ' ' },
    ]),
  );
  assert.equal(core.current(data).pbs.size, 4);
  const catalog = Object.values(data.charts).map((chart, i) => ({ ...chart, chart_id: `c${i}` }));
  assert.equal(exactFileChartIndex(catalog, data.charts).size, 2);
  assert.throws(() => parse(download([{ ...song, songName: '', artist: ' ' }])), /no ID, title/);
});

test('only the download may omit a chart ID, and a supplied ID is still checked', () => {
  const { songId: _, ...unnamed } = apiSong;
  assert.throws(() => parse(response([unnamed])), /Tomomai song ID/);
  assert.throws(() => parse({ songs: [song] }), /Tomomai song ID/);
  assert.throws(() => parse(download([{ ...song, songId: 'bad' }])), /Tomomai song ID/);
  assert.equal(parse(download([{ ...song, songId: 'Ab3xK9pQ' }])).rows[0].sourceSongID, 'Ab3xK9pQ');
});

test('the download region must be known and agree with the selected one', async () => {
  await assert.rejects(() => read(download([song], { region: 'jp' })), /region do not match/);
  const china = await read(download([song], { region: 'cn' }), { region: 'cn' });
  assert.equal(core.current(china).pbs.size, 1);
  assert.throws(() => parse(download([song], { region: 'elsewhere' })), /game region/);
});

test('current API snapshots decode every code and reject unknown ones', () => {
  const codes = [
    ...[0, 1, 2, 3, 4].map((difficulty) => ({ difficulty })),
    { type: 0 },
    ...[0, 1, 2, 3, 4].map((comboStatus) => ({ comboStatus })),
    ...[0, 1, 2, 3, 4, 5].map((syncStatus) => ({ syncStatus })),
  ].map((change) => parse(response([{ ...apiSong, ...change }])).rows[0]);
  assert.deepEqual(
    codes.slice(0, 5).map((row) => row.difficulty),
    ['BASIC', 'ADVANCED', 'EXPERT', 'MASTER', 'RE:MASTER'],
  );
  assert.equal(codes[5].format, 'STD');
  assert.deepEqual(
    codes.slice(6, 11).map((row) => row.lamp),
    ['', 'FULL COMBO', 'FULL COMBO+', 'ALL PERFECT', 'ALL PERFECT+'],
  );
  assert.deepEqual(
    codes.slice(11).map((row) => row.sync),
    ['', 'SYNC PLAY', 'FS', 'FS+', 'FSD', 'FSD+'],
  );
  const { rows, coverage } = parse(response([apiSong]));
  assert.deepEqual([rows[0].achievement, rows[0].dxScore], [1005000, 1100]);
  assert.equal(rows[0].sourceSongID, 'Ab3xK9pQ');
  assert.equal(coverage, 'unknown');
  assert.equal(parse(response([{ ...apiSong, rating: 300 }])).coverage, 'partial');
  for (const change of [
    { difficulty: 6 },
    { difficulty: 1.5 },
    { type: 2 },
    { comboStatus: 5 },
    { syncStatus: -1 },
    { scoreValue: undefined },
    { scoreValue: 1010001 },
  ])
    assert.throws(() => parse(response([{ ...apiSong, ...change }])), JSON.stringify(change));
});

test('current API recent plays read details and stay observations', () => {
  const group = { cPerfect: 10, perfect: 2, great: 1, good: 0, miss: 0 };
  const { songId, songName, artist, cover, difficulty, level, levelPrecise, type, genre } = apiSong;
  const play = {
    playedAt: '2026-12-26T12:30:00.000Z',
    scoreValue: 999000,
    secondaryScore: 1000,
    comboStatus: 1,
    syncStatus: 0,
    clearStatus: 0,
    track: 1,
    song: { songId, songName, artist, cover, difficulty, level, levelPrecise, type, genre },
    details: {
      game: 'maimai',
      maxDxScore: 1500,
      playlog: {
        maxCombo: 123,
        fast: 2,
        late: 3,
        notes: { tap: group, hold: group, slide: group, touch: group, break: group },
      },
    },
  };
  const page = (value) => ({ game: 'maimai', plays: [value], totalCount: 1, hasMore: false });
  const [row] = parse(page(play)).rows;
  assert.equal(row.kind, 'observation');
  assert.equal(row.timeAchieved, Date.parse(play.playedAt));
  assert.deepEqual(
    [row.maxDxScore, row.maxCombo, row.fast, row.slow, row.pcrit, row.perfect, row.miss],
    [1500, 123, 2, 3, 50, 10, 0],
  );
  const [plain] = parse(
    page({ ...play, details: { game: 'maimai', maxDxScore: 0, playlog: null } }),
  ).rows;
  assert.equal(plain.maxDxScore, null);
  assert.equal(plain.maxCombo, undefined);
});

test('Utage is a Tomomai difficulty and no longer rejects the whole file', () => {
  for (const result of [
    parse(download([song, { ...song, difficulty: 'utage', type: 'std' }])),
    parse(response([apiSong, { ...apiSong, difficulty: 5 }])),
  ]) {
    assert.equal(result.rows.length, 1);
    assert.equal(result.excludedUtage, 1);
    assert.equal(result.coverage, 'partial');
  }
});

test('CHUNITHM responses and moved-address errors are never read as maimai scores', () => {
  assert.throws(() => parse(response([apiSong], { game: 'chunithm' })), /not from maimai/);
  assert.throws(() =>
    parse({ error: 'This endpoint moved', code: 'MOVED', location: '/api/v1/games/maimai' }),
  );
});

test('character width alone does not leave a Tomomai chart unmatched', () => {
  const chart = (chartID, title, artist = 'Artist') => ({
    chartID,
    title,
    artist,
    format: 'DX',
    difficulty: 'MASTER',
  });
  const official = (chart_id, title, artist = 'Artist') => ({
    ...chart(undefined, title, artist),
    chart_id,
  });
  const index = (catalog, ...charts) =>
    exactFileChartIndex(catalog, Object.fromEntries(charts.map((c) => [c.chartID, c])));
  const target = official('one', 'Agitation！ ～Ⅱ～');
  const source = chart('tomomai:intl:a', 'Agitation! ~II~');
  assert.equal(index([target], source).get('one')?.[0], 'tomomai:intl:a');
  // Other providers keep the exact rule, and wording still has to agree.
  assert.equal(index([target], { ...source, chartID: 'jietng:intl:a' }).size, 0);
  for (const title of ['agitation! ~II~', 'Agitation ~II~'])
    assert.equal(index([target], { ...source, title }).size, 0);
  assert.equal(index([target], { ...source, artist: 'Other' }).size, 0);
  // Two candidates on either side stay unmatched unless one is exact.
  assert.equal(index([target, official('two', 'Agitation! ～Ⅱ～')], source).size, 0);
  assert.equal(index([target], source, chart('tomomai:intl:b', 'Agitation！ ~II~')).size, 0);
  const both = index([target], source, chart('tomomai:intl:b', target.title));
  assert.equal(both.size, 1);
  assert.equal(both.get('one')?.[0], 'tomomai:intl:b');
});

test('a download and an API response for one player share one chart entry in either order', async () => {
  const named = await read(download([song]));
  const identified = await read(response([apiSong]));
  assert.notEqual(Object.keys(named.charts)[0], Object.keys(identified.charts)[0]);
  for (const [saved, incoming] of [
    [named, identified],
    [identified, named],
  ]) {
    const before = JSON.stringify(incoming);
    const aligned = await alignTomomaiCharts(core, saved, incoming);
    assert.equal(JSON.stringify(incoming), before);
    await core.validate(aligned);
    const merged = await core.merge(saved, aligned);
    assert.deepEqual(Object.keys(merged.charts), Object.keys(saved.charts));
    // The API response is the later snapshot whichever file is imported first.
    assert.deepEqual(
      [...core.current(merged).pbs.values()].map((record) => record.achievement),
      [1005000],
    );
    assert.equal(await alignTomomaiCharts(core, merged, aligned), aligned);
  }
});

test('different Tomomai IDs and ambiguous names are never joined', async () => {
  const saved = await read(response([apiSong]));
  const other = await read(response([{ ...apiSong, songId: 'Zz3xK9pQ' }]));
  assert.equal(await alignTomomaiCharts(core, saved, other), other);
  const twice = await read(response([apiSong, { ...apiSong, songId: 'Zz3xK9pQ' }]));
  const named = await read(download([song]));
  assert.equal(await alignTomomaiCharts(core, twice, named), named);
});
