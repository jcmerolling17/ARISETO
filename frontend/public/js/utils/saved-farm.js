// frontend/public/js/utils/saved-farm.js

import { farms } from '../api/client.js';
import { loadJSON, removeJSON, saveJSON } from './store.js';

/** True for a farm saved by login or farm setup: a positive whole farm_id. */
export function isSavedFarm(farm) {
  return Number.isInteger(farm?.farm_id) && farm.farm_id > 0;
}

/** Remembers the current farm on this phone (Phase 17B: a member can be on several farms). */
export function rememberFarm(farm) {
  saveJSON('farm', {
    farm_id: farm.farm_id,
    farm_name: farm.farm_name,
    barangay_name: farm.barangay_name,
    municipality: farm.municipality,
  });
}

/** Forgets the current farm, e.g. after leaving it; the next screen picks the first farm. */
export function forgetFarm() {
  removeJSON('farm');
}

/**
 * The current farm from a GET /farms list: the farm remembered on this phone while the member
 * is still on it, otherwise the first farm (oldest first), which is then remembered. Null
 * when the member has no farm. Joining another farm never changes the current farm.
 */
export function pickCurrentFarm(list) {
  const all = Array.isArray(list) ? list : [];
  const saved = loadJSON('farm');
  const farm = all.find((f) => f.farm_id === saved?.farm_id) ?? all[0] ?? null;
  if (!farm) {
    forgetFarm();
    return null;
  }
  rememberFarm(farm);
  return farm;
}

/**
 * The farm remembered on this device. When it is missing or not a real farm (a farm_id of 0
 * left by an earlier version of the app), the member's current farm is looked up again with
 * GET /farms and remembered, so no screen ever asks for a farm that doesn't exist.
 * Resolves to null when the member has no farm yet.
 */
export async function savedFarm() {
  const saved = loadJSON('farm');
  if (isSavedFarm(saved)) return saved;
  const farm = pickCurrentFarm(await farms.list());
  return farm ? loadJSON('farm') : null;
}
