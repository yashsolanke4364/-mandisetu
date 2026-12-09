/**
 * "Where to sell" — the screen this whole product exists for.
 *
 * It answers one question: given this lot, at this place, which market leaves
 * the most money in the farmer's hand *after* everything comes out of it.
 *
 * Three deliberate choices in how the answer is shown:
 *
 *  - **The take-home figure is the hero, not the board price.** The board price
 *    is present, smaller, tagged VERIFIED, because it is what the farmer will
 *    hear quoted and needs to recognise.
 *  - **Every deduction is listed with its basis.** "Mandi commission ₹3,940 —
 *    4% of the value actually sold" can be argued with. "Service charge" cannot.
 *  - **The best option is compared to the nearest one, not to the worst.** The
 *    real decision is "is the extra travel worth it", and the headline answers
 *    exactly that.
 *
 * @module components/compare
 */

import { api, ApiError } from '../lib/api.js';
import { announce, focusTarget } from '../lib/a11y.js';
import { el, emptyState, render, skeleton } from '../lib/dom.js';
import * as fmt from '../lib/format.js';
import { getLanguage, getLocale, t } from '../lib/i18n.js';
import { commodityName, state, update } from '../state.js';
import { renderAdvice, adviceSkeleton } from './advisor.js';
import {
  errorCard,
  figure,
  infoChip,
  notice,
  provenanceChip,
  seriesTable,
  sparkline,
} from './ui.js';

const SIGNAL_KEYS = {
  sell_now: 'trend.sell_now',
  watch: 'trend.watch',
  consider_holding: 'trend.consider_holding',
  insufficient_data: 'trend.insufficient_data',
};

/**
 * @param {Object} options
 * @param {HTMLElement} options.container - Where results are rendered.
 * @param {(lot: Object) => void} options.onListLot - Called to create an order.
 */
export function createCompareView({ container, onListLot }) {
  let lastRequest = null;

  async function run(lot) {
    lastRequest = lot;
    render(container, [skeleton(4)]);
    announce(t('compare.working'));

    const origin = state.markets.find((m) => m.id === lot.originId);
    if (!origin) {
      render(container, [errorCard({ message: t('compare.empty') })]);
      return;
    }

    try {
      const data = await api.compare({
        commodity_id: lot.commodityId,
        grade: lot.grade,
        quantity_quintals: Number(lot.quantity),
        origin_lat: origin.lat,
        origin_lon: origin.lon,
        max_distance_km: Number(lot.maxDistanceKm),
        limit: 8,
      });
      update({ lastComparison: data.result });
      renderResults(data, lot);
    } catch (error) {
      if (error instanceof ApiError && error.code === 'aborted') return;
      if (error instanceof ApiError && error.status === 404) {
        render(container, [
          emptyState('🌾', t('compare.empty'), error.message),
        ]);
        announce(t('compare.empty'), 'assertive');
        return;
      }
      render(container, [errorCard(error, () => run(lastRequest))]);
      announce(error.message ?? t('common.error'), 'assertive');
    }
  }

  function renderResults(data, lot) {
    const { result } = data;
    const language = getLanguage();
    const options = result.options;
    const heading = el('h2', {
      id: 'compare-results-heading',
      tabindex: '-1',
      text:
        data.headline_gain_total > 0
          ? t('compare.gainHeadline', { amount: fmt.rupees(data.headline_gain_total) })
          : t('compare.noGain'),
    });

    // Declared before the card so the "explain this" handler can target it.
    const adviceSlot = el('div', { id: 'advice-slot' });

    const nodes = [
      el('div', { class: 'card' }, [
        el('div', { class: 'card__head' }, [
          el('div', { class: 'stack' }, [
            heading,
            el('p', {
              class: 'card__lead',
              text: t('compare.found', {
                count: options.length,
                km: fmt.number(lot.maxDistanceKm),
              }),
            }),
          ]),
          el('div', { class: 'spacer' }),
          provenanceChip('estimate', t('legend.estimate')),
        ]),
        result.stale_warning ? notice(result.stale_warning, 'warn', '⚠') : null,
        el('div', { class: 'row' }, [
          el('button', {
            type: 'button',
            class: 'btn btn--primary',
            on: { click: () => askAdvisor(lot, adviceSlot) },
          }, [
            el('span', { 'aria-hidden': 'true', text: '✦' }),
            el('span', { text: t('compare.askAi') }),
          ]),
        ]),
      ]),
    ];

    nodes.push(adviceSlot);

    nodes.push(
      ...options.map((option) =>
        optionCard(option, {
          result,
          language,
          isNearest: option.market.id === result.nearest_market_id,
          onListLot,
        })
      )
    );

    render(container, nodes);
    focusTarget(heading);
    announce(
      data.headline_gain_total > 0
        ? t('compare.gainHeadline', { amount: fmt.rupees(data.headline_gain_total) })
        : t('compare.noGain')
    );
  }

  async function askAdvisor(lot, slot) {
    const origin = state.markets.find((m) => m.id === lot.originId);
    render(slot, [adviceSkeleton()]);
    announce(t('advisor.working'));
    try {
      const data = await api.advisor({
        commodity_id: lot.commodityId,
        grade: lot.grade,
        quantity_quintals: Number(lot.quantity),
        origin_lat: origin.lat,
        origin_lon: origin.lon,
        max_distance_km: Number(lot.maxDistanceKm),
        language: getLanguage(),
      });
      render(slot, [renderAdvice(data.answer)]);
      announce(data.answer.headline);
    } catch (error) {
      if (error instanceof ApiError && error.code === 'aborted') return;
      render(slot, [errorCard(error, () => askAdvisor(lot, slot))]);
    }
  }

  return { run };
}

function optionCard(option, { result, language, isNearest, onListLot }) {
  const net = option.net;
  const market = option.market;
  const commodityLabel = commodityName(result.commodity, language);

  return el('article', {
    class: `option${option.rank === 1 ? ' option--best' : ''}`,
    'aria-label': `${market.name}: ${fmt.rupees(net.net_per_quintal)} ${t('compare.perQuintal')}`,
  }, [
    el('div', { class: 'option__head' }, [
      el('div', { class: 'option__title' }, [
        el('div', { class: 'row' }, [
          el('span', { class: 'chip chip--rank', text: `#${option.rank}` }),
          option.rank === 1 ? infoChip(t('compare.best'), { variant: 'verified' }) : null,
          isNearest ? infoChip(t('compare.nearest')) : null,
        ]),
        el('span', { class: 'option__name', text: market.name }),
        el('span', {
          class: 'option__where',
          text: `${market.district}, ${market.state} · ${fmt.number(net.distance_km, 1)} km`,
        }),
      ]),
      el('div', { class: 'option__net' }, [
        figure(t('compare.takeHome'), fmt.rupees(net.net_per_quintal), {
          hero: true,
          unit: t('compare.perQuintal'),
        }),
        el('span', {
          class: 'small muted',
          text: `${fmt.rupees(net.net_total)} ${t('compare.forLot')}`,
        }),
      ]),
    ]),

    el('div', { class: 'option__head' }, [
      el('div', { class: 'stack' }, [
        el('div', { class: 'stat-row' }, [
          figure(t('compare.boardPrice'), fmt.rupees(net.modal_price_per_quintal), {
            unit: t('compare.perQuintal'),
          }),
          figure(t('compare.costs'), fmt.rupees(net.deductions_total)),
          figure(t('compare.distance'), `${fmt.number(net.distance_km, 1)} km`),
        ]),
        el('p', {
          class: 'small muted',
          text: t('compare.keeps', { pct: fmt.percent(net.realization_pct) }),
        }),
      ]),
    ]),

    el('div', { class: 'option__head' }, [
      provenanceChip('verified', `${commodityLabel} · ${net.grade} · ${t('col.date')}: ${fmt.shortDate(net.price_reported_on, getLocale())}`),
      infoChip(`${t('col.date')}: ${fmt.shortDate(net.price_reported_on, getLocale())}`),
      option.trend ? trendChip(option.trend) : null,
    ]),

    option.notes.length
      ? el('ul', { class: 'option__notes' }, option.notes.map((note) => el('li', { text: note })))
      : null,

    el('div', { class: 'disclosure__body detail-only' }, [
      breakdown(net),
      option.trend ? trendBlock(option.trend, market.name) : null,
      el('div', { class: 'row row--end' }, [
        el('button', {
          type: 'button',
          class: 'btn btn--small',
          text: t('orders.create'),
          on: {
            click: () =>
              onListLot({
                commodity_id: net.commodity_id,
                grade: net.grade,
                quantity_quintals: net.quantity_quintals,
                market_id: market.id,
              }),
          },
        }),
      ]),
    ]),
  ]);
}

/** The itemised waterfall: board value, every deduction, take-home. */
function breakdown(net) {
  const gross = net.gross_total || 1;
  const rows = [
    row(t('compare.gross'), net.gross_total, 100, 'gross', `${fmt.number(net.quantity_quintals, 1)} qtl × ${fmt.rupees(net.modal_price_per_quintal)}`),
    ...net.deductions.map((line) =>
      row(line.label_en, -line.amount_total, (line.amount_total / gross) * 100, 'cost', line.basis)
    ),
    row(t('compare.net'), net.net_total, (net.net_total / gross) * 100, 'net',
      `${fmt.rupees(net.net_per_quintal)} ${t('compare.perQuintal')}`, true),
  ];

  return el('details', { class: 'disclosure' }, [
    el('summary', { text: t('compare.breakdown') }),
    el('div', { class: 'disclosure__body' }, [
      el('ul', { class: 'waterfall' }, rows),
      el('p', { class: 'xsmall muted', text: t('legend.estimate') }),
    ]),
  ]);

  function row(label, amount, pct, kind, basis, total = false) {
    const fillClass =
      kind === 'gross' ? 'waterfall__fill--gross' : kind === 'net' ? 'waterfall__fill--net' : '';
    return el('li', { class: `waterfall__row${total ? ' waterfall__row--total' : ''}` }, [
      el('span', { class: 'waterfall__label', text: label }, [
        basis ? el('span', { class: 'waterfall__basis', text: basis }) : null,
      ]),
      el('span', { class: 'waterfall__bar', 'aria-hidden': 'true' }, [
        el('span', {
          class: `waterfall__fill ${fillClass}`,
          vars: { '--pct': `${Math.min(100, Math.abs(pct))}%` },
        }),
      ]),
      el('span', {
        class: `waterfall__amount ${amount < 0 ? 'neg' : total ? 'pos' : ''}`,
        text: amount < 0 ? `− ${fmt.rupees(Math.abs(amount))}` : fmt.rupees(amount),
      }),
    ]);
  }
}

function trendChip(trend) {
  const variant =
    trend.signal === 'sell_now' ? 'verified' : trend.signal === 'consider_holding' ? 'estimate' : 'neutral';
  return infoChip(t(SIGNAL_KEYS[trend.signal] ?? 'trend.insufficient_data'), {
    variant,
    title: trend.reasons.join(' '),
  });
}

function trendBlock(trend, marketName) {
  const points = trend.series;
  const label = t('trend.title', { market: marketName });
  const confidence = t('trend.confidence', { level: trend.confidence });

  return el('details', { class: 'disclosure' }, [
    el('summary', { text: `${t('prices.trend')} — ${t(SIGNAL_KEYS[trend.signal])}` }),
    el('div', { class: 'disclosure__body stack' }, [
      el('div', { class: 'row' }, [
        provenanceChip('estimate', trend.disclaimer),
        infoChip(confidence),
      ]),
      sparkline(points, { label }),
      trend.reasons.length
        ? el('ul', {}, trend.reasons.map((reason) => el('li', { class: 'small', text: reason })))
        : null,
      trend.projection_low !== null
        ? el('p', {
            class: 'small',
            text: t('trend.projection', {
              low: fmt.rupees(trend.projection_low),
              high: fmt.rupees(trend.projection_high),
            }),
          })
        : null,
      points.length ? seriesTable(points, `${label} — ${t('common.showAll')}`) : null,
      el('p', { class: 'xsmall muted', text: trend.disclaimer }),
    ]),
  ]);
}
