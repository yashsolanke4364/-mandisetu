/**
 * Buyer discovery.
 *
 * The card deliberately refuses to render a single "trusted" badge. It shows
 * the checks that passed and, with equal prominence, the checks that are
 * missing — because a platform that vouches for a buyer is taking on a
 * liability it cannot honour, and a farmer deciding who to trust with a
 * season's crop deserves the evidence rather than the verdict.
 *
 * Phone numbers are not here. The API withholds them until a deal is accepted,
 * so browsing the market never hands out anyone's contact details.
 *
 * @module components/buyers
 */

import { api, ApiError } from '../lib/api.js';
import { announce } from '../lib/a11y.js';
import { el, emptyState, render, skeleton } from '../lib/dom.js';
import * as fmt from '../lib/format.js';
import { t } from '../lib/i18n.js';
import { errorCard, infoChip, notice } from './ui.js';

const LEVEL_KEY = {
  unverified: 'buyers.level.unverified',
  basic: 'buyers.level.basic',
  standard: 'buyers.level.standard',
  enhanced: 'buyers.level.enhanced',
};

const CHECK_LABELS = [
  ['gstin_verified', 'GST'],
  ['apmc_licence_verified', 'APMC'],
  ['bank_account_verified', 'Bank'],
];

export function createBuyersView({ container }) {
  let current = null;

  async function run({ commodityId, quantity }) {
    current = { commodityId, quantity };
    render(container, [skeleton(4)]);
    try {
      const data = await api.buyers({
        commodity_id: commodityId,
        quantity_quintals: quantity,
      });
      if (!data.buyers.length) {
        render(container, [emptyState('🧾', t('compare.empty'))]);
        return;
      }
      render(container, [
        notice(t('buyers.contactLocked'), 'info', '🔒'),
        ...data.buyers.map(buyerCard),
      ]);
      announce(`${data.buyers.length} — ${t('nav.buyers')}`);
    } catch (error) {
      if (error instanceof ApiError && error.code === 'aborted') return;
      render(container, [errorCard(error, () => run(current))]);
    }
  }

  return { run };
}

function buyerCard(card) {
  const buyer = card.buyer;
  const verification = buyer.verification;
  const passed = CHECK_LABELS.filter(([field]) => verification[field]).map(([, label]) => label);

  return el('article', { class: 'card stack', 'aria-label': buyer.name }, [
    el('div', { class: 'card__head' }, [
      el('div', { class: 'stack' }, [
        el('h2', { text: buyer.name }),
        el('p', { class: 'card__lead', text: `${buyer.kind.replace('_', ' ')} · ${buyer.district}, ${buyer.state}` }),
      ]),
      el('span', { class: 'spacer' }),
      infoChip(t(LEVEL_KEY[card.verification_level]), {
        variant: card.verification_level === 'enhanced' ? 'verified' : 'estimate',
      }),
    ]),

    el('div', { class: 'row' }, [
      infoChip(t('buyers.minLot', { qty: fmt.quintals(buyer.min_lot_quintals, 0) })),
      infoChip(t('buyers.payment', { days: buyer.avg_payment_days })),
      infoChip(t('buyers.deals', { count: fmt.number(buyer.completed_deals) })),
      infoChip(`★ ${buyer.rating.toFixed(1)}`),
      card.distance_km !== null ? infoChip(`${fmt.number(card.distance_km, 0)} km`) : null,
    ]),

    el('div', { class: 'stack' }, [
      el('h3', { class: 'small strong', text: t('buyers.checks') }),
      el('ul', {}, CHECK_LABELS.map(([field, label]) =>
        el('li', { class: 'small' }, [
          el('span', { 'aria-hidden': 'true', text: verification[field] ? '✓ ' : '✕ ' }),
          el('span', { text: `${label}: ` }),
          el('span', {
            class: verification[field] ? 'pos' : 'neg',
            text: verification[field] ? 'checked' : 'not checked',
          }),
        ])
      )),
      verification.verified_on
        ? el('p', { class: 'xsmall muted', text: `${t('col.date')}: ${verification.verified_on}` })
        : null,
      card.missing_checks.length
        ? notice(t('buyers.missing', { list: card.missing_checks.join(', ') }), 'warn', '⚠')
        : null,
      passed.length === CHECK_LABELS.length
        ? el('p', { class: 'xsmall muted', text: t('legend.verified') })
        : null,
    ]),

    el('p', { class: 'xsmall muted', text: card.contact_note }),
  ]);
}
