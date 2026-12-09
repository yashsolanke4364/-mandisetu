/**
 * Application bootstrap.
 *
 * Responsibilities, in order:
 *  1. restore the farmer's saved preferences (language, text size, contrast,
 *     theme, detail level) before first paint of any dynamic content;
 *  2. load the catalogue once and share it with every view;
 *  3. wire the tab list, the forms and the accessibility controls;
 *  4. register the service worker so the last board stays readable offline.
 *
 * Views are lazy only in the sense that each one fetches when first shown —
 * loading five screens' worth of data on a 2G connection to show one of them
 * would be rude.
 *
 * @module app
 */

import { announce, createTabs, openDialog } from './lib/a11y.js';
import { api, ApiError } from './lib/api.js';
import { fillSelect, must, render } from './lib/dom.js';
import * as fmt from './lib/format.js';
import {
  applyStaticStrings,
  detectLanguage,
  getLanguage,
  getLocale,
  onLanguageChange,
  setLanguage,
  t,
} from './lib/i18n.js';
import { commodityName, gradesFor, state, update, updateLot } from './state.js';
import { createBuyersView } from './components/buyers.js';
import { createCompareView } from './components/compare.js';
import { createOrdersView } from './components/orders.js';
import { createPoolsView } from './components/pools.js';
import { createPricesView } from './components/prices.js';
import { errorCard } from './components/ui.js';

const PREF_KEYS = {
  textSize: 'mandisetu.textSize',
  contrast: 'mandisetu.contrast',
  theme: 'mandisetu.theme',
  detail: 'mandisetu.detail',
};

const TEXT_SIZES = ['normal', 'large', 'xlarge'];

function readPref(key, fallback) {
  try {
    return window.localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function writePref(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* Preferences are a nicety, not a requirement. */
  }
}

/* ------------------------------------------------------------------ */
/* Preferences                                                         */
/* ------------------------------------------------------------------ */

function applyPreferences() {
  const root = document.documentElement;
  root.dataset.textSize = readPref(PREF_KEYS.textSize, 'normal');
  root.dataset.detail = readPref(PREF_KEYS.detail, 'detailed');

  const contrast = readPref(PREF_KEYS.contrast, 'normal');
  if (contrast === 'high') root.dataset.contrast = 'high';

  const theme = readPref(PREF_KEYS.theme, 'auto');
  if (theme !== 'auto') root.dataset.theme = theme;
}

function wirePreferenceControls() {
  const root = document.documentElement;

  const sizeBtn = must('#text-size-btn');
  const syncSize = () => {
    const current = root.dataset.textSize ?? 'normal';
    sizeBtn.setAttribute('aria-pressed', String(current !== 'normal'));
  };
  sizeBtn.addEventListener('click', () => {
    const index = TEXT_SIZES.indexOf(root.dataset.textSize ?? 'normal');
    const next = TEXT_SIZES[(index + 1) % TEXT_SIZES.length];
    root.dataset.textSize = next;
    writePref(PREF_KEYS.textSize, next);
    syncSize();
    announce(`${t('a11y.textSize')}: ${next}`);
  });
  syncSize();

  const contrastBtn = must('#contrast-btn');
  const syncContrast = () =>
    contrastBtn.setAttribute('aria-pressed', String(root.dataset.contrast === 'high'));
  contrastBtn.addEventListener('click', () => {
    const high = root.dataset.contrast === 'high';
    if (high) delete root.dataset.contrast;
    else root.dataset.contrast = 'high';
    writePref(PREF_KEYS.contrast, high ? 'normal' : 'high');
    syncContrast();
  });
  syncContrast();

  const themeBtn = must('#theme-btn');
  const themeGlyph = must('#theme-glyph');
  const syncTheme = () => {
    const dark = root.dataset.theme === 'dark';
    themeBtn.setAttribute('aria-pressed', String(dark));
    themeGlyph.textContent = dark ? '☀' : '☾';
  };
  themeBtn.addEventListener('click', () => {
    const dark = root.dataset.theme === 'dark';
    root.dataset.theme = dark ? 'light' : 'dark';
    writePref(PREF_KEYS.theme, dark ? 'light' : 'dark');
    syncTheme();
  });
  syncTheme();

  const detailBtn = must('#detail-btn');
  const detailLabel = must('#detail-label');
  const syncDetail = () => {
    const detailed = root.dataset.detail !== 'simple';
    detailBtn.setAttribute('aria-pressed', String(detailed));
    detailLabel.textContent = detailed ? t('mode.detailed') : t('mode.simple');
  };
  detailBtn.addEventListener('click', () => {
    const detailed = root.dataset.detail !== 'simple';
    root.dataset.detail = detailed ? 'simple' : 'detailed';
    writePref(PREF_KEYS.detail, root.dataset.detail);
    syncDetail();
    announce(detailLabel.textContent);
  });
  syncDetail();

  return { syncDetail };
}

/* ------------------------------------------------------------------ */
/* Dialog                                                              */
/* ------------------------------------------------------------------ */

function createDetailDialog() {
  const dialog = must('#detail-dialog');
  const title = must('#detail-dialog-title');
  const body = must('#detail-dialog-body');
  must('#detail-dialog-close').addEventListener('click', () => dialog.close());

  return function openDetail(headingText, content) {
    title.textContent = headingText;
    render(body, [content]);
    openDialog(dialog);
  };
}

/* ------------------------------------------------------------------ */
/* Catalogue-driven selects                                            */
/* ------------------------------------------------------------------ */

function commodityOptions() {
  const language = getLanguage();
  return state.commodities.map((entry) => ({
    value: entry.commodity.id,
    label: commodityName(entry, language),
  }));
}

function gradeOptions(commodityId) {
  return gradesFor(commodityId).map((grade) => ({ value: grade, label: grade }));
}

function marketOptions() {
  return [...state.markets]
    .sort((a, b) => a.name.localeCompare(b.name))
    .map((market) => ({ value: market.id, label: `${market.name} — ${market.district}` }));
}

/* ------------------------------------------------------------------ */
/* Bootstrap                                                           */
/* ------------------------------------------------------------------ */

async function main() {
  applyPreferences();
  setLanguage(detectLanguage());
  document.documentElement.lang = getLanguage();
  applyStaticStrings();

  const prefs = wirePreferenceControls();
  const openDetail = createDetailDialog();

  const langSelect = must('#lang-select');
  langSelect.value = getLanguage();
  langSelect.addEventListener('change', (event) => setLanguage(event.target.value));

  wireConnectivityBanner();

  try {
    const [meta, catalog] = await Promise.all([api.meta(), api.catalog()]);
    update({
      meta,
      commodities: catalog.commodities,
      markets: catalog.markets,
    });
    showDataBanner(meta);
    showFooterMeta(meta, catalog);
  } catch (error) {
    render(must('#compare-results'), [errorCard(error, () => window.location.reload())]);
    return;
  }

  // --- Views ------------------------------------------------------
  const ordersView = createOrdersView({ container: must('#orders-results'), openDetail });
  const compareView = createCompareView({
    container: must('#compare-results'),
    onListLot: async (payload) => {
      const created = await ordersView.create(payload);
      if (created) tabs.select('tab-orders');
    },
  });
  const pricesView = createPricesView({
    container: must('#prices-results'),
    onAvailableGrades: (grades, preferred) =>
      fillSelect(
        pGrade,
        grades.map((grade) => ({ value: grade, label: grade })),
        { value: preferred }
      ),
  });
  const poolsView = createPoolsView({ container: must('#pools-results') });
  const buyersView = createBuyersView({ container: must('#buyers-results') });

  // --- Forms ------------------------------------------------------
  const compareForm = must('#compare-form');
  const fCommodity = must('#f-commodity');
  const fGrade = must('#f-grade');
  const fQuantity = must('#f-quantity');
  const fOrigin = must('#f-origin');
  const fDistance = must('#f-distance');

  const pCommodity = must('#p-commodity');
  const pGrade = must('#p-grade');
  const bCommodity = must('#b-commodity');
  const bQuantity = must('#b-quantity');

  function populateSelects() {
    const commodities = commodityOptions();
    state.lot.commodityId = fillSelect(fCommodity, commodities, { value: state.lot.commodityId });
    state.lot.grade = fillSelect(fGrade, gradeOptions(state.lot.commodityId), { value: state.lot.grade });
    state.lot.originId = fillSelect(fOrigin, marketOptions(), { value: state.lot.originId });
    fillSelect(pCommodity, commodities, { value: state.lot.commodityId });
    fillSelect(pGrade, gradeOptions(pCommodity.value));
    fillSelect(bCommodity, commodities, { value: state.lot.commodityId });
    fQuantity.value = String(state.lot.quantity);
    fDistance.value = String(state.lot.maxDistanceKm);
  }
  populateSelects();

  fCommodity.addEventListener('change', () => {
    updateLot({ commodityId: fCommodity.value });
    state.lot.grade = fillSelect(fGrade, gradeOptions(fCommodity.value));
  });
  fGrade.addEventListener('change', () => updateLot({ grade: fGrade.value }));
  fOrigin.addEventListener('change', () => updateLot({ originId: fOrigin.value }));

  compareForm.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!validateCompareForm(fQuantity)) return;
    updateLot({
      commodityId: fCommodity.value,
      grade: fGrade.value,
      quantity: Number(fQuantity.value),
      originId: fOrigin.value,
      maxDistanceKm: Number(fDistance.value),
    });
    compareView.run(state.lot);
  });

  must('#use-location-btn').addEventListener('click', () => useLocation(fOrigin));

  must('#prices-form').addEventListener('change', () => {
    pricesView.run({ commodityId: pCommodity.value, grade: pGrade.value });
  });

  must('#buyers-form').addEventListener('change', () => {
    buyersView.run({ commodityId: bCommodity.value, quantity: Number(bQuantity.value) });
  });

  // --- Tabs -------------------------------------------------------
  const loaded = new Set();
  const tabs = createTabs({
    tablist: must('[role="tablist"]'),
    onSelect: (panelId) => {
      if (loaded.has(panelId)) return;
      loaded.add(panelId);
      switch (panelId) {
        case 'panel-prices':
          pricesView.run({ commodityId: pCommodity.value, grade: pGrade.value });
          break;
        case 'panel-pools':
          poolsView.run();
          break;
        case 'panel-buyers':
          buyersView.run({ commodityId: bCommodity.value, quantity: Number(bQuantity.value) });
          break;
        case 'panel-orders':
          ordersView.run();
          break;
        default:
          break;
      }
    },
  });

  // --- Language changes re-render everything already on screen -----
  onLanguageChange(() => {
    applyStaticStrings();
    langSelect.value = getLanguage();
    prefs.syncDetail();
    populateSelects();
    if (state.meta) showDataBanner(state.meta);
    loaded.clear();
    loaded.add(tabs.current().replace('tab-', 'panel-'));
    const panelId = tabs.current().replace('tab-', 'panel-');
    if (panelId === 'panel-prices') pricesView.run({ commodityId: pCommodity.value, grade: pGrade.value });
    if (panelId === 'panel-pools') poolsView.run();
    if (panelId === 'panel-buyers') buyersView.run({ commodityId: bCommodity.value, quantity: Number(bQuantity.value) });
    if (panelId === 'panel-orders') ordersView.run();
    if (panelId === 'panel-compare' && state.lastComparison) compareView.run(state.lot);
  });

  registerServiceWorker();
  loaded.add('panel-compare');
  compareView.run(state.lot);
}

function validateCompareForm(quantityInput) {
  const errorNode = must('#f-quantity-error');
  const value = Number(quantityInput.value);
  if (!Number.isFinite(value) || value <= 0 || value > 100000) {
    quantityInput.setAttribute('aria-invalid', 'true');
    errorNode.textContent = t('field.quantityHint');
    quantityInput.focus();
    announce(errorNode.textContent, 'assertive');
    return false;
  }
  quantityInput.removeAttribute('aria-invalid');
  errorNode.textContent = '';
  return true;
}

/**
 * Pick the nearest catalogued market to the device's location.
 *
 * Geolocation is requested only on an explicit tap, never on load, and the
 * coordinates are used in the browser to choose a market id — they are never
 * sent to the server.
 */
function useLocation(originSelect) {
  if (!('geolocation' in navigator)) {
    announce(t('common.error'), 'assertive');
    return;
  }
  navigator.geolocation.getCurrentPosition(
    ({ coords }) => {
      let best = null;
      let bestDistance = Infinity;
      for (const market of state.markets) {
        const distance = (market.lat - coords.latitude) ** 2 + (market.lon - coords.longitude) ** 2;
        if (distance < bestDistance) {
          bestDistance = distance;
          best = market;
        }
      }
      if (best) {
        originSelect.value = best.id;
        updateLot({ originId: best.id });
        announce(`${t('field.origin')}: ${best.name}`);
      }
    },
    () => announce(t('common.error'), 'assertive'),
    { enableHighAccuracy: false, timeout: 8000, maximumAge: 600000 }
  );
}

function showDataBanner(meta) {
  const banner = must('#data-banner');
  const text = must('#data-banner-text');
  if (meta.agmarknet_snapshot_as_of) {
    banner.hidden = true;
    return;
  }

  text.textContent = meta.live_feed_enabled
    ? t('banner.live', { date: fmt.shortDate(meta.data_as_of, getLocale()) })
    : t('banner.demo');
  banner.hidden = false;
}

function showFooterMeta(meta, catalog) {
  must('#footer-meta').textContent =
    `${meta.app} ${meta.version} · ${meta.ai_generator} · ${catalog.rate_card_note}`;
}

function wireConnectivityBanner() {
  const update_ = () => {
    update({ online: navigator.onLine });
    if (!navigator.onLine) announce(t('common.error'), 'assertive');
  };
  window.addEventListener('online', update_);
  window.addEventListener('offline', update_);
}

function registerServiceWorker() {
  if (!('serviceWorker' in navigator)) return;
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {
      /* Offline support is an enhancement; the app works without it. */
    });
  });
}

main().catch((error) => {
  const container = document.getElementById('compare-results');
  if (container) {
    render(container, [errorCard(error instanceof ApiError ? error : { message: t('common.error') })]);
  }
});
