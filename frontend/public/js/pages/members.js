// frontend/public/js/pages/members.js

/**
 * Farm members (Phase 17B):
 *  - Join a farm: a member who works on someone's farm sees their own mobile number to give
 *    the owner (GET /users/me).
 *  - Farm members (owners only): the current farm's members and pending invitations
 *    (GET /farms/{farm_id}/members), Remove (DELETE /farms/{farm_id}/members/{user_id}) and
 *    Cancel invitation (DELETE /farm-invitations/{id}).
 *  - Add member: invite by mobile number as Worker or Co-owner (POST /farms/{farm_id}/invitations).
 * Invitations are answered on Home and in Notifications (answerInvitation below). Everything
 * here needs internet; owners never see members' mobile numbers.
 */
import { ApiError, farms, members as api, users } from '../api/client.js';
import { normalizeMobile, isValidMobile } from './login.js';
import { forgetFarm, pickCurrentFarm } from '../utils/saved-farm.js';
import { roleLabel } from '../utils/roles.js';
import { confirmAction, closeConfirm } from '../utils/confirm-dialog.js';
import { showToast } from '../utils/toast.js';
import { isOffline } from '../utils/offline-ui.js';
import {
  setFieldError,
  clearFieldErrors,
  setStatus,
  setBusy,
  bindLiveErrorClearing,
} from '../utils/form.js';
import { loadJSON } from '../utils/store.js';
import { hasText, messages, t } from '../i18n/i18n.js';

const MESSAGES = messages('members');

/** '0917 555 0001' from '+639175550001'; other values as they are. */
export function localMobile(mobile) {
  const match = /^\+63(\d{3})(\d{3})(\d{4})$/.exec(mobile ?? '');
  return match ? `0${match[1]} ${match[2]} ${match[3]}` : mobile ?? '';
}

/** 'Dec 21, 2026' in Philippine time, kept on one line. */
export function memberDate(iso) {
  return new Date(iso)
    .toLocaleDateString('en-PH', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'Asia/Manila' })
    .replace(/ /g, '\u00a0');
}

function initials(name) {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join('').toUpperCase();
}

function isSessionEnd(err) {
  return err instanceof ApiError && err.sessionEnded;
}

/** The message for a failed member action: offline, a known code, or a general one. */
function errorMessage(err) {
  if (isOffline(err) || navigator.onLine === false) return MESSAGES.needsInternet;
  const code = err instanceof ApiError ? err.code : null;
  if (code === 'farm_full') return t('members.farm_full', { n: err.details?.detail?.max_members ?? 20 });
  if (code === 'invitation_expired' || code === 'invitation_not_pending' || code === 'invitation_not_found') {
    return MESSAGES.invalid;
  }
  return code && hasText(`members.${code}`) ? t(`members.${code}`) : MESSAGES.failed;
}

/**
 * Accept or decline an invitation (Home banner and Notifications). Decline asks first.
 * Accepting a first farm makes it the current farm; otherwise the current farm stays.
 * Resolves to the shown message, or null when the member cancelled or the session ended.
 */
export async function answerInvitation(invitation, action) {
  if (navigator.onLine === false) {
    showToast(MESSAGES.needsInternet);
    return null;
  }
  if (action === 'decline') {
    const ok = await confirmAction({
      title: t('members.declineConfirm', { farm: invitation.farm_name }),
      confirm: MESSAGES.decline,
      danger: true,
    });
    if (!ok) return null;
  }
  try {
    if (action === 'accept') {
      const hadFarm = Boolean(loadJSON('farm'));
      const answer = await api.accept(invitation.invitation_id);
      const current = pickCurrentFarm(await farms.list());
      const switched = !hadFarm || current?.farm_id === answer.farm_id;
      const message = switched
        ? t('members.joinedFarm', { farm: invitation.farm_name })
        : t('members.joinedSwitch', { farm: invitation.farm_name });
      showToast(message);
      return message;
    }
    await api.decline(invitation.invitation_id);
    showToast(MESSAGES.declined);
    return MESSAGES.declined;
  } catch (err) {
    if (isSessionEnd(err)) return null;
    const message = errorMessage(err);
    showToast(message);
    return message;
  }
}

/** The member leaves the farm (Profile). Resolves true when they left. */
export async function leaveFarm(farm) {
  if (navigator.onLine === false) {
    showToast(MESSAGES.needsInternet);
    return false;
  }
  const ok = await confirmAction({
    title: t('members.leaveConfirm', { farm: farm.farm_name }),
    text: MESSAGES.leaveText,
    confirm: MESSAGES.leave,
    danger: true,
  });
  if (!ok) return false;
  try {
    await api.leave(farm.farm_id);
    if (loadJSON('farm')?.farm_id === farm.farm_id) forgetFarm();
    showToast(t('members.left', { farm: farm.farm_name }));
    return true;
  } catch (err) {
    if (!isSessionEnd(err)) showToast(errorMessage(err));
    return false;
  }
}

/* ---------- Join a farm ---------- */

function mountJoin(router) {
  const view = document.querySelector('[data-view="join-farm"]');
  const mobile = view.querySelector('[data-own-mobile]');
  view.querySelector('[data-go-home]').addEventListener('click', () => router.navigate('home'));

  router.route('join-farm', {
    async onEnter() {
      mobile.textContent = '';
      try {
        const me = await users.me();
        mobile.textContent = localMobile(me.mobile_no);
      } catch {
        mobile.textContent = '';
      }
    },
  });
}

/* ---------- Farm members ---------- */

function mountList(router) {
  const view = document.querySelector('[data-view="farm-members"]');
  const content = view.querySelector('[data-content]');
  const list = view.querySelector('[data-member-list]');
  const pendingSection = view.querySelector('[data-pending-section]');
  const pendingList = view.querySelector('[data-pending-list]');
  const farmName = view.querySelector('[data-farm-name]');
  const memberTpl = view.querySelector('template[data-member-tpl]').content.firstElementChild;
  const pendingTpl = view.querySelector('template[data-pending-tpl]').content.firstElementChild;
  let farm = null;
  let requestId = 0;

  function memberRow(member) {
    const row = memberTpl.cloneNode(true);
    row.querySelector('[data-initials]').textContent = initials(member.name);
    row.querySelector('[data-name]').textContent = member.name;
    row.querySelector('[data-you]').hidden = !member.is_me;
    const role = row.querySelector('[data-role]');
    role.textContent = roleLabel(member.role_on_farm);
    role.dataset.role = member.role_on_farm;
    row.querySelector('[data-joined]').textContent = t('members.joined', { date: memberDate(member.joined_at) });
    const remove = row.querySelector('[data-remove]');
    remove.hidden = member.is_me;
    remove.setAttribute('aria-label', t('members.removeConfirm', { name: member.name, farm: farm.farm_name }));
    remove.addEventListener('click', () => removeMember(member));
    return row;
  }

  function pendingRow(invitation) {
    const row = pendingTpl.cloneNode(true);
    const number = localMobile(invitation.mobile_no);
    row.querySelector('[data-mobile]').textContent = number;
    const role = row.querySelector('[data-role]');
    role.textContent = roleLabel(invitation.role_on_farm, { invited: true });
    role.dataset.role = invitation.role_on_farm;
    row.querySelector('[data-expires]').textContent = t('members.expires', { date: memberDate(invitation.expires_at) });
    const cancel = row.querySelector('[data-cancel]');
    cancel.setAttribute('aria-label', t('members.cancelConfirm', { number }));
    cancel.addEventListener('click', () => cancelInvitation(invitation, number));
    return row;
  }

  async function load() {
    const id = ++requestId;
    try {
      const data = await api.list(farm.farm_id);
      if (id !== requestId) return;
      list.replaceChildren(...data.members.map(memberRow));
      pendingList.replaceChildren(...data.invitations.map(pendingRow));
      pendingSection.hidden = data.invitations.length === 0;
      content.hidden = false;
    } catch (err) {
      if (id !== requestId || isSessionEnd(err)) return;
      content.hidden = true;
      if (err instanceof ApiError && (err.code === 'not_farm_owner' || err.code === 'not_farm_member')) {
        router.navigate('profile', { replace: true });
        return;
      }
      setStatus(view, isOffline(err) ? MESSAGES.needsInternet : MESSAGES.loadFailed, 'error');
    }
  }

  async function removeMember(member) {
    setStatus(view, '');
    const ok = await confirmAction({
      title: t('members.removeConfirm', { name: member.name, farm: farm.farm_name }),
      text: MESSAGES.removeText,
      confirm: MESSAGES.remove,
      danger: true,
    });
    if (!ok) return;
    try {
      await api.remove(farm.farm_id, member.user_id);
      showToast(t('members.removed', { name: member.name }));
    } catch (err) {
      if (isSessionEnd(err)) return;
      setStatus(view, errorMessage(err), 'error');
    }
    load();
  }

  async function cancelInvitation(invitation, number) {
    setStatus(view, '');
    const ok = await confirmAction({
      title: t('members.cancelConfirm', { number }),
      confirm: MESSAGES.cancelInvite,
      danger: true,
    });
    if (!ok) return;
    try {
      await api.cancel(invitation.invitation_id);
      showToast(MESSAGES.cancelled);
    } catch (err) {
      if (isSessionEnd(err)) return;
      setStatus(view, errorMessage(err), 'error');
    }
    load();
  }

  view.querySelector('[data-add]').addEventListener('click', () => {
    if (farm) router.navigate('farm-member-add', { state: { farm } });
  });

  router.route('farm-members', {
    async onEnter({ state } = {}) {
      setStatus(view, '');
      content.hidden = true;
      farmName.textContent = '';
      if (navigator.onLine === false) {
        setStatus(view, MESSAGES.needsInternet, 'error');
        return;
      }
      try {
        farm = pickCurrentFarm(await farms.list());
      } catch (err) {
        if (!isSessionEnd(err)) setStatus(view, MESSAGES.loadFailed, 'error');
        return;
      }
      if (farm?.role_on_farm !== 'owner') {
        router.navigate('profile', { replace: true });
        return;
      }
      farmName.textContent = farm.farm_name;
      if (state?.message) setStatus(view, state.message, 'success');
      load();
    },
    onLeave() {
      requestId += 1;
      closeConfirm();
    },
  });
}

/* ---------- Add member ---------- */

function mountAdd(router) {
  const view = document.querySelector('[data-view="farm-member-add"]');
  const form = view.querySelector('#member-add-form');
  const mobile = form.elements.mobile_no;
  let farm = null;
  bindLiveErrorClearing(form);

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (form.getAttribute('aria-busy') === 'true' || !farm) return;
    clearFieldErrors(form);
    setStatus(view, '');
    const number = normalizeMobile(mobile.value);
    if (!mobile.value.trim()) {
      setFieldError(mobile, t('account.mobileRequired'));
      mobile.focus();
      return;
    }
    if (!isValidMobile(number)) {
      setFieldError(mobile, t('account.mobileInvalid'));
      mobile.focus();
      return;
    }
    if (navigator.onLine === false) {
      setStatus(view, MESSAGES.needsInternet, 'error');
      return;
    }
    const role = form.elements.role_on_farm.value;
    if (role === 'owner') {
      const ok = await confirmAction({
        title: t('members.coOwnerConfirm', { number: localMobile(number) }),
        confirm: MESSAGES.send,
      });
      if (!ok) return;
    }
    setBusy(form, true);
    try {
      await api.invite(farm.farm_id, { mobile_no: number, role_on_farm: role });
      router.navigate('farm-members', { replace: true, state: { message: MESSAGES.sent } });
    } catch (err) {
      if (isSessionEnd(err)) return;
      const code = err instanceof ApiError ? err.code : null;
      if (code === 'own_number' || code === 'cannot_invite' || code === 'already_member' || code === 'already_invited') {
        setFieldError(mobile, errorMessage(err));
        mobile.focus();
      } else {
        setStatus(view, errorMessage(err), 'error');
      }
    } finally {
      setBusy(form, false);
    }
  });

  router.route('farm-member-add', {
    guard: ({ state }) => (state?.farm ? undefined : 'farm-members'),
    onEnter({ state } = {}) {
      farm = state.farm;
      form.reset();
      clearFieldErrors(form);
      setStatus(view, '');
    },
    onLeave() {
      closeConfirm();
    },
  });
}

export function mountMemberPages(router) {
  mountJoin(router);
  mountList(router);
  mountAdd(router);
}
