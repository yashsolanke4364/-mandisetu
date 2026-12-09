/**
 * Collective selling.
 *
 * The screen has one job: make the benefit of pooling *checkable* rather than
 * motivational. So each pool shows
 *
 *  - how much is already pooled and how close that is to a full vehicle,
 *  - the extra rupees per quintal, and the arithmetic behind them,
 *  - a per-member settlement table where small growers can see they are not
 *    subsidising large ones (costs split by quantity, never per head), and
 *  - a simulator that answers "what would *I* get?" before anyone commits.
 *
 * The milestone line — "add 39 more quintals to reach a 16-tonne truck and save
 * ₹64 more per quintal" — is the part that turns a vague co-operative benefit
 * into something a group can actually organise around.
 *
 * @module components/pools
 */

import { api, ApiError } from '../lib/api.js';
import { announce } from '../lib/a11y.js';
import { el, emptyState, render, skeleton } from '../lib/dom.js';
import * as fmt from '../lib/format.js';
import { getLocale, t } from '../lib/i18n.js';
import { errorCard, figure, infoChip, notice, progressBar, provenanceChip } from './ui.js';

export function createPoolsView({ container }) {
  async function run() {
    render(container, [skeleton(4)]);
    try {
      const data = await api.pools({ with_economics: true });
      if (!data.pools.length) {
        render(container, [emptyState('🤝', t('pools.title'), t('orders.none'))]);
        return;
      }
      render(container, data.pools.map((card) => poolCard(card, run)));
      announce(`${data.pools.length} — ${t('nav.pools')}`);
    } catch (error) {
      if (error instanceof ApiError && error.code === 'aborted') return;
      render(container, [errorCard(error, run)]);
    }
  }

  return { run };
}

function poolCard(card, reload) {
  const pool = card.pool;
  const eco = card.economics;
  const simSlot = el('div');

  return el('article', { class: 'card stack', 'aria-label': pool.fpo_name }, [
    el('div', { class: 'card__head' }, [
      el('div', { class: 'stack' }, [
        el('h2', { text: pool.fpo_name }),
        el('p', {
          class: 'card__lead',
          text: `${card.commodity_name} · ${pool.grade} · ${t('pools.target', { market: card.target_market_name })}`,
        }),
      ]),
      el('span', { class: 'spacer' }),
      provenanceChip('estimate', eco?.disclaimer),
    ]),

    el('div', { class: 'row' }, [
      infoChip(t('pools.members', { count: pool.members.length })),
      infoChip(t('pools.pooled', { qty: fmt.quintals(card.total_quintals) })),
      infoChip(t('pools.closes', { label: card.window_label }), {
        variant: card.window_label.includes('today') ? 'estimate' : 'neutral',
      }),
      infoChip(`${t('col.date')}: ${fmt.shortDate(pool.closes_on, getLocale())}`),
    ]),

    progressBar(
      card.progress_pct,
      `${fmt.quintals(card.total_quintals)} of ${fmt.quintals(pool.min_lot_quintals)}`
    ),
    el('p', {
      class: 'xsmall muted',
      text: `${fmt.quintals(card.total_quintals)} / ${fmt.quintals(pool.min_lot_quintals)}`,
    }),

    eco
      ? el('div', { class: 'stat-row' }, [
          figure(t('pools.gainPerQuintal'), fmt.signedRupees(eco.gain_per_quintal), { hero: true }),
          figure(t('pools.totalGain'), fmt.signedRupees(eco.total_gain)),
          figure(t('compare.distance'), `${eco.vehicle_trips} × ${eco.vehicle_id}`),
        ])
      : null,

    eco?.next_milestone_quintals
      ? notice(
          t('pools.milestone', {
            qty: fmt.number(eco.next_milestone_quintals, 0),
            vehicle: eco.next_milestone_vehicle_id,
            amount: fmt.rupees(eco.next_milestone_extra_gain_per_quintal),
          }),
          'info',
          '🚚'
        )
      : null,

    simulator(pool.id, simSlot),
    simSlot,

    eco ? settlementTable(eco) : null,

    eco ? el('p', { class: 'xsmall muted', text: eco.disclaimer }) : null,
    el('div', { class: 'row row--end' }, [
      el('button', {
        type: 'button',
        class: 'btn btn--small btn--ghost',
        text: t('common.retry'),
        'aria-label': `${t('common.retry')} — ${pool.fpo_name}`,
        on: { click: reload },
      }),
    ]),
  ]);
}

function simulator(poolId, slot) {
  const qty = el('input', {
    class: 'input', type: 'number', id: `sim-qty-${poolId}`,
    inputmode: 'decimal', min: '0.5', max: '10000', step: '0.5', value: '12',
  });
  const dist = el('input', {
    class: 'input', type: 'number', id: `sim-dist-${poolId}`,
    inputmode: 'numeric', min: '0', max: '300', step: '1', value: '8',
  });

  return el('details', { class: 'disclosure' }, [
    el('summary', { text: t('pools.simulate') }),
    el('div', { class: 'disclosure__body' }, [
      el('div', { class: 'form-grid' }, [
        el('div', { class: 'field' }, [
          el('label', { class: 'field__label', for: qty.id, text: t('field.quantity') }),
          qty,
        ]),
        el('div', { class: 'field' }, [
          el('label', { class: 'field__label', for: dist.id, text: t('field.maxDistance') }),
          dist,
        ]),
      ]),
      el('p', { class: 'row' }, [
        el('button', {
          type: 'button',
          class: 'btn btn--primary',
          text: t('pools.simulateCta'),
          on: {
            click: async () => {
              render(slot, [skeleton(2)]);
              try {
                const sim = await api.simulatePool(poolId, {
                  quantity_quintals: Number(qty.value),
                  distance_to_hub_km: Number(dist.value),
                });
                const message = t('pools.yourGain', {
                  amount: fmt.rupees(sim.your_gain_total),
                  perQuintal: fmt.rupees(sim.your_gain_per_quintal),
                });
                render(slot, [
                  el('div', { class: 'notice notice--info' }, [
                    el('span', { class: 'notice__icon', 'aria-hidden': 'true', text: '🤝' }),
                    el('div', { class: 'stack' }, [
                      el('p', { class: 'strong', text: message }),
                      el('p', { class: 'xsmall', text: `${t('pools.solo')}: ${fmt.rupees(sim.your_solo_net_total)} · ${t('pools.pooledCol')}: ${fmt.rupees(sim.your_pooled_net_total)}` }),
                      el('p', { class: 'xsmall muted', text: sim.disclaimer }),
                    ]),
                  ]),
                ]);
                announce(message);
              } catch (error) {
                render(slot, [errorCard(error)]);
              }
            },
          },
        }),
      ]),
    ]),
  ]);
}

function settlementTable(eco) {
  const members = [...eco.members].sort((a, b) => b.quantity_quintals - a.quantity_quintals);
  return el('details', { class: 'disclosure detail-only' }, [
    el('summary', { text: t('pools.settlement') }),
    el('div', { class: 'disclosure__body' }, [
      el('div', { class: 'table-wrap' }, [
        el('table', {}, [
          el('caption', { text: t('legend.estimate') }),
          el('thead', {}, [
            el('tr', {}, [
              el('th', { scope: 'col', text: t('col.market') }),
              el('th', { scope: 'col', class: 'num', text: t('field.quantity') }),
              el('th', { scope: 'col', class: 'num', text: t('pools.solo') }),
              el('th', { scope: 'col', class: 'num', text: t('pools.pooledCol') }),
              el('th', { scope: 'col', class: 'num', text: t('pools.gainCol') }),
            ]),
          ]),
          el('tbody', {},
            members.map((m) =>
              el('tr', {}, [
                el('th', { scope: 'row', text: m.display_name }),
                el('td', { class: 'num', text: fmt.number(m.quantity_quintals, 1) }),
                el('td', { class: 'num', text: fmt.rupees(m.solo_net_total) }),
                el('td', { class: 'num', text: fmt.rupees(m.pooled_net_total) }),
                el('td', {
                  class: `num ${m.gain_total >= 0 ? 'pos' : 'neg'}`,
                  text: fmt.signedRupees(m.gain_total),
                }),
              ])
            )
          ),
        ]),
      ]),
    ]),
  ]);
}
