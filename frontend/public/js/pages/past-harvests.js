// frontend/public/js/pages/past-harvests.js

/**
 * Past Harvests (Phase 16): the farm owner records harvests from seasons before the farm
 * used ARISETO (GET and POST /farms/{farm_id}/past-harvests, PATCH and DELETE
 * /past-harvests/{id}). They never touch the current season's cycles, tasks or totals.
 * Online only: nothing here waits in the offline queue. Unusual values come back from the
 * API as warnings, and the member may save anyway.
 */
import { ApiError, crops, currentUserId, farms, pastHarvests } from '../api/client.js';
import { CROPS } from '../data/farm-options.js';
import { philippineToday } from '../utils/dates.js';
import {
  bindLiveErrorClearing,
  clearFieldErrors,
  focusFirstInvalid,
  setBusy,
  setFieldError,
  setStatus,
} from '../utils/form.js';
import { OFFLINE_MESSAGES, isOffline } from '../utils/offline-ui.js';
import { loadJSON, saveJSON } from '../utils/store.js';
import { showToast } from '../utils/toast.js';
import { messages, t } from '../i18n/i18n.js';

// The same limits as the API (past_harvest_service.py).
const FIRST_HARVEST_YEAR = 2020;
const MAX_MONTHS_APART = 12;
const KG_PER_SACK = { min: 5, max: 100 };

const MAX_AMOUNT = 99999999.99; // amount NUMERIC(10,2)
const MAX_COST = 9999999999.99; // total_cost_php NUMERIC(12,2)
const TWO_DECIMALS = /^\d+(\.\d{1,2})?$/;
const FOUR_DECIMALS = /^\d+(\.\d{1,4})?$/;
const OTHER_VARIETY = 'other';
const MONTH_ERRORS = new Set([
  'month_out_of_range',
  'harvest_in_future',
  'harvest_not_after_planting',
  'months_too_far_apart',
]);

const MESSAGES = messages('pastHarvest');

function isSessionEnd(err) {
  return err instanceof ApiError && err.sessionEnded;
}

function formatNumber(value, digits = 2) {
  return Number(value).toLocaleString('en-PH', { maximumFractionDigits: digits });
}

function formatTons(value) {
  return Number(value).toLocaleString('en-PH', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/** 'Jun 2023' from '2023-06', in both languages, kept on one line. */
function formatMonth(value) {
  const [year, month] = value.split('-').map(Number);
  return new Date(year, month - 1, 1).toLocaleDateString('en-US', { month: 'short', year: 'numeric' })
    .replace(' ', '\u00a0');
}

/** A name like 'RC-402' that doesn't break at its hyphen. */
function unbroken(name) {
  return name.replace(/-/g, '-\u2060');
}

/** A number above 0 and at most max, written as the pattern allows; otherwise null. */
function toPositive(raw, pattern, max) {
  const text = String(raw).trim().replace(/,/g, '');
  const value = Number(text);
  return pattern.test(text) && value > 0 && value <= max ? value : null;
}

/** Opens a dialog and resolves with true when its confirm button was used. */
function ask(dialog) {
  return new Promise((resolve) => {
    dialog.returnValue = '';
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'confirm'), { once: true });
    dialog.showModal();
  });
}

/** The first-entry notice is remembered per account on this phone. */
function noticeKey() {
  return `pastHarvestNotice.${currentUserId()}`;
}

/* ---------- List ---------- */

function mountList(router) {
  const view = document.querySelector('[data-view="past-harvests"]');
  const farmRow = view.querySelector('[data-farm-row]');
  const farmPicker = view.querySelector('[data-farm-picker]');
  const content = view.querySelector('[data-content]');
  const list = view.querySelector('[data-list]');
  const empty = view.querySelector('[data-empty]');
  const notice = view.querySelector('[data-notice-dialog]');
  const deleteDialog = view.querySelector('[data-delete-dialog]');
  const tpl = view.querySelector('template[data-card-tpl]').content.firstElementChild;

  let owned = [];
  let farm = null;
  let records = [];
  let requestId = 0;

  function openForm(record = null) {
    router.navigate('past-harvest-form', { state: { farm, record } });
  }

  function card(record) {
    const el = tpl.cloneNode(true);
    const crop = CROPS.find((c) => c.label === record.crop_name);
    const cropText = record.variety_name ? `${record.crop_name} (${record.variety_name})` : record.crop_name;
    const name = `${record.field_name} · ${cropText}`;
    el.querySelector('[data-crop-icon]').setAttribute('href', `#${crop?.icon ?? 'icon-seeds'}`);
    el.querySelector('[data-name]').textContent = unbroken(name);
    el.querySelector('[data-months]').textContent = t('pastHarvest.months', {
      planted: formatMonth(record.planted_month),
      harvested: formatMonth(record.harvested_month),
    });
    const sacks = record.amount_unit === 'sack'
      ? ` (${t('pastHarvest.sacksOf', { n: formatNumber(record.amount), kg: formatNumber(record.kg_per_sack) })})`
      : '';
    el.querySelector('[data-amount]').textContent = `${formatNumber(record.quantity_kg)} kg${sacks}`;
    el.querySelector('[data-yield]').textContent = t('pastHarvest.tonsPerHa', { tons: formatTons(record.yield_t_ha) });
    const source = el.querySelector('[data-source]');
    source.textContent = t(`pastHarvest.source.${record.data_source}`);
    source.dataset.source = record.data_source;

    const edit = el.querySelector('[data-edit]');
    edit.setAttribute('aria-label', t('setup.editNamed', { name }));
    edit.addEventListener('click', () => openForm(record));
    const remove = el.querySelector('[data-remove]');
    remove.setAttribute('aria-label', t('setup.removeNamed', { name }));
    remove.addEventListener('click', () => removeRecord(record));
    return el;
  }

  function render() {
    list.replaceChildren(...records.map(card));
    empty.hidden = records.length > 0;
    content.hidden = false;
  }

  function showFailure(err) {
    if (isSessionEnd(err)) return;
    if (isOffline(err)) setStatus(view, OFFLINE_MESSAGES.screen, 'error');
    else setStatus(view, MESSAGES[err.code] ?? err.message, 'error');
  }

  async function removeRecord(record) {
    deleteDialog.querySelector('[data-dialog-text]').textContent = t('pastHarvest.deleteConfirm', {
      field: record.field_name,
      month: formatMonth(record.harvested_month),
    });
    if (!(await ask(deleteDialog))) return;
    const id = requestId;
    setStatus(view, '');
    const takeOut = () => {
      records = records.filter((r) => r !== record);
      render();
    };
    try {
      await pastHarvests.remove(record.past_harvest_id);
      if (id !== requestId) return;
      takeOut();
      showToast(MESSAGES.deleted);
    } catch (err) {
      if (id !== requestId) return;
      // Already deleted elsewhere, e.g. by another owner: it leaves this list too.
      if (err instanceof ApiError && err.code === 'past_harvest_not_found') takeOut();
      showFailure(err);
    }
  }

  async function add() {
    const seen = loadJSON(noticeKey()) || records.some((r) => r.recorded_by_me);
    if (!seen) {
      if (!(await ask(notice))) return;
      saveJSON(noticeKey(), true);
    }
    openForm();
  }

  async function loadRecords() {
    const id = (requestId += 1);
    content.hidden = true;
    setStatus(view, '');
    try {
      const loaded = await pastHarvests.list(farm.farm_id);
      if (id !== requestId) return;
      records = loaded;
      render();
    } catch (err) {
      if (id === requestId) showFailure(err);
    }
  }

  async function load(message) {
    const id = (requestId += 1);
    content.hidden = true;
    farmRow.hidden = true;
    setStatus(view, '');
    try {
      const all = await farms.list();
      if (id !== requestId) return;
      owned = all.filter((f) => f.role_on_farm === 'owner');
      if (!owned.length) {
        setStatus(view, MESSAGES.not_farm_owner, 'error');
        return;
      }
      farm = owned.find((f) => f.farm_id === farm?.farm_id) ?? owned[0];
      farmPicker.replaceChildren(...owned.map((f) => new Option(f.farm_name, String(f.farm_id))));
      farmPicker.value = String(farm.farm_id);
      farmRow.hidden = owned.length < 2;
      await loadRecords();
      if (message && !content.hidden) setStatus(view, message, 'error');
    } catch (err) {
      if (id === requestId) showFailure(err);
    }
  }

  farmPicker.addEventListener('change', () => {
    farm = owned.find((f) => String(f.farm_id) === farmPicker.value) ?? farm;
    loadRecords();
  });
  view.querySelector('[data-add]').addEventListener('click', add);

  router.route('past-harvests', {
    onEnter({ state } = {}) {
      load(state?.message);
    },
    onLeave() {
      requestId += 1;
      for (const dialog of [notice, deleteDialog]) if (dialog.open) dialog.close();
    },
  });
}

/* ---------- Add and edit form ---------- */

function mountForm(router) {
  const view = document.querySelector('[data-view="past-harvest-form"]');
  const form = document.getElementById('past-harvest-form');
  const title = view.querySelector('[data-form-title]');
  const loadStatus = view.querySelector('[data-load-status]');
  const sackField = view.querySelector('[data-sack-field]');
  const total = view.querySelector('[data-total]');
  const sourceError = view.querySelector('[data-source-error]');
  const warningDialog = view.querySelector('[data-warning-dialog]');
  const warningList = view.querySelector('[data-warning-list]');
  const {
    field_id: field,
    crop_id: crop,
    variety_id: variety,
    area_planted_ha: area,
    planted_month: plantedMonth,
    planted_year: plantedYear,
    harvested_month: harvestedMonth,
    harvested_year: harvestedYear,
    amount,
    amount_unit: unit,
    kg_per_sack: kgPerSack,
    fertilizer_bags: bags,
    total_cost_php: cost,
    notes,
  } = form.elements;
  const sources = [...form.querySelectorAll('[name="data_source"]')];

  let farm = null;
  let record = null;
  let fields = [];
  let cropList = [];
  let filledArea = ''; // the area the app filled in, replaced when another field is chosen
  let requestId = 0;

  bindLiveErrorClearing(form);

  const chosenField = () => fields.find((f) => String(f.field_id) === field.value);

  function setSourceError(message) {
    sources.forEach((input) => {
      if (message) input.setAttribute('aria-invalid', 'true');
      else input.removeAttribute('aria-invalid');
    });
    sourceError.textContent = message;
  }

  function setMonthError(month, year, message) {
    setFieldError(month, message);
    if (message) year.setAttribute('aria-invalid', 'true');
    else year.removeAttribute('aria-invalid');
  }

  function fillMonths() {
    const thisYear = philippineToday().getFullYear();
    const monthOptions = () => [
      new Option(MESSAGES.month, ''),
      ...Array.from({ length: 12 }, (_, i) => new Option(
        new Date(2000, i, 1).toLocaleDateString('en-US', { month: 'short' }),
        String(i + 1).padStart(2, '0'),
      )),
    ];
    const yearOptions = (first) => {
      const options = [new Option(MESSAGES.year, '')];
      for (let year = thisYear; year >= first; year -= 1) options.push(new Option(String(year), String(year)));
      return options;
    };
    plantedMonth.replaceChildren(...monthOptions());
    harvestedMonth.replaceChildren(...monthOptions());
    // A harvest in January 2020 may have been planted up to 12 months earlier.
    plantedYear.replaceChildren(...yearOptions(FIRST_HARVEST_YEAR - 1));
    harvestedYear.replaceChildren(...yearOptions(FIRST_HARVEST_YEAR));
  }

  function fillVarieties() {
    const chosen = cropList.find((c) => String(c.crop_id) === crop.value);
    variety.disabled = !chosen;
    if (!chosen) {
      variety.replaceChildren(new Option(t('h.choose_a_crop_first'), ''));
      return;
    }
    variety.replaceChildren(
      new Option(t('setup.chooseVariety'), ''),
      ...chosen.varieties.map((v) => new Option(
        t('setup.varietyOption', { name: v.variety_name, days: v.maturity_days }),
        String(v.variety_id),
      )),
      new Option(MESSAGES.otherVariety, OTHER_VARIETY),
    );
  }

  function fillArea() {
    if (area.value !== filledArea) return; // typed by the member
    filledArea = chosenField() ? String(chosenField().area_ha) : '';
    area.value = filledArea;
    if (filledArea) setFieldError(area, '');
  }

  function updateAmount() {
    const inSacks = unit.value === 'sack';
    sackField.hidden = !inSacks;
    const count = toPositive(amount.value, TWO_DECIMALS, MAX_AMOUNT);
    const each = toPositive(kgPerSack.value, TWO_DECIMALS, KG_PER_SACK.max);
    total.textContent = inSacks && count !== null && each !== null
      ? t('pastHarvest.totalKg', { kg: formatNumber(count * each) })
      : '';
  }

  function fill() {
    form.reset();
    clearFieldErrors(form);
    setSourceError('');
    setStatus(view, '');
    fillMonths();
    filledArea = '';
    if (record) {
      field.value = String(record.field_id);
      crop.value = String(record.crop_id);
      fillVarieties();
      variety.value = record.variety_id === null ? OTHER_VARIETY : String(record.variety_id);
      area.value = String(record.area_planted_ha);
      [plantedYear.value, plantedMonth.value] = record.planted_month.split('-');
      [harvestedYear.value, harvestedMonth.value] = record.harvested_month.split('-');
      amount.value = String(record.amount);
      unit.value = record.amount_unit;
      kgPerSack.value = record.kg_per_sack === null ? '' : String(record.kg_per_sack);
      sources.forEach((input) => { input.checked = input.value === record.data_source; });
      bags.value = record.fertilizer_bags === null ? '' : String(record.fertilizer_bags);
      cost.value = record.total_cost_php === null ? '' : String(record.total_cost_php);
      notes.value = record.notes ?? '';
    } else {
      if (fields.length === 1) field.value = String(fields[0].field_id);
      fillVarieties();
      fillArea();
    }
    updateAmount();
  }

  function areaTooLarge() {
    return t('pastHarvest.areaTooLarge', { ha: formatNumber(chosenField()?.area_ha ?? 0, 4) });
  }

  function checkMonths() {
    const planted = plantedMonth.value && plantedYear.value;
    const harvested = harvestedMonth.value && harvestedYear.value;
    if (!planted) setMonthError(plantedMonth, plantedYear, MESSAGES.plantedRequired);
    if (!harvested) {
      setMonthError(harvestedMonth, harvestedYear, MESSAGES.harvestedRequired);
      return;
    }
    const today = philippineToday();
    const monthNo = (year, month) => Number(year) * 12 + Number(month);
    const end = monthNo(harvestedYear.value, harvestedMonth.value);
    const apart = planted ? end - monthNo(plantedYear.value, plantedMonth.value) : null;
    let problem = '';
    if (end > monthNo(today.getFullYear(), today.getMonth() + 1)) problem = MESSAGES.harvest_in_future;
    else if (apart !== null && apart <= 0) problem = MESSAGES.harvest_not_after_planting;
    else if (apart !== null && apart > MAX_MONTHS_APART) problem = MESSAGES.months_too_far_apart;
    if (problem) setMonthError(harvestedMonth, harvestedYear, problem);
  }

  /** Marks what is wrong on the form; returns the request body, or null. */
  function validate() {
    const chosen = chosenField();
    const areaHa = toPositive(area.value, FOUR_DECIMALS, 999999.9999);
    const count = toPositive(amount.value, TWO_DECIMALS, MAX_AMOUNT);
    const inSacks = unit.value === 'sack';
    const perSack = inSacks ? toPositive(kgPerSack.value, TWO_DECIMALS, KG_PER_SACK.max) : null;
    const bagText = bags.value.trim();
    const costText = cost.value.trim();
    const totalCost = costText ? toPositive(costText, TWO_DECIMALS, MAX_COST) : null;
    const source = sources.find((input) => input.checked);

    if (!chosen) setFieldError(field, MESSAGES.fieldRequired);
    if (!crop.value) setFieldError(crop, MESSAGES.cropRequired);
    if (!variety.value) setFieldError(variety, MESSAGES.varietyRequired);
    if (areaHa === null) setFieldError(area, MESSAGES.areaInvalid);
    else if (chosen && areaHa > chosen.area_ha) setFieldError(area, areaTooLarge());
    checkMonths();
    if (count === null) setFieldError(amount, MESSAGES.amountInvalid);
    if (inSacks && (perSack === null || perSack < KG_PER_SACK.min)) {
      setFieldError(kgPerSack, MESSAGES.kg_per_sack_out_of_range);
    }
    if (!source) setSourceError(MESSAGES.sourceRequired);
    if (bagText && !/^\d{1,3}$/.test(bagText)) setFieldError(bags, MESSAGES.bagsInvalid);
    if (costText && totalCost === null) setFieldError(cost, MESSAGES.costInvalid);

    if (form.querySelector('[aria-invalid="true"]')) return null;
    return {
      field_id: chosen.field_id,
      crop_id: Number(crop.value),
      variety_id: variety.value === OTHER_VARIETY ? null : Number(variety.value),
      area_planted_ha: areaHa,
      planted_month: `${plantedYear.value}-${plantedMonth.value}`,
      harvested_month: `${harvestedYear.value}-${harvestedMonth.value}`,
      amount: count,
      amount_unit: unit.value,
      kg_per_sack: perSack,
      data_source: source.value,
      fertilizer_bags: bagText ? Number(bagText) : null,
      total_cost_php: totalCost,
      notes: notes.value.trim() || null,
    };
  }

  function warningText(warning) {
    switch (warning.code) {
      case 'yield_unusual':
        return t('pastHarvest.warn.yield', { tons: formatTons(warning.t_ha), crop: warning.crop });
      case 'duration_unusual':
        return t(warning.months === 1 ? 'pastHarvest.warn.durationOne' : 'pastHarvest.warn.duration', {
          months: warning.months,
          variety: unbroken(warning.variety),
          days: warning.days,
        });
      case 'duplicate':
        return t('pastHarvest.warn.duplicate', { field: warning.field, month: formatMonth(warning.month) });
      case 'overlaps_cycle':
        return t('pastHarvest.warn.overlap', { field: warning.field });
      default:
        return warning.code;
    }
  }

  function askToSaveAnyway(warnings) {
    warningList.replaceChildren(...warnings.map((warning) => {
      const item = document.createElement('li');
      item.textContent = warningText(warning);
      return item;
    }));
    return ask(warningDialog);
  }

  /** Saves, asking first when the API warns; false when the member goes back to edit. */
  async function save(body) {
    const send = (data) => (record
      ? pastHarvests.update(record.past_harvest_id, data)
      : pastHarvests.create(farm.farm_id, data));
    try {
      await send(body);
    } catch (err) {
      if (!(err instanceof ApiError && err.code === 'confirm_warnings')) throw err;
      if (!(await askToSaveAnyway(err.details.detail.warnings))) return false;
      await send({ ...body, confirm: true });
    }
    return true;
  }

  function showFailure(err) {
    if (isSessionEnd(err)) return;
    if (isOffline(err)) {
      setStatus(view, MESSAGES.needsInternet, 'error');
      return;
    }
    const code = err instanceof ApiError ? err.code : null;
    if (code === 'past_harvest_not_found') {
      router.navigate('past-harvests', { replace: true, state: { message: MESSAGES[code] } });
    } else if (code === 'area_exceeds_field') {
      setFieldError(area, areaTooLarge());
      focusFirstInvalid(form);
    } else if (MONTH_ERRORS.has(code)) {
      setMonthError(harvestedMonth, harvestedYear, MESSAGES[code]);
      focusFirstInvalid(form);
    } else {
      setStatus(view, MESSAGES[code] ?? err.message, 'error');
    }
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (form.getAttribute('aria-busy') === 'true') return;
    clearFieldErrors(form);
    setSourceError('');
    setStatus(view, '');
    const body = validate();
    if (!body) {
      focusFirstInvalid(form);
      return;
    }
    if (navigator.onLine === false) {
      setStatus(view, MESSAGES.needsInternet, 'error');
      return;
    }
    const id = requestId;
    setBusy(form, true);
    try {
      const saved = await save(body);
      if (saved && id === requestId) {
        router.navigate('past-harvests', { replace: true });
        showToast(MESSAGES.saved);
      }
    } catch (err) {
      if (id === requestId) showFailure(err);
    } finally {
      setBusy(form, false);
    }
  });

  field.addEventListener('change', fillArea);
  crop.addEventListener('change', () => {
    fillVarieties();
    setFieldError(variety, '');
  });
  for (const [month, year] of [[plantedMonth, plantedYear], [harvestedMonth, harvestedYear]]) {
    for (const select of [month, year]) {
      select.addEventListener('change', () => setMonthError(month, year, ''));
    }
  }
  amount.addEventListener('input', updateAmount);
  kgPerSack.addEventListener('input', updateAmount);
  unit.addEventListener('change', () => {
    setFieldError(kgPerSack, '');
    updateAmount();
  });
  sources.forEach((input) => input.addEventListener('change', () => setSourceError('')));
  view.querySelector('[data-cancel]').addEventListener('click', () => {
    router.navigate('past-harvests', { replace: true });
  });

  async function enter(state) {
    const id = (requestId += 1);
    ({ farm, record = null } = state);
    title.textContent = t(record ? 'pastHarvest.editTitle' : 'pastHarvest.addTitle');
    form.hidden = true;
    loadStatus.textContent = '';
    delete loadStatus.dataset.tone;
    try {
      const [fieldRows, cropRows] = await Promise.all([farms.fields(farm.farm_id), crops.list()]);
      if (id !== requestId) return;
      fields = fieldRows;
      cropList = cropRows;
      field.replaceChildren(
        new Option(MESSAGES.fieldRequired.replace(/\.$/, ''), ''),
        ...fields.map((f) => new Option(f.field_name, String(f.field_id))),
      );
      crop.replaceChildren(
        new Option(t('h.choose_a_crop'), ''),
        ...cropList.map((c) => new Option(c.crop_name, String(c.crop_id))),
      );
      form.hidden = false;
      fill();
    } catch (err) {
      if (id !== requestId || isSessionEnd(err)) return;
      loadStatus.textContent = isOffline(err) ? MESSAGES.needsInternet : err.message;
      loadStatus.dataset.tone = 'error';
    }
  }

  router.route('past-harvest-form', {
    // Opened from the list, which passes the farm; a reload goes back there.
    guard: ({ state }) => (state?.farm ? undefined : 'past-harvests'),
    onEnter({ state }) {
      enter(state);
    },
    onLeave() {
      requestId += 1;
      if (warningDialog.open) warningDialog.close();
    },
  });
}

export function mountPastHarvestPages(router) {
  mountList(router);
  mountForm(router);
}
