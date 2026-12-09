/**
 * Order tracking and the audit trail.
 *
 * Two things set this apart from a status column:
 *
 *  1. **The buttons come from the server.** The API returns exactly which
 *     actions are valid from the current state for this role, and the UI
 *     renders those. There is no client-side copy of the state machine to drift
 *     out of step with the real one.
 *  2. **The audit check is live.** The badge is not a stored flag; it is the
 *     result of re-walking the SHA-256 chain on request. If a past step were
 *     altered, the badge would turn red and name the step that broke.
 *
 * @module components/orders
 */

import { api, ApiError } from '../lib/api.js';
import { announce } from '../lib/a11y.js';
import { el, emptyState, render, skeleton } from '../lib/dom.js';
import * as fmt from '../lib/format.js';
import { getLocale, t } from '../lib/i18n.js';
import { errorCard, figure, infoChip, notice } from './ui.js';

/** Actions a farmer can take; anything else belongs to the buyer or the FPO. */
const FARMER_ACTION_LABELS = {
  list: 'List for buyers',
  accept: 'Accept this offer',
  reject: 'Decline the offer',
  dispatch: 'Mark as dispatched',
  raise_invoice: 'Raise the invoice',
  close: 'Close the deal',
  cancel: 'Cancel',
  dispute: 'Raise a dispute',
};

export function createOrdersView({ container, openDetail }) {
  async function run() {
    render(container, [skeleton(3)]);
    try {
      const data = await api.orders();
      if (!data.orders.length) {
        render(container, [emptyState('📋', t('orders.title'), t('orders.none'))]);
        return;
      }
      render(container, data.orders.map((entry) => orderCard(entry, { run, openDetail })));
      announce(`${data.orders.length} — ${t('nav.orders')}`);
    } catch (error) {
      if (error instanceof ApiError && error.code === 'aborted') return;
      render(container, [errorCard(error, run)]);
    }
  }

  /** Create a lot from the comparison screen, then show it. */
  async function create(payload) {
    try {
      const data = await api.createOrder(payload);
      announce(t('orders.created'));
      await run();
      return data;
    } catch (error) {
      render(container, [errorCard(error, run)]);
      announce(error.message ?? t('common.error'), 'assertive');
      return null;
    }
  }

  return { run, create };
}

function orderCard(entry, { run, openDetail }) {
  const order = entry.order;
  const audit = entry.audit;

  return el('article', { class: 'card stack', 'aria-label': `${entry.commodity_name} — ${order.status}` }, [
    el('div', { class: 'card__head' }, [
      el('div', { class: 'stack' }, [
        el('h2', { text: `${entry.commodity_name} · ${order.grade}` }),
        el('p', {
          class: 'card__lead',
          text: `${fmt.quintals(order.quantity_quintals)} · ${entry.market_name}`,
        }),
      ]),
      el('span', { class: 'spacer' }),
      infoChip(order.status.replace(/_/g, ' '), {
        variant: order.status === 'closed' ? 'verified' : 'neutral',
      }),
    ]),

    el('div', { class: 'row' }, [
      audit.valid
        ? infoChip(`✓ ${t('orders.auditValid', { count: audit.entries })}`, { variant: 'verified' })
        : infoChip(`✕ ${t('orders.auditBroken', { seq: audit.broken_at_seq })}`, { variant: 'estimate' }),
      entry.buyer_name ? infoChip(entry.buyer_name) : null,
      order.agreed_price_per_quintal
        ? infoChip(`${fmt.rupees(order.agreed_price_per_quintal)} ${t('compare.perQuintal')}`)
        : null,
    ]),

    order.agreed_price_per_quintal
      ? el('div', { class: 'stat-row' }, [
          figure(t('compare.boardPrice'), fmt.rupees(order.agreed_price_per_quintal), {
            unit: t('compare.perQuintal'),
          }),
          figure(t('compare.forLot'), fmt.rupees(order.agreed_price_per_quintal * order.quantity_quintals)),
        ])
      : null,

    entry.buyer_contact
      ? notice(`${entry.contact_note} ${entry.buyer_contact}`, 'info', '📞')
      : el('p', { class: 'xsmall muted', text: entry.contact_note }),

    actionRow(entry, run),
    timeline(order.ledger),

    el('div', { class: 'row row--end' }, [
      el('button', {
        type: 'button',
        class: 'btn btn--small btn--ghost',
        text: t('orders.auditValid', { count: audit.entries }),
        on: { click: () => showAudit(order.id, openDetail) },
      }),
    ]),
  ]);
}

function actionRow(entry, run) {
  const actions = entry.allowed_actions.filter((action) => action in FARMER_ACTION_LABELS);
  if (!actions.length) return null;

  return el('div', { class: 'stack' }, [
    el('h3', { class: 'small strong', text: t('orders.actions') }),
    el('div', { class: 'row' },
      actions.map((action) =>
        el('button', {
          type: 'button',
          class: `btn btn--small${action === 'accept' || action === 'list' ? ' btn--primary' : ''}`,
          text: FARMER_ACTION_LABELS[action],
          on: {
            click: async (event) => {
              const button = event.currentTarget;
              button.disabled = true;
              try {
                await api.orderAction(entry.order.id, { action });
                await run();
              } catch (error) {
                button.disabled = false;
                announce(error.message ?? t('common.error'), 'assertive');
              }
            },
          },
        })
      )
    ),
  ]);
}

function timeline(ledger) {
  return el('details', { class: 'disclosure detail-only' }, [
    el('summary', { text: t('orders.history') }),
    el('div', { class: 'disclosure__body' }, [
      el('ol', { class: 'timeline' },
        ledger.map((step) =>
          el('li', { class: 'timeline__item' }, [
            el('span', { class: 'timeline__dot', 'aria-hidden': 'true', text: String(step.seq) }),
            el('div', { class: 'timeline__body' }, [
              el('p', { class: 'strong small', text: step.summary }),
              el('p', { class: 'timeline__when', text: `${fmt.dateTime(step.recorded_at, getLocale())} · ${step.actor}` }),
              el('p', {
                class: 'timeline__hash',
                title: step.entry_hash,
                text: `#${fmt.shortHash(step.entry_hash)}`,
              }),
            ]),
          ])
        )
      ),
    ]),
  ]);
}

async function showAudit(orderId, openDetail) {
  const body = el('div', { class: 'stack' }, [skeleton(3)]);
  openDetail(t('orders.history'), body);
  try {
    const data = await api.audit(orderId);
    render(body, [
      data.verification.valid
        ? notice(t('orders.auditValid', { count: data.verification.entries }), 'info', '✓')
        : notice(t('orders.auditBroken', { seq: data.verification.broken_at_seq }), 'danger', '⚠'),
      el('p', { class: 'small', text: data.explanation }),
      el('div', { class: 'table-wrap' }, [
        el('table', {}, [
          el('thead', {}, [
            el('tr', {}, [
              el('th', { scope: 'col', text: '#' }),
              el('th', { scope: 'col', text: t('orders.history') }),
              el('th', { scope: 'col', text: t('col.date') }),
              el('th', { scope: 'col', text: 'hash' }),
            ]),
          ]),
          el('tbody', {},
            data.entries.map((step) =>
              el('tr', {}, [
                el('td', { class: 'num', text: String(step.seq) }),
                el('td', { text: step.summary }),
                el('td', { text: fmt.dateTime(step.recorded_at, getLocale()) }),
                el('td', { class: 'timeline__hash', title: step.entry_hash, text: fmt.shortHash(step.entry_hash) }),
              ])
            )
          ),
        ]),
      ]),
    ]);
  } catch (error) {
    render(body, [errorCard(error)]);
  }
}
