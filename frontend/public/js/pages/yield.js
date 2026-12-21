// frontend/public/js/pages/yield.js

import { sampleFarm } from '../data/sample-farm.js';
import { sampleYield } from '../data/sample-yield.js';
import { sampleExpenses } from '../data/sample-expenses.js';
import { currentCycle, fieldLabel, formatPeso, formatPesoShort } from '../utils/farm.js';
import { formatShortDate, philippineToday } from '../utils/dates.js';
import { hasText, t } from '../i18n/i18n.js';

/**
 * Yield Estimation. The module needs past MPMPC harvest records, so the screen says it isn't
 * available yet. "See a demo with sample data" shows the pre-Phase-14 design with its sample
 * data (js/data/sample-*.js) under a permanent "Demo only" banner. The demo makes no API
 * call, so it also works offline.
 */

const SVG_NS = 'http://www.w3.org/2000/svg';
const CHART = { width: 320, height: 180, left: 36, right: 16, top: 24, bottom: 30 };

// Sample seed types, crop health and soil types, shown through t('yield.seed.…') and the like.
const SEED_TYPES = ['hybrid', 'certified', 'inbred'];
const HEALTH = {
  healthy: { key: 'healthy', warn: false },
  leaf_blight: { key: 'leafBlight', warn: true },
};

/** Rain since planting, as mm per week: under 20 is low, over 80 is heavy. */
function rainLabel(rainfallMm, days) {
  if (!days) return t('yield.rain.noData');
  const perWeek = rainfallMm / (days / 7);
  if (perWeek < 20) return t('yield.rain.low');
  if (perWeek > 80) return t('yield.rain.heavy');
  return t('yield.rain.adequate');
}

/** A sample soil type in the current language ('Loam' when there is no Filipino word). */
function soilLabel(type) {
  return hasText(`yield.soil.${type}`) ? t(`yield.soil.${type}`) : type[0].toUpperCase() + type.slice(1);
}

function formatTons(value) {
  return value.toLocaleString('en-PH', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/** Latest sample estimate of a cycle and its expected value (predicted_total_t × farm-gate price), or null. */
function latestEstimate(yieldData, cycle) {
  const rows = yieldData.estimates.filter((e) => e.cycle_id === cycle.cycle_id);
  if (!rows.length) return null;
  const latest = rows.reduce((a, b) => (a.created_at > b.created_at ? a : b));
  const price = yieldData.farmgate_prices.find((p) => p.crop_name === cycle.crop_name)?.price_php_per_kg;
  return { ...latest, expected_value_php: price == null ? null : latest.predicted_total_t * 1000 * price };
}

function svg(name, attrs, text) {
  const el = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, String(value));
  if (text != null) el.textContent = text;
  return el;
}

export function mountYieldPage(router) {
  const view = document.querySelector('[data-view="yield"]');
  const defaultPanel = view.querySelector('[data-yield-default]');
  const demoPanel = view.querySelector('[data-yield-demo]');
  const demoHeader = view.querySelectorAll('[data-demo-only]');
  const picker = view.querySelector('[data-yield-field]');
  const chart = view.querySelector('[data-history-chart]');
  const tpl = view.querySelector('template[data-factor-tpl]').content.firstElementChild;
  let fieldId = null;

  /** Shows the demo or the default message; focus moves only when the member switched. */
  function showDemo(on, { focus = false } = {}) {
    defaultPanel.hidden = on;
    demoPanel.hidden = !on;
    demoHeader.forEach((el) => { el.hidden = !on; });
    if (on) render();
    if (!focus) return;
    (on ? demoPanel.querySelector('[data-demo-banner]') : defaultPanel.querySelector('[data-demo-open]'))
      .focus({ preventScroll: true });
    view.closest('.viewport')?.scrollTo?.(0, 0);
    window.scrollTo(0, 0);
  }

  function renderFactors(estimate) {
    const f = estimate.input_features;
    const spent = sampleExpenses.expenses
      .filter((e) => e.cycle_id === estimate.cycle_id)
      .reduce((sum, e) => sum + e.amount_php, 0);
    const health = HEALTH[f.crop_health] ?? HEALTH.healthy;
    const factors = [
      { icon: 'icon-seeds', name: t('category.Seeds'), value: `${f.seed_kg} kg`, note: SEED_TYPES.includes(f.seed_type) ? t(`yield.seed.${f.seed_type}`) : f.seed_type },
      { icon: 'icon-fertilizer', name: t('category.Fertilizer'), value: t('yield.sacks', { n: f.fertilizer_sacks }), note: f.fertilizer_sacks ? t('yield.applied') : t('yield.notApplied') },
      { icon: 'icon-weather', name: t('yield.factor.weather'), value: rainLabel(f.rainfall_mm, f.days_after_planting), note: t('yield.rainSince', { mm: f.rainfall_mm }) },
      { icon: 'icon-leaf', name: t('yield.factor.health'), value: t(`yield.health.${health.key}`), note: t(`yield.health.${health.key}Note`), warn: health.warn },
      { icon: 'icon-soil', name: t('yield.factor.soil'), value: soilLabel(f.soil_type), note: t('yield.soilType') },
      { icon: 'icon-wallet', name: t('report.expenses'), value: formatPeso(spent), note: t('yield.seasonSoFar') },
    ];
    view.querySelector('[data-factors]').replaceChildren(...factors.map((factor) => {
      const item = tpl.cloneNode(true);
      item.classList.toggle('factor--warn', Boolean(factor.warn));
      item.querySelector('[data-icon]').setAttribute('href', `#${factor.icon}`);
      item.querySelector('[data-name]').textContent = factor.name;
      item.querySelector('[data-value]').textContent = factor.value;
      item.querySelector('[data-note]').textContent = factor.note;
      return item;
    }));
  }

  /** Line chart of predicted_total_t, one point per estimate, x by date. */
  function renderHistory(estimates) {
    const rows = [...estimates].sort((a, b) => a.created_at.localeCompare(b.created_at));
    const times = rows.map((r) => new Date(r.created_at).getTime());
    const values = rows.map((r) => r.predicted_total_t);
    const top = Math.max(1, Math.ceil(Math.max(...values) * 1.25));
    const plotW = CHART.width - CHART.left - CHART.right;
    const plotH = CHART.height - CHART.top - CHART.bottom;
    const span = times[times.length - 1] - times[0];
    const x = (t) => CHART.left + (span ? ((t - times[0]) / span) * plotW : plotW / 2);
    const y = (v) => CHART.top + plotH - (v / top) * plotH;

    const parts = [];
    for (let i = 0; i <= 4; i += 1) {
      const v = (top / 4) * i;
      parts.push(svg('line', { x1: CHART.left, x2: CHART.width - CHART.right, y1: y(v), y2: y(v), class: 'history-chart__grid' }));
      parts.push(svg('text', { x: CHART.left - 6, y: y(v) + 4, 'text-anchor': 'end', class: 'history-chart__axis' }, Number(v.toFixed(1))));
    }
    const points = rows.map((r, i) => `${x(times[i])},${y(values[i])}`).join(' ');
    parts.push(svg('polyline', { points, class: 'history-chart__line' }));
    // Edge date labels hug the chart sides so they are not cut off.
    const anchorFor = (i) => {
      if (rows.length === 1) return 'middle';
      if (i === 0) return 'start';
      return i === rows.length - 1 ? 'end' : 'middle';
    };
    rows.forEach((r, i) => {
      const cx = x(times[i]);
      parts.push(svg('circle', { cx, cy: y(values[i]), r: 4.5, class: 'history-chart__dot' }));
      parts.push(svg('text', { x: cx, y: y(values[i]) - 10, 'text-anchor': 'middle', class: 'history-chart__value' }, `${formatTons(values[i])} t`));
      parts.push(svg('text', { x: cx, y: CHART.height - 8, 'text-anchor': anchorFor(i), class: 'history-chart__axis' }, formatShortDate(philippineToday(new Date(r.created_at)))));
    });
    chart.replaceChildren(...parts);
    chart.setAttribute('aria-label', t('yield.chartLabel', { points: rows.map((r) => t('yield.chartPoint', { date: formatShortDate(philippineToday(new Date(r.created_at))), tons: formatTons(r.predicted_total_t) })).join('; ') }));
  }

  function render() {
    const farm = sampleFarm;
    const fields = farm.fields.filter((f) => currentCycle(farm, f.field_id));
    picker.replaceChildren(...fields.map((f) => new Option(fieldLabel(farm, f), String(f.field_id))));
    if (!fields.some((f) => f.field_id === fieldId)) fieldId = fields[0]?.field_id ?? null;
    picker.value = String(fieldId);

    const cycle = currentCycle(farm, fieldId);
    const estimate = latestEstimate(sampleYield, cycle);
    const at = new Date(estimate.created_at);
    view.querySelector('[data-total]').textContent = formatTons(estimate.predicted_total_t);
    view.querySelector('[data-per-ha]').textContent = `${estimate.predicted_yield_t_ha.toFixed(1)} t/ha`;
    view.querySelector('[data-expected-value]').textContent = estimate.expected_value_php == null ? '—' : formatPesoShort(estimate.expected_value_php);
    view.querySelector('[data-estimated-at]').textContent = t('yield.estimatedAt', {
      date: formatShortDate(philippineToday(at)),
      time: at.toLocaleTimeString('en-PH', { timeZone: 'Asia/Manila', hour: 'numeric', minute: '2-digit' }),
      ha: cycle.area_planted_ha,
      crop: cycle.crop_name.toLowerCase(),
    });
    renderFactors(estimate);
    renderHistory(sampleYield.estimates.filter((e) => e.cycle_id === cycle.cycle_id));
  }

  picker.addEventListener('change', () => {
    fieldId = Number(picker.value);
    render();
  });
  view.querySelector('[data-demo-open]').addEventListener('click', () => showDemo(true, { focus: true }));
  view.querySelector('[data-demo-back]').addEventListener('click', () => showDemo(false, { focus: true }));

  // The screen always opens on its default message; the demo is shown only when asked for.
  router.route('yield', { onEnter: () => showDemo(false) });
}
