/**
 * Number, money and date formatting.
 *
 * Amounts use Indian digit grouping (12,34,567 — not 1,234,567). `Intl` does
 * this correctly for the `en-IN` locale, and there is a matching Python
 * implementation in `app/formatting.py` so the server and the browser never
 * disagree about how a figure looks.
 *
 * @module lib/format
 */

const groupers = new Map();

function grouper(decimals) {
  if (!groupers.has(decimals)) {
    groupers.set(
      decimals,
      new Intl.NumberFormat('en-IN', {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
      })
    );
  }
  return groupers.get(decimals);
}

/** `12,34,567` */
export function number(value, decimals = 0) {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return grouper(decimals).format(value);
}

/** `₹12,34,567` */
export function rupees(value, decimals = 0) {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `₹${number(value, decimals)}`;
}

/** `+₹3,544` / `−₹820` — the sign is explicit because the direction is the point. */
export function signedRupees(value, decimals = 0) {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  if (Math.round(value) === 0) return '—';
  const sign = value > 0 ? '+' : '−';
  return `${sign}₹${number(Math.abs(value), decimals)}`;
}

/** `12.5 qtl` */
export function quintals(value, decimals = 1) {
  return `${number(value, decimals)} qtl`;
}

/** `9 Dec 2026` in the active locale, falling back to the ISO string. */
export function shortDate(iso, locale = 'en-IN') {
  if (!iso) return '—';
  const date = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(date.getTime())) return String(iso);
  try {
    return new Intl.DateTimeFormat(locale, { day: 'numeric', month: 'short', year: 'numeric' }).format(date);
  } catch {
    return String(iso);
  }
}

/** `9 Dec, 2:45 pm` for timestamps in the audit trail. */
export function dateTime(iso, locale = 'en-IN') {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso);
  try {
    return new Intl.DateTimeFormat(locale, {
      day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit',
    }).format(date);
  } catch {
    return date.toISOString();
  }
}

/** `82%` */
export function percent(value, decimals = 0) {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${number(value, decimals)}%`;
}

/** First 10 characters of a hash, for display. The full value is in the title. */
export function shortHash(hash) {
  return hash ? `${hash.slice(0, 10)}…` : '—';
}
