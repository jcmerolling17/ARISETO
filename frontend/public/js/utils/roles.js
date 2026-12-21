// frontend/public/js/utils/roles.js

import { t } from '../i18n/i18n.js';

/**
 * The label of a role on a farm (FARM_ASSIGNMENT.role_on_farm, Phase 17B). An invitation to
 * be an owner is shown as "Co-owner"; operator and tenant are kept in the database but never
 * offered.
 */
export function roleLabel(role, { invited = false } = {}) {
  if (role === 'owner') return t(invited ? 'members.role.coOwner' : 'members.role.owner');
  return t(`members.role.${role}`);
}
