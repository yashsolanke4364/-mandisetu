/**
 * Published price records from the dated AGMARKNET CSV snapshot.
 *
 * This board intentionally has no trend or arrivals column: the supplied file
 * contains one reporting date and no arrival quantities or market coordinates.
 *
 * @module components/prices
 */

import { api, ApiError } from '../lib/api.js';
import { announce } from '../lib/a11y.js';
import { el, emptyState, render, skeleton } from '../lib/dom.js';
import * as fmt from '../lib/format.js';
import { getLanguage, getLocale, t } from '../lib/i18n.js';
import { commodity, commodityName } from '../state.js';
import { errorCard, infoChip, provenanceChip } from './ui.js';

/**
 * @param {Object} options
 * @param {HTMLElement} options.container
 * @param {(grades: string[], preferred: string) => string} options.onAvailableGrades
 */
export function createPricesView({ container, onAvailableGrades }) {
  let sort = 'price';
  let current = null;

  async function run({ commodityId, grade }) {
    current = { commodityId, grade };
    render(container, [skeleton(5)]);
    try {
      const data = await api.datasetPrices({ commodity_id: commodityId, sort });
      const selectedGrade = onAvailableGrades(data.grades, grade);
      current = { commodityId, grade: selectedGrade };
      renderBoard(data, current);
    } catch (error) {
      if (error instanceof ApiError && error.code === 'aborted') return;
      current = { commodityId, grade };
      render(container, [errorCard(error, () => run(current))]);
    }
  }

  function renderBoard(data, { commodityId, grade }) {
    const entry = commodity(commodityId);
    const label = commodityName(entry, getLanguage());
    const rows = data.rows.filter((row) => row.grade === grade);

    if (!rows.length) {
      render(container, [emptyState('📉', t('prices.datasetEmpty'))]);
      return;
    }

    const caption = t('prices.caption', { commodity: label, grade: grade || '—' });
    const date = fmt.shortDate(data.data_as_of, getLocale());

    render(container, [
      el('div', { class: 'card stack' }, [
        el('div', { class: 'card__head' }, [
          el('h2', { text: `${label} · ${grade}` }),
          el('span', { class: 'spacer' }),
          provenanceChip('verified', t('legend.verified')),
          infoChip(`${t('col.date')}: ${date}`),
        ]),
        el('div', { class: 'row detail-only' }, [
          el('label', { class: 'field__label', for: 'price-sort', text: t('prices.sortBy') }),
          el('select', {
            class: 'select',
            id: 'price-sort',
            on: {
              change: (event) => {
                sort = event.target.value;
                run(current);
              },
            },
          }, [
            el('option', { value: 'price', text: t('col.modal'), selected: sort === 'price' }),
            el('option', { value: 'market', text: t('col.market'), selected: sort === 'market' }),
            el('option', { value: 'variety', text: t('col.variety'), selected: sort === 'variety' }),
          ]),
        ]),
        el('div', { class: 'table-wrap' }, [
          el('table', {}, [
            el('caption', { text: caption }),
            el('thead', {}, [
              el('tr', {}, [
                el('th', { scope: 'col', text: t('col.market') }),
                el('th', { scope: 'col', class: 'num', text: t('col.modal') }),
                el('th', { scope: 'col', class: 'num detail-only', text: t('col.range') }),
                el('th', { scope: 'col', class: 'detail-only', text: t('col.variety') }),
                el('th', { scope: 'col', class: 'detail-only', text: t('col.date') }),
              ]),
            ]),
            el('tbody', {}, rows.map(priceRow)),
          ]),
        ]),
      ]),
    ]);

    announce(`${rows.length} ${t('col.market')} — ${label}`);
  }

  return {
    run,
    setSort: (value) => { sort = value; },
  };
}

function priceRow(row) {
  return el('tr', {}, [
    el('th', { scope: 'row' }, [
      el('span', { class: 'strong', text: row.market }),
      el('span', { class: 'xsmall muted', text: ` · ${row.district}, ${row.state}` }),
    ]),
    el('td', { class: 'num strong', text: fmt.rupees(row.modal_price) }),
    el('td', { class: 'num detail-only', text: `${fmt.rupees(row.min_price)} – ${fmt.rupees(row.max_price)}` }),
    el('td', { class: 'detail-only', text: row.variety }),
    el('td', { class: 'detail-only', text: fmt.shortDate(row.reported_on, getLocale()) }),
  ]);
}
