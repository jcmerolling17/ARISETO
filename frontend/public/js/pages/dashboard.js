// frontend/public/js/pages/dashboard.js

import { getFarmWeather, formatClock } from '../api/weather.js';
import { ApiError, members, notifications } from '../api/client.js';
import { loadJSON } from '../utils/store.js';
import { forgetFarm, isSavedFarm, savedFarm } from '../utils/saved-farm.js';
import { roleLabel } from '../utils/roles.js';
import { answerInvitation } from './members.js';
import { messages, t } from '../i18n/i18n.js';

const WEATHER_MESSAGES = messages('dashboard');

function mountWeather(view) {
  const box = view.querySelector('[data-weather]');
  const art = box.querySelector('.weather__art');
  const field = (name) => box.querySelector(`[data-w="${name}"]`);
  let requestId = 0;

  function showMessage(message, state) {
    field('temp').textContent = '--';
    field('feels').textContent = '--°';
    field('humidity').textContent = '--%';
    field('rain').textContent = '--%';
    field('wind').textContent = '-- km/h';
    field('summary').textContent = message;
    box.dataset.state = state;
  }

  async function refresh({ retried = false } = {}) {
    const id = (requestId += 1);
    // Only a real saved farm is asked for; a missing or invalid one is looked up again.
    let farm = loadJSON('farm');
    if (!isSavedFarm(farm)) {
      try {
        farm = await savedFarm();
      } catch {
        farm = null;
      }
      if (id !== requestId) return;
    }
    field('place').textContent = farm?.farm_name
      ? [farm.farm_name, farm.municipality].filter(Boolean).join(' · ')
      : '';

    if (!isSavedFarm(farm)) {
      showMessage(WEATHER_MESSAGES.noFarm, 'empty');
      return;
    }

    box.dataset.state = 'loading';
    try {
      const w = await getFarmWeather(farm.farm_id);
      if (id !== requestId) return;
      art.dataset.kind = w.kind;
      art.dataset.daytime = w.isDay ? 'day' : 'night';
      field('temp').textContent = String(w.temp);
      field('summary').textContent = w.summary;
      field('feels').textContent = w.feelsLike == null ? '--°' : `${w.feelsLike}°`;
      field('humidity').textContent = w.humidity == null ? '--%' : `${w.humidity}%`;
      field('rain').textContent = w.rainChance == null ? '--%' : `${w.rainChance}%`;
      field('wind').textContent = w.wind == null ? '-- km/h' : `${w.wind} km/h`;
      // fetched_at is shown in Philippine time, whatever the phone's time zone.
      if (w.fetchedAt) field('place').textContent += ` · ${t('weather.updatedAt', { time: formatClock(w.fetchedAt) })}`;
      box.dataset.state = 'ready';
    } catch (err) {
      if (id !== requestId) return;
      // No longer on the remembered farm (left or removed, Phase 17B): use the current one.
      if (!retried && err instanceof ApiError && err.code === 'not_farm_member') {
        forgetFarm();
        refresh({ retried: true });
        return;
      }
      let message = WEATHER_MESSAGES.unavailable;
      if (navigator.onLine === false) message = WEATHER_MESSAGES.offline;
      else if (err instanceof ApiError && err.code === 'not_farm_member') message = WEATHER_MESSAGES.notMember;
      else if (!(err instanceof ApiError) || err.status === 404) message = WEATHER_MESSAGES.noReading;
      showMessage(message, 'error');
    }
  }

  window.addEventListener('online', () => {
    if (!view.hidden) refresh();
  });
  // A tab left open shows fresh weather when the member comes back to it.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && !view.hidden) refresh();
  });

  return { refresh };
}

function renderAvatar(view) {
  const initialEl = view.querySelector('[data-avatar-initial]');
  const iconEl = view.querySelector('.avatar__icon');
  const firstName = loadJSON('user')?.first_name?.trim();
  const initial = firstName ? firstName[0].toUpperCase() : '';
  initialEl.textContent = initial;
  initialEl.hidden = !initial;
  iconEl.style.display = initial ? 'none' : '';
}

/** The bell's unread badge from GET /notifications: a number, "9+" above 9, hidden at 0.
 *  A failed request leaves the badge as it was. */
function mountBell(view) {
  const bell = view.querySelector('[data-bell]');
  const badge = view.querySelector('[data-bell-badge]');
  let requestId = 0;

  function show(unread) {
    badge.textContent = unread > 9 ? '9+' : String(unread);
    badge.hidden = unread === 0;
    bell.setAttribute('aria-label', unread ? t('home.bellUnread', { n: unread }) : t('h.notifications'));
  }

  return {
    async refresh() {
      const id = ++requestId;
      try {
        const { unread_count: unread } = await notifications.list({ limit: 1 });
        if (id === requestId) show(unread);
      } catch {
        // Offline or signed out: keep the last count; the session handler shows Login.
      }
    },
  };
}

/**
 * Farm invitations waiting for the member's answer (Phase 17B; GET /users/me/invitations),
 * shown at the top of Home with Accept and Decline. Hidden when there are none or offline.
 */
function mountInvites(view, onAnswered) {
  const box = view.querySelector('[data-invites]');
  const tpl = view.querySelector('template[data-invite-tpl]').content.firstElementChild;
  let requestId = 0;

  function card(invitation, index) {
    const item = tpl.cloneNode(true);
    const titleId = `invite-title-${index}`;
    item.querySelector('.invite-card__title').id = titleId;
    item.setAttribute('aria-labelledby', titleId);
    item.querySelector('[data-text]').textContent = t('members.inviteText', {
      name: invitation.invited_by_name,
      farm: invitation.farm_name,
      barangay: invitation.barangay_name,
      municipality: invitation.municipality,
      role: roleLabel(invitation.role_on_farm, { invited: true }),
    });
    const buttons = item.querySelectorAll('button');
    const answer = async (action) => {
      buttons.forEach((button) => { button.disabled = true; });
      const message = await answerInvitation(invitation, action);
      buttons.forEach((button) => { button.disabled = false; });
      if (message) onAnswered();
    };
    item.querySelector('[data-accept]').addEventListener('click', () => answer('accept'));
    item.querySelector('[data-decline]').addEventListener('click', () => answer('decline'));
    return item;
  }

  return {
    async refresh() {
      const id = ++requestId;
      try {
        const invitations = (await members.mine()) ?? [];
        if (id !== requestId) return;
        box.replaceChildren(...invitations.map(card));
        box.hidden = invitations.length === 0;
      } catch {
        // Offline or signed out: leave the banner as it was.
      }
    },
  };
}

export function mountDashboardPage(router) {
  const view = document.querySelector('[data-view="home"]');
  const weather = mountWeather(view);
  const bell = mountBell(view);
  const invites = mountInvites(view, () => {
    invites.refresh();
    bell.refresh();
    weather.refresh();
  });

  router.route('home', {
    onEnter() {
      renderAvatar(view);
      bell.refresh();
      invites.refresh();
      weather.refresh();
    },
  });
}
