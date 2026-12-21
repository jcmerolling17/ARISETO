// frontend/public/js/pages/profile.js

import { CROPS } from '../data/farm-options.js';
import { auth, farms, users, ApiError } from '../api/client.js';
import { setStatus } from '../utils/form.js';
import { removeJSON } from '../utils/store.js';
import { showToast } from '../utils/toast.js';
import { rememberUser } from '../utils/session.js';
import { clearOfflineData } from '../utils/offline-store.js';
import { myQueuedItems } from '../utils/sync.js';
import { pickCurrentFarm, rememberFarm } from '../utils/saved-farm.js';
import { roleLabel } from '../utils/roles.js';
import { leaveFarm } from './members.js';
import { messages, t } from '../i18n/i18n.js';

const MESSAGES = messages('profile');

/** '+63 917 123 4567' from '+639171234567'. */
function formatMobile(mobile) {
  const match = /^\+63(\d{3})(\d{3})(\d{4})$/.exec(mobile ?? '');
  return match ? `+63 ${match[1]} ${match[2]} ${match[3]}` : mobile ?? '';
}

function formatHectares(value) {
  return `${Number(value).toLocaleString('en-PH', { maximumFractionDigits: 4 })} ha`;
}

/** 'October 28, 2026' in Philippine time, whatever the phone's time zone. */
function formatDay(value) {
  return new Date(value).toLocaleDateString('en-PH', {
    month: 'long', day: 'numeric', year: 'numeric', timeZone: 'Asia/Manila',
  });
}

export function mountProfilePage(router) {
  const view = document.querySelector('[data-view="profile"]');
  const plotList = view.querySelector('[data-plot-list]');
  const plotsEmpty = view.querySelector('[data-plots-empty]');
  const addPlot = view.querySelector('[data-add-plot]');
  const deletionRow = view.querySelector('[data-request-deletion]');
  const deletionHint = view.querySelector('[data-deletion-hint]');
  const tpl = view.querySelector('template[data-plot-tpl]').content.firstElementChild;

  const farmCard = view.querySelector('[data-farm-card]');
  const switchButton = view.querySelector('[data-switch-farm]');
  const switchDialog = view.querySelector('[data-switch-dialog]');
  let firstFarm = null; // the current farm (Phase 17B: chosen with Switch farm)
  let farmList = [];
  let requestId = 0;

  function renderOnline() {
    const offline = navigator.onLine === false;
    const status = view.querySelector('[data-online]');
    status.classList.toggle('is-offline', offline);
    status.querySelector('[data-online-title]').textContent = offline ? MESSAGES.offline : MESSAGES.online;
  }

  function renderDeletion(requestedAt) {
    deletionHint.textContent = requestedAt ? MESSAGES.deletionRequested(formatDay(requestedAt)) : MESSAGES.deletionHint;
    deletionRow.setAttribute('aria-disabled', String(Boolean(requestedAt)));
  }

  function renderUser(user) {
    view.querySelector('[data-initials]').textContent = `${user.first_name[0] ?? ''}${user.last_name[0] ?? ''}`.toUpperCase();
    view.querySelector('[data-full-name]').textContent = `${user.first_name} ${user.last_name}`;
    view.querySelectorAll('[data-mobile]').forEach((el) => { el.textContent = formatMobile(user.mobile_no); });
    renderDeletion(user.deletion_requested_at);
  }

  /**
   * The current farm, the member's role on it and, for a worker, its owners (Phase 17B).
   * Farm members is for owners; Leave this farm for workers, and for an owner when the farm
   * has another owner. Switch farm shows with two or more farms.
   */
  function renderFarm(farm) {
    farmCard.hidden = !farm;
    view.querySelector('[data-members-row]').hidden = farm?.role_on_farm !== 'owner';
    const owners = farm?.owner_names ?? [];
    view.querySelector('[data-leave-row]').hidden = !farm || (farm.role_on_farm === 'owner' && owners.length < 2);
    switchButton.hidden = farmList.length < 2;
    if (!farm) return;
    view.querySelector('[data-farm-name]').textContent = t('members.farmRole', {
      farm: farm.farm_name,
      role: roleLabel(farm.role_on_farm),
    });
    const ownersLine = view.querySelector('[data-farm-owners]');
    ownersLine.hidden = farm.role_on_farm === 'owner';
    if (owners.length === 0) ownersLine.textContent = t('members.noOwner');
    else if (owners.length === 1) ownersLine.textContent = `${t('members.role.owner')}: ${owners[0]}`;
    else ownersLine.textContent = t('members.ownersLabel', { names: owners.join(', ') });
  }

  /** The current farm (GET /farms) and its fields from GET /farms/{farm_id}/fields. */
  function renderPlots(farm, fields) {
    const active = fields.filter((field) => field.current_cycle?.status === 'active').length;
    const plotCount = view.querySelector('[data-plot-count]');
    plotCount.textContent = active === 1 ? t('profile.activePlot') : t('profile.activePlots', { n: active });
    plotCount.hidden = active === 0;
    addPlot.hidden = farm?.role_on_farm !== 'owner';
    view.querySelector('[data-farm-report]').hidden = farm?.role_on_farm !== 'owner';

    plotList.replaceChildren(...fields.map((field) => {
      const card = tpl.cloneNode(true);
      const cycle = field.current_cycle;
      const crop = CROPS.find((c) => c.label === cycle?.crop_name);
      card.querySelector('[data-crop-icon]').setAttribute('href', `#${crop?.icon ?? 'icon-seeds'}`);
      card.querySelector('[data-name]').textContent = field.field_name;
      card.querySelector('[data-meta]').textContent = [cycle?.crop_name ?? t('profile.notPlanted'), formatHectares(field.area_ha)].join(' · ');
      card.querySelector('[data-place]').textContent = farm.barangay_name;
      card.querySelector('[data-edit]').setAttribute('aria-label', t('setup.editNamed', { name: field.field_name }));
      card.querySelector('[data-remove]').setAttribute('aria-label', t('setup.removeNamed', { name: field.field_name }));
      // Only owners change plots; a worker sees the plots without the edit and remove buttons.
      card.querySelector('[data-edit]').hidden = farm?.role_on_farm !== 'owner';
      card.querySelector('[data-remove]').hidden = farm?.role_on_farm !== 'owner';
      return card;
    }));
    plotsEmpty.hidden = fields.length > 0;
  }

  async function render() {
    const id = ++requestId;
    setStatus(view, '');
    renderOnline();
    try {
      const [user, list] = await Promise.all([users.me(), farms.list()]);
      const farm = pickCurrentFarm(list);
      const fields = farm ? await farms.fields(farm.farm_id) : [];
      if (id !== requestId) return;
      firstFarm = farm;
      farmList = Array.isArray(list) ? list : [];
      rememberUser(user);
      renderUser(user);
      renderFarm(farm);
      renderPlots(farm, fields ?? []);
      view.querySelector('[data-past-harvests]').hidden = !farmList.some((f) => f.role_on_farm === 'owner');
    } catch (err) {
      if (id !== requestId || (err instanceof ApiError && err.sessionEnded)) return;
      setStatus(view, MESSAGES.loadFailed, 'error');
    }
  }

  addPlot.addEventListener('click', () => {
    if (firstFarm) router.navigate('add-plot', { state: { farm: firstFarm } });
  });

  // Switch farm: every screen then shows the chosen farm (it is remembered on this phone).
  switchButton.addEventListener('click', () => {
    const options = view.querySelector('[data-farm-options]');
    options.replaceChildren(...farmList.map((farm) => {
      const option = document.createElement('button');
      option.type = 'submit';
      option.value = String(farm.farm_id);
      option.className = 'farm-option';
      option.textContent = t('members.farmRole', { farm: farm.farm_name, role: roleLabel(farm.role_on_farm) });
      if (farm.farm_id === firstFarm?.farm_id) option.setAttribute('aria-current', 'true');
      return option;
    }));
    switchDialog.returnValue = '';
    switchDialog.addEventListener('close', () => {
      const chosen = farmList.find((farm) => String(farm.farm_id) === switchDialog.returnValue);
      if (!chosen || chosen.farm_id === firstFarm?.farm_id) return;
      rememberFarm(chosen);
      showToast(t('members.nowShowing', { farm: chosen.farm_name }));
      render();
    }, { once: true });
    switchDialog.showModal();
  });

  view.querySelector('[data-leave-farm]').addEventListener('click', async () => {
    if (firstFarm && (await leaveFarm(firstFarm))) render();
  });

  // The admin deactivates the account and removes personal details; farm records are kept.
  deletionRow.addEventListener('click', async () => {
    if (deletionRow.getAttribute('aria-disabled') === 'true') return;
    if (!window.confirm(MESSAGES.deletionConfirm)) return;
    try {
      const result = await users.requestDeletion();
      renderDeletion(result.deletion_requested_at);
      showToast(MESSAGES.deletionSent);
    } catch (err) {
      if (!(err instanceof ApiError && err.sessionEnded)) setStatus(view, MESSAGES.deletionFailed, 'error');
    }
  });

  // Log out for real: forget the session token, the saved user and farm, and the phone's
  // offline data (queue and saved answers), then go to Login. Waiting changes are lost, so ask.
  view.querySelector('[data-logout]').addEventListener('click', async () => {
    const waiting = (await myQueuedItems()).length;
    if (waiting && !window.confirm(MESSAGES.logoutWaiting(waiting))) return;
    await clearOfflineData();
    auth.logout();
    removeJSON('user');
    removeJSON('farm');
    router.navigate('login', { replace: true, state: { message: MESSAGES.loggedOut, tone: 'success' } });
  });

  // Install app: shown only when the browser offers to install (Chrome on Android, Edge).
  const installRow = view.querySelector('[data-install-app]');
  let installPrompt = null;
  window.addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault();
    installPrompt = event;
    installRow.hidden = false;
  });
  window.addEventListener('appinstalled', () => {
    installPrompt = null;
    installRow.hidden = true;
  });
  installRow.addEventListener('click', async () => {
    if (!installPrompt) return;
    const prompt = installPrompt;
    installPrompt = null;
    installRow.hidden = true;
    await prompt.prompt();
  });

  window.addEventListener('online', () => { if (!view.hidden) renderOnline(); });
  window.addEventListener('offline', () => { if (!view.hidden) renderOnline(); });

  router.route('profile', {
    onEnter({ state } = {}) {
      render();
      // A message from Edit Profile, Change Password, or Add Plot.
      if (state?.message) setStatus(view, state.message, 'success');
    },
    onLeave() {
      if (switchDialog.open) switchDialog.close();
    },
  });
}
