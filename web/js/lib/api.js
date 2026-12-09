/**
 * HTTP client for the MandiSetu API.
 *
 * Responsibilities kept here so no view has to think about them:
 *  - attaching the session token;
 *  - turning the server's `{error: {...}}` envelope into a typed `ApiError`
 *    with a message safe to show a farmer and a `requestId` for support;
 *  - cancelling an in-flight request when a newer one supersedes it, so a slow
 *    answer can never overwrite a fast newer one;
 *  - a hard timeout, because a farmer on a weak signal needs an answer or an
 *    error, not an indefinite spinner.
 *
 * @module lib/api
 */

const BASE = '/api';
const TIMEOUT_MS = 15000;
const SESSION_KEY = 'mandisetu.session';

/** An error the UI can display, with the server's request id attached. */
export class ApiError extends Error {
  constructor(message, { status = 0, code = 'network_error', requestId = null, details = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
  }

  /** True when retrying the same request could plausibly succeed. */
  get retryable() {
    return this.status === 0 || this.status === 429 || this.status >= 500;
  }
}

let token = null;
const inFlight = new Map();

function readStoredToken() {
  try {
    return window.sessionStorage.getItem(SESSION_KEY);
  } catch {
    return null; // Private mode, or storage disabled. Not fatal.
  }
}

function writeStoredToken(value) {
  try {
    window.sessionStorage.setItem(SESSION_KEY, value);
  } catch {
    /* Ignore: the token lives in memory for this page either way. */
  }
}

/**
 * Ensure a session token exists, creating one if needed.
 *
 * Sessions are anonymous: no password, no phone number, nothing personal. The
 * token is held in `sessionStorage` rather than a cookie so it is never sent
 * automatically with a cross-site request.
 */
export async function ensureSession() {
  if (token) return token;
  token = readStoredToken();
  if (token) return token;

  const data = await request('POST', '/session', { body: { role: 'farmer' } });
  token = data.token;
  writeStoredToken(token);
  return token;
}

/** Drop the session (used when the server says it is no longer valid). */
export function clearSession() {
  token = null;
  try {
    window.sessionStorage.removeItem(SESSION_KEY);
  } catch {
    /* Ignore. */
  }
}

/**
 * Perform an API request.
 *
 * @param {'GET'|'POST'} method
 * @param {string} path - Relative to `/api`.
 * @param {Object} [options]
 * @param {Object} [options.body] - JSON body for POST.
 * @param {Object} [options.query] - Query parameters; empty values are dropped.
 * @param {boolean} [options.auth] - Attach the session token.
 * @param {string} [options.key] - Cancellation key; a new request with the same
 *   key aborts the previous one.
 * @returns {Promise<Object>}
 * @throws {ApiError}
 */
export async function request(method, path, options = {}) {
  const { body, query, auth = false, key } = options;

  if (key && inFlight.has(key)) {
    inFlight.get(key).abort();
  }

  const controller = new AbortController();
  if (key) inFlight.set(key, controller);
  const timer = window.setTimeout(() => controller.abort('timeout'), TIMEOUT_MS);

  const url = new URL(`${BASE}${path}`, window.location.origin);
  for (const [name, value] of Object.entries(query ?? {})) {
    if (value === null || value === undefined || value === '') continue;
    url.searchParams.set(name, String(value));
  }

  const headers = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (auth) {
    const sessionToken = await ensureSession();
    headers.Authorization = `Bearer ${sessionToken}`;
  }

  let response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
      credentials: 'same-origin',
      cache: 'no-store',
    });
  } catch (cause) {
    if (controller.signal.aborted && controller.signal.reason !== 'timeout') {
      throw new ApiError('Request superseded', { code: 'aborted' });
    }
    throw new ApiError(
      'Could not reach MandiSetu. Check your connection and try again.',
      { code: 'network_error' }
    );
  } finally {
    window.clearTimeout(timer);
    if (key && inFlight.get(key) === controller) inFlight.delete(key);
  }

  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (!response.ok) {
    const envelope = payload?.error ?? {};
    if (response.status === 401) clearSession();
    throw new ApiError(
      envelope.message || 'Something went wrong. Please try again.',
      {
        status: response.status,
        code: envelope.code || `http_${response.status}`,
        requestId: envelope.request_id || response.headers.get('X-Request-Id'),
        details: envelope.details ?? null,
      }
    );
  }

  return payload ?? {};
}

export const api = {
  meta: () => request('GET', '/meta'),
  catalog: () => request('GET', '/catalog'),
  prices: (query) => request('GET', '/prices', { query, key: 'prices' }),
  datasetPrices: (query) => request('GET', '/prices/dataset', { query, key: 'dataset-prices' }),
  trend: (query) => request('GET', '/prices/trend', { query, key: 'trend' }),
  compare: (body) => request('POST', '/compare', { body, key: 'compare' }),
  advisor: (body) => request('POST', '/advisor', { body, key: 'advisor' }),
  pools: (query) => request('GET', '/pools', { query, key: 'pools' }),
  pool: (id) => request('GET', `/pools/${encodeURIComponent(id)}`, { key: 'pool' }),
  simulatePool: (id, body) =>
    request('POST', `/pools/${encodeURIComponent(id)}/simulate`, { body, key: 'pool-sim' }),
  joinPool: (id, body) =>
    request('POST', `/pools/${encodeURIComponent(id)}/join`, { body, auth: true }),
  buyers: (query) => request('GET', '/buyers', { query, key: 'buyers' }),
  orders: () => request('GET', '/orders', { auth: true, key: 'orders' }),
  createOrder: (body) => request('POST', '/orders', { body, auth: true }),
  orderAction: (id, body) =>
    request('POST', `/orders/${encodeURIComponent(id)}/actions`, { body, auth: true }),
  audit: (id) => request('GET', `/orders/${encodeURIComponent(id)}/audit`, { auth: true }),
};
