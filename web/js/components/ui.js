/**
 * Shared presentational pieces.
 *
 * The provenance chip is the most important component in this product. Every
 * figure on screen is either a published record, a calculation, or something a
 * language model wrote, and the problem statement is explicit that those must
 * never blur together. So the chip carries three signals at once — colour, a
 * glyph, and a word — and is never rendered as colour alone, which also makes
 * it readable to a colour-blind user and in a screenshot printed in grey.
 *
 * @module components/ui
 */

import { el, svg } from '../lib/dom.js';
import { t } from '../lib/i18n.js';
import * as fmt from '../lib/format.js';
import { isSupported, speak, stop } from '../lib/voice.js';

const CHIP_SPECS = {
  verified: { cls: 'chip--verified', glyph: '✓', key: 'chip.verified' },
  estimate: { cls: 'chip--estimate', glyph: '≈', key: 'chip.estimate' },
  ai_suggestion: { cls: 'chip--ai', glyph: '✦', key: 'chip.ai' },
};

/**
 * A provenance chip.
 * @param {'verified'|'estimate'|'ai_suggestion'} kind
 * @param {string} [title] - Extra detail, shown on hover and to screen readers.
 */
export function provenanceChip(kind, title) {
  const spec = CHIP_SPECS[kind] ?? CHIP_SPECS.estimate;
  return el('span', { class: `chip ${spec.cls}`, title }, [
    el('span', { class: 'chip__glyph', 'aria-hidden': 'true', text: spec.glyph }),
    el('span', { text: t(spec.key) }),
  ]);
}

/** A neutral chip for secondary facts (distance, grade, vehicle). */
export function infoChip(text, { title, variant = 'neutral' } = {}) {
  return el('span', { class: `chip chip--${variant}`, title, text });
}

/** A labelled figure: small caps label over a tabular number. */
export function figure(label, value, { hero = false, unit, title } = {}) {
  return el('div', { class: 'figure', title }, [
    el('span', { class: 'figure__label', text: label }),
    el('span', { class: `figure__value${hero ? ' figure__value--hero' : ''}`, text: value }),
    unit ? el('span', { class: 'figure__unit', text: unit }) : null,
  ]);
}

/** An error card with a retry button and the support request id. */
export function errorCard(error, onRetry) {
  return el('div', { class: 'card' }, [
    el('div', { class: 'notice notice--danger' }, [
      el('span', { class: 'notice__icon', 'aria-hidden': 'true', text: '⚠' }),
      el('div', {}, [
        el('p', { class: 'strong', text: error?.message ?? t('common.error') }),
        error?.requestId
          ? el('p', { class: 'xsmall', text: `Reference: ${error.requestId}` })
          : null,
      ]),
    ]),
    onRetry && error?.retryable !== false
      ? el('p', { class: 'row row--end' }, [
          el('button', {
            class: 'btn btn--small',
            type: 'button',
            text: t('common.retry'),
            on: { click: onRetry },
          }),
        ])
      : null,
  ]);
}

/** An informational notice, used for staleness and demo-data warnings. */
export function notice(text, variant = 'info', icon = 'ℹ') {
  return el('div', { class: `notice notice--${variant}` }, [
    el('span', { class: 'notice__icon', 'aria-hidden': 'true', text: icon }),
    el('p', { class: 'small', text }),
  ]);
}

/**
 * A read-aloud toggle.
 *
 * Returns `null` when the browser cannot speak, so callers can drop it into a
 * children array without checking.
 */
export function speakButton(getText, language) {
  if (!isSupported()) return null;

  const label = el('span', { text: t('a11y.readAloud') });
  const button = el('button', {
    type: 'button',
    class: 'btn btn--small btn--ghost',
    'aria-pressed': 'false',
    on: {
      click: () => {
        const active = button.getAttribute('aria-pressed') === 'true';
        if (active) {
          stop();
          button.setAttribute('aria-pressed', 'false');
          label.textContent = t('a11y.readAloud');
          return;
        }
        const started = speak(getText(), language, {
          onEnd: () => {
            button.setAttribute('aria-pressed', 'false');
            label.textContent = t('a11y.readAloud');
          },
        });
        if (started) {
          button.setAttribute('aria-pressed', 'true');
          label.textContent = t('a11y.stopReading');
        }
      },
    },
  }, [el('span', { 'aria-hidden': 'true', text: '🔊' }), label]);

  return button;
}

/** A progress bar with an accessible value. */
export function progressBar(pct, label) {
  return el('div', {
    class: 'progress',
    role: 'progressbar',
    'aria-valuenow': Math.round(pct),
    'aria-valuemin': '0',
    'aria-valuemax': '100',
    'aria-label': label,
  }, [
    el('span', {
      class: `progress__fill${pct >= 100 ? ' progress__fill--full' : ''}`,
      vars: { '--pct': `${Math.min(100, Math.max(0, pct))}%` },
    }),
  ]);
}

/**
 * A price sparkline.
 *
 * The chart is `role="img"` with a `<title>` and `<desc>`, and every caller
 * also renders the same series as a real table behind a disclosure — a line a
 * screen reader cannot read is decoration, not information.
 */
export function sparkline(points, { width = 320, height = 72, label } = {}) {
  if (!points || points.length < 2) return null;

  const values = points.map((p) => p.modal_price);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const stepX = width / (points.length - 1);
  const pad = 6;
  const usable = height - pad * 2;

  const path = points
    .map((p, i) => {
      const x = (i * stepX).toFixed(1);
      const y = (pad + usable - ((p.modal_price - min) / span) * usable).toFixed(1);
      return `${i === 0 ? 'M' : 'L'}${x},${y}`;
    })
    .join(' ');

  const first = values[0];
  const last = values[values.length - 1];
  const direction = last > first ? 'risen' : last < first ? 'eased' : 'stayed level';

  return svg('svg', {
    class: 'sparkline',
    viewBox: `0 0 ${width} ${height}`,
    preserveAspectRatio: 'none',
    role: 'img',
    'aria-label': label,
  }, [
    svg('title', { text: label ?? 'Recent prices' }),
    svg('desc', {
      text:
        `${points.length} published prices, from ${fmt.rupees(first)} to ${fmt.rupees(last)} ` +
        `per quintal. Prices have ${direction}. The lowest was ${fmt.rupees(min)} and the ` +
        `highest ${fmt.rupees(max)}.`,
    }),
    svg('path', { class: 'sparkline__line', d: path }),
  ]);
}

/** The data table that accompanies every sparkline. */
export function seriesTable(points, caption) {
  return el('details', { class: 'disclosure' }, [
    el('summary', { text: caption }),
    el('div', { class: 'disclosure__body' }, [
      el('div', { class: 'table-wrap' }, [
        el('table', {}, [
          el('thead', {}, [
            el('tr', {}, [
              el('th', { scope: 'col', text: t('col.date') }),
              el('th', { scope: 'col', class: 'num', text: t('col.modal') }),
            ]),
          ]),
          el('tbody', {},
            points.map((p) =>
              el('tr', {}, [
                el('td', { text: fmt.shortDate(p.on) }),
                el('td', { class: 'num', text: fmt.rupees(p.modal_price) }),
              ])
            )
          ),
        ]),
      ]),
    ]),
  ]);
}
