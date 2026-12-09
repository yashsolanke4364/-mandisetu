/**
 * Accessibility helpers.
 *
 * Three things a single-page app has to do deliberately, because the browser
 * no longer does them for free once navigation stops being navigation:
 *
 *  1. **Announce.** When a result appears without a page load, a screen-reader
 *     user gets no signal. Every async view reports through `announce()`.
 *  2. **Move focus.** After switching tabs or loading results, focus goes to
 *     the new heading, so the next Tab press continues from the right place.
 *  3. **Implement the real tab pattern.** Arrow keys move between tabs, Home
 *     and End jump to the ends, and only the selected tab is in the tab order
 *     (WAI-ARIA Authoring Practices, "Tabs with manual activation").
 *
 * @module lib/a11y
 */

let politeRegion = null;
let assertiveRegion = null;

function region(kind) {
  if (kind === 'assertive') {
    assertiveRegion ??= document.getElementById('live-assertive');
    return assertiveRegion;
  }
  politeRegion ??= document.getElementById('live-polite');
  return politeRegion;
}

/**
 * Announce a message to assistive technology.
 *
 * The region is cleared first: setting identical text twice produces no
 * announcement at all in several screen readers, which silently loses the
 * second of two identical results.
 *
 * @param {string} message
 * @param {'polite'|'assertive'} [priority]
 */
export function announce(message, priority = 'polite') {
  const node = region(priority);
  if (!node) return;
  node.textContent = '';
  window.setTimeout(() => {
    node.textContent = message;
  }, 50);
}

/** Move focus to an element that is not normally focusable (a heading, a panel). */
export function focusTarget(node) {
  if (!node) return;
  if (!node.hasAttribute('tabindex')) node.setAttribute('tabindex', '-1');
  node.focus({ preventScroll: false });
}

/**
 * Wire up a WAI-ARIA tab list.
 *
 * @param {Object} options
 * @param {HTMLElement} options.tablist
 * @param {(id: string) => void} options.onSelect - Called with the panel id.
 * @returns {{select: (tabId: string) => void, current: () => string}}
 */
export function createTabs({ tablist, onSelect }) {
  const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));

  function select(tabId, { focus = false } = {}) {
    for (const tab of tabs) {
      const selected = tab.id === tabId;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      const panel = document.getElementById(tab.getAttribute('aria-controls'));
      if (panel) panel.hidden = !selected;
      if (selected && focus) tab.focus();
    }
    const active = tabs.find((tab) => tab.id === tabId);
    if (active) onSelect(active.getAttribute('aria-controls'));
  }

  for (const tab of tabs) {
    tab.addEventListener('click', () => select(tab.id));
    tab.addEventListener('keydown', (event) => {
      const index = tabs.indexOf(tab);
      let next = null;
      switch (event.key) {
        case 'ArrowRight': next = tabs[(index + 1) % tabs.length]; break;
        case 'ArrowLeft': next = tabs[(index - 1 + tabs.length) % tabs.length]; break;
        case 'Home': next = tabs[0]; break;
        case 'End': next = tabs[tabs.length - 1]; break;
        default: return;
      }
      event.preventDefault();
      select(next.id, { focus: true });
    });
  }

  return {
    select: (tabId) => select(tabId),
    current: () => tabs.find((tab) => tab.getAttribute('aria-selected') === 'true')?.id ?? tabs[0].id,
  };
}

/**
 * Open a `<dialog>` with focus management.
 *
 * `showModal()` handles the focus trap and Escape; what it does not do is put
 * focus back where it came from, which this does.
 */
export function openDialog(dialog, { onClose } = {}) {
  const opener = document.activeElement;
  const handleClose = () => {
    dialog.removeEventListener('close', handleClose);
    if (opener instanceof HTMLElement) opener.focus();
    onClose?.();
  };
  dialog.addEventListener('close', handleClose);
  dialog.showModal();
}
