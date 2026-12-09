/**
 * Safe DOM construction.
 *
 * There is no `innerHTML` anywhere in this front end. Market names, buyer
 * names, AI-written advice and API error messages all end up on screen, and
 * any of them could carry markup; `textContent` makes that structurally
 * impossible rather than a thing to remember.
 *
 * Dynamic sizing (bar widths, progress) is done with CSS custom properties via
 * `setProperty`, not with a `style` attribute, so the Content-Security-Policy
 * can forbid inline styles outright.
 *
 * @module lib/dom
 */

/**
 * Create an element.
 *
 * @param {string} tag
 * @param {Object} [props] - `class`, `text`, `html` is deliberately unsupported.
 *   `on` holds event listeners, `vars` holds CSS custom properties, `data` holds
 *   dataset entries; anything else becomes an attribute.
 * @param {Array<Node|string|null|undefined|false>} [children]
 * @returns {HTMLElement}
 */
export function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);

  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;

    if (key === 'text') {
      node.textContent = String(value);
    } else if (key === 'class') {
      node.className = Array.isArray(value) ? value.filter(Boolean).join(' ') : String(value);
    } else if (key === 'on') {
      for (const [event, handler] of Object.entries(value)) {
        node.addEventListener(event, handler);
      }
    } else if (key === 'vars') {
      for (const [name, v] of Object.entries(value)) {
        node.style.setProperty(name, String(v));
      }
    } else if (key === 'data') {
      for (const [name, v] of Object.entries(value)) {
        node.dataset[name] = String(v);
      }
    } else if (value === true) {
      node.setAttribute(key, '');
    } else {
      node.setAttribute(key, String(value));
    }
  }

  append(node, children);
  return node;
}

/** Create an SVG element (needs the SVG namespace, so `el` cannot do it). */
export function svg(tag, props = {}, children = []) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'text') node.textContent = String(value);
    else node.setAttribute(key, String(value));
  }
  append(node, children);
  return node;
}

/** Append children, flattening arrays and skipping empty values. */
export function append(parent, children) {
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === null || child === undefined || child === false || child === '') continue;
    if (Array.isArray(child)) append(parent, child);
    else parent.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return parent;
}

/** Replace a container's children in one go. */
export function render(container, children) {
  container.replaceChildren();
  append(container, children);
  return container;
}

/** `document.querySelector`, but throws instead of returning null. */
export function must(selector, root = document) {
  const found = root.querySelector(selector);
  if (!found) throw new Error(`Expected element '${selector}' to exist`);
  return found;
}

/** Fill an existing `<select>` with options, preserving the current value if still valid. */
export function fillSelect(select, options, { value } = {}) {
  const previous = value ?? select.value;
  select.replaceChildren(
    ...options.map((opt) => el('option', { value: opt.value, text: opt.label, lang: opt.lang }))
  );
  const match = options.find((opt) => opt.value === previous);
  select.value = match ? previous : (options[0]?.value ?? '');
  return select.value;
}

/** A labelled loading placeholder that also announces itself to assistive tech. */
export function skeleton(lines = 3) {
  return el('div', { class: 'card', role: 'status', 'aria-busy': 'true' }, [
    el('span', { class: 'visually-hidden', text: 'Loading…' }),
    ...Array.from({ length: lines }, () => el('div', { class: 'skeleton skeleton--line' })),
  ]);
}

/** An empty / error state with an optional retry action. */
export function emptyState(icon, title, body, action) {
  return el('div', { class: 'card' }, [
    el('div', { class: 'empty' }, [
      el('span', { class: 'empty__icon', 'aria-hidden': 'true', text: icon }),
      el('p', { class: 'strong', text: title }),
      body ? el('p', { class: 'small', text: body }) : null,
      action ?? null,
    ]),
  ]);
}
