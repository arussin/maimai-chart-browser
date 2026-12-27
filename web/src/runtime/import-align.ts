import type { PlayerDataset } from '../domain/player-data';
import { exactIdentity } from '../domain/import-identities';
import { isTomomaiNamedSong } from '../domain/import-official';
import type { createPlayerDataCore } from '../views/player-data-core';

/**
 * Tomomai's own JSON download has no chart IDs; its API responses do. When one
 * player imports both, keep the chart ID already saved so a chart never becomes
 * two entries. Only an ID/no-ID pair with the same complete, unique metadata is
 * joined: two different Tomomai IDs always stay separate.
 */
export async function alignTomomaiCharts(
  core: Pick<ReturnType<typeof createPlayerDataCore>, 'digest'>,
  saved: PlayerDataset,
  incoming: PlayerDataset,
): Promise<PlayerDataset> {
  const unique = (charts: PlayerDataset['charts']) => {
    const index = new Map<string, string | null>();
    for (const [id, chart] of Object.entries(charts)) {
      const identity = exactIdentity(chart);
      if (identity) index.set(identity, index.has(identity) ? null : id);
    }
    return index;
  };
  const known = unique(saved.charts),
    renamed = new Map<string, string>();
  for (const [identity, id] of unique(incoming.charts)) {
    const target = known.get(identity);
    if (
      id &&
      target &&
      id !== target &&
      !Object.hasOwn(incoming.charts, target) &&
      isTomomaiNamedSong(incoming.charts[id].songID) !==
        isTomomaiNamedSong(saved.charts[target].songID)
    )
      renamed.set(id, target);
  }
  if (!renamed.size) return incoming;

  const refs = new Map<string, string>(),
    snapshotIDs = new Map<string, string>();
  const result: PlayerDataset = {
    ...incoming,
    charts: {},
    records: {},
    plays: {},
    snapshots: {},
    captures: {},
  };
  for (const [id, chart] of Object.entries(incoming.charts)) {
    const target = renamed.get(id);
    result.charts[target ?? id] = target
      ? { ...chart, chartID: target, songID: saved.charts[target].songID }
      : chart;
  }
  for (const [ref, record] of Object.entries(incoming.records)) {
    const target = renamed.get(record.chartID);
    const next = target ? { ...record, chartID: target } : record;
    const nextRef = target ? await core.digest(next) : ref;
    refs.set(ref, nextRef);
    result.records[nextRef] = next;
  }
  for (const [id, ref] of Object.entries(incoming.plays)) result.plays[id] = refs.get(ref) ?? ref;
  for (const [id, snapshot] of Object.entries(incoming.snapshots)) {
    const next = {
      ...snapshot,
      pbs: Object.fromEntries(
        Object.entries(snapshot.pbs).map(([chartID, ref]) => [
          renamed.get(chartID) ?? chartID,
          refs.get(ref) ?? ref,
        ]),
      ),
    };
    const nextID = await core.digest(next);
    snapshotIDs.set(id, nextID);
    result.snapshots[nextID] = next;
  }
  for (const capture of Object.values(incoming.captures)) {
    const next = {
      ...capture,
      snapshotIDs: capture.snapshotIDs.map((id) => snapshotIDs.get(id) ?? id),
    };
    result.captures[await core.digest(next)] = next;
  }
  const { revision: _, ...body } = result;
  result.revision = await core.digest(body);
  return result;
}
