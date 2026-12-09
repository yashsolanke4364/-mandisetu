/**
 * Renders the AI advisor's answer.
 *
 * The whole panel is wrapped in the AI SUGGESTION chip and ends with the
 * server's disclaimer, both of which are non-negotiable: this is the one place
 * in the product where a machine is putting sentences in front of a farmer who
 * may act on them with their year's income.
 *
 * It also says which generator wrote it. When no Gemini key is configured the
 * deterministic rule engine answers instead — in the same six languages and the
 * same structure — and the farmer is told so rather than being left to assume
 * a model was involved.
 *
 * @module components/advisor
 */

import { el } from '../lib/dom.js';
import { t } from '../lib/i18n.js';
import { provenanceChip, speakButton } from './ui.js';

const GENERATOR_LABEL = {
  gemini: 'Gemini',
  rule_engine: 'MandiSetu',
};

/** Loading placeholder sized like the real panel, to avoid a layout jump. */
export function adviceSkeleton() {
  return el('div', { class: 'advice', role: 'status', 'aria-busy': 'true' }, [
    el('span', { class: 'visually-hidden', text: t('advisor.working') }),
    el('div', { class: 'skeleton skeleton--line' }),
    el('div', { class: 'skeleton skeleton--line' }),
    el('div', { class: 'skeleton skeleton--card' }),
  ]);
}

/**
 * @param {Object} answer - An `AdvisorAnswer` from the API.
 * @returns {HTMLElement}
 */
export function renderAdvice(answer) {
  const spoken = [
    answer.headline,
    answer.summary,
    ...answer.actions.map((a) => `${a.label}. ${a.detail}`),
  ].join(' ');

  return el('section', {
    class: 'advice',
    lang: answer.language,
    'aria-label': t('advisor.title'),
  }, [
    el('div', { class: 'row' }, [
      provenanceChip('ai_suggestion', answer.disclaimer),
      el('span', {
        class: 'xsmall muted',
        text: t('advisor.by', { generator: GENERATOR_LABEL[answer.generator] ?? answer.generator }),
      }),
      el('span', { class: 'spacer' }),
      speakButton(() => spoken, answer.language),
    ]),

    el('h3', { class: 'advice__headline', text: answer.headline }),
    el('p', { class: 'advice__summary', text: answer.summary }),

    answer.actions.length
      ? el('div', {}, [
          el('h4', { class: 'advice__section-title', text: t('advisor.actions') }),
          el('ol', { class: 'advice__actions' },
            answer.actions.map((action) =>
              el('li', { class: 'advice__action' }, [
                el('strong', { text: action.label }),
                el('span', { text: action.detail }),
              ])
            )
          ),
        ])
      : null,

    answer.risks.length
      ? el('div', {}, [
          el('h4', { class: 'advice__section-title', text: t('advisor.risks') }),
          el('ul', {}, answer.risks.map((risk) => el('li', { class: 'small', text: risk }))),
        ])
      : null,

    answer.questions_to_ask_buyer.length
      ? el('div', { class: 'detail-only' }, [
          el('h4', { class: 'advice__section-title', text: t('advisor.questions') }),
          el('ul', {},
            answer.questions_to_ask_buyer.map((q) => el('li', { class: 'small', text: q }))
          ),
        ])
      : null,

    el('p', { class: 'xsmall muted', text: answer.disclaimer }),
  ]);
}
