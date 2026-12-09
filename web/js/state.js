/**
 * Shared application state.
 *
 * Small enough to be a plain object with a subscribe list — a state library
 * here would be more code than the state it manages. What it does buy is a
 * single place that knows the catalogue and the farmer's current lot, so the
 * five views stay consistent with each other without talking to each other.
 *
 * @module state
 */

const listeners = new Set();

export const state = {
  /** @type {Object|null} */ meta: null,
  /** @type {Array} */ commodities: [],
  /** @type {Array} */ markets: [],
  /** @type {Object|null} */ lastComparison: null,
  /** The lot the farmer is currently working with, shared across views. */
  lot: {
    commodityId: 'onion',
    grade: 'Grade A',
    quantity: 45,
    originId: 'lasalgaon',
    maxDistanceKm: 400,
  },
  online: navigator.onLine,
};

/** Merge a patch into state and notify subscribers. */
export function update(patch) {
  Object.assign(state, patch);
  for (const listener of listeners) listener(state);
}

/** Merge a patch into `state.lot`. */
export function updateLot(patch) {
  state.lot = { ...state.lot, ...patch };
  for (const listener of listeners) listener(state);
}

export function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Look up a commodity card by id. */
export function commodity(id) {
  return state.commodities.find((entry) => entry.commodity.id === id) ?? null;
}

/** Grades currently quoted for a commodity. */
export function gradesFor(id) {
  return commodity(id)?.grades ?? [];
}

/** Look up a market by id. */
export function market(id) {
  return state.markets.find((entry) => entry.id === id) ?? null;
}

/** The commodity's name in the active language, falling back to English. */
export function commodityName(entry, language) {
  if (!entry) return '';
  const record = entry.commodity ?? entry;
  return record.names?.[language] || record.name_en;
}
