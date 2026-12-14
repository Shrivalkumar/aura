"""JavaScript snippets evaluated in the page by ``BrowserSession``.

Limitations: elements inside cross-origin iframes and closed shadow roots are
not enumerated (open shadow roots are not traversed either).
"""

from __future__ import annotations

# Enumerates visible interactive elements + headings, tags them with stable
# data-aura-ref="eN" attributes and returns a compact description.
OBSERVE_JS = r"""
(args) => {
  const SELECTOR = 'a[href], button, input, select, textarea, summary, [role], [contenteditable=""], ' +
    '[contenteditable="true"], [onclick], [tabindex]:not([tabindex="-1"]), h1, h2, h3, h4, h5, h6';
  const INTERACTIVE_ROLES = new Set(['button','link','textbox','searchbox','checkbox','radio','combobox','listbox',
    'option','menuitem','menuitemcheckbox','menuitemradio','slider','spinbutton','switch','tab','treeitem']);
  const KEEP_ROLES = new Set([...INTERACTIVE_ROLES, 'heading', 'alert', 'dialog', 'alertdialog', 'status']);
  if (typeof window.__auraNext !== 'number' || window.__auraNext < args.startRef) window.__auraNext = args.startRef;
  const vw = window.innerWidth, vh = window.innerHeight;
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const trunc = (s, n) => (s.length > n ? s.slice(0, n - 1) + '…' : s);
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    if (el.checkVisibility && !el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
    const st = getComputedStyle(el);
    return st.visibility !== 'hidden' && st.display !== 'none';
  };
  const INPUT_ROLES = { button: 'button', submit: 'button', reset: 'button', image: 'button', checkbox: 'checkbox',
    radio: 'radio', range: 'slider', number: 'spinbutton', search: 'searchbox' };
  const implicitRole = (el) => {
    const tag = el.tagName.toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'button' || tag === 'summary') return 'button';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'select') return el.multiple ? 'listbox' : 'combobox';
    if (tag === 'input') return INPUT_ROLES[(el.type || '').toLowerCase()] || 'textbox';
    if (/^h[1-6]$/.test(tag)) return 'heading';
    if (el.isContentEditable) return 'textbox';
    return 'generic';
  };
  const textOf = (n) => clean(n ? (n.innerText || n.textContent) : '');
  const accName = (el) => {
    const tag = el.tagName.toLowerCase();
    const al = clean(el.getAttribute('aria-label'));
    if (al) return al;
    const lb = el.getAttribute('aria-labelledby');
    if (lb) {
      const t = lb.split(/\s+/).map((id) => document.getElementById(id)).filter(Boolean).map(textOf).join(' ');
      if (clean(t)) return clean(t);
    }
    if (el.labels && el.labels.length) {
      const t = Array.from(el.labels).map(textOf).join(' ');
      if (clean(t)) return clean(t);
    }
    if (el.id && (tag === 'input' || tag === 'select' || tag === 'textarea')) {
      const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
      if (l && textOf(l)) return textOf(l);
    }
    if (tag === 'input' && ['submit', 'button', 'reset'].includes((el.type || '').toLowerCase())) {
      return clean(el.value) || ((el.type || '').toLowerCase() === 'submit' ? 'Submit' : '');
    }
    if (tag === 'input' && (el.type || '').toLowerCase() === 'image') return clean(el.alt) || 'Submit';
    const ph = clean(el.getAttribute('placeholder'));
    if (ph) return ph;
    const alt = clean(el.getAttribute('alt'));
    if (alt) return alt;
    if (tag === 'input' || tag === 'select' || tag === 'textarea') return clean(el.getAttribute('title'));
    const txt = textOf(el);
    if (txt) return txt;
    const img = el.querySelector('img[alt]');
    if (img && clean(img.alt)) return clean(img.alt);
    return clean(el.getAttribute('title'));
  };
  const valueOf = (el) => {
    const tag = el.tagName.toLowerCase();
    if (tag === 'input') {
      const t = (el.type || '').toLowerCase();
      if (t === 'checkbox' || t === 'radio') return el.checked ? 'checked' : 'unchecked';
      if (['submit', 'button', 'reset', 'image', 'hidden', 'file'].includes(t)) return null;
      if (t === 'password') return el.value ? '•'.repeat(Math.min(el.value.length, 12)) : '';
      return el.value;
    }
    if (tag === 'textarea') return el.value;
    if (tag === 'select') {
      return Array.from(el.selectedOptions || []).map((o) => clean(o.text)).join(', ');
    }
    if (el.isContentEditable) return trunc(textOf(el), 200);
    const ac = el.getAttribute('aria-checked');
    if (ac) return ac === 'true' ? 'checked' : 'unchecked';
    const av = el.getAttribute('aria-valuenow');
    if (av) return av;
    return null;
  };
  const attrs = (el, inView) => {
    const a = { tag: el.tagName.toLowerCase() };
    const put = (k, v, n = 120) => {
      if (v !== null && v !== undefined && String(v) !== '') a[k] = trunc(String(v), n);
    };
    put('type', el.getAttribute('type'));
    put('id', el.id);
    put('name', el.getAttribute('name'));
    put('href', el.getAttribute('href'), 300);
    put('placeholder', el.getAttribute('placeholder'));
    put('aria-label', el.getAttribute('aria-label'));
    put('title', el.getAttribute('title'));
    put('class', el.getAttribute('class'), 100);
    put('formaction', el.getAttribute('formaction'), 200);
    if (el.form || el.closest('form')) {
      a.in_form = 'true';
      const f = el.form || el.closest('form');
      put('form_action', f.getAttribute('action'), 200);
      put('form_method', f.getAttribute('method'));
    }
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') a.disabled = 'true';
    if (el.required) a.required = 'true';
    if (el.readOnly) a.readonly = 'true';
    if (el.isContentEditable) a.contenteditable = 'true';
    if (el.hasAttribute('onclick')) a.onclick = 'true';
    const lvl = /^h([1-6])$/.exec(a.tag);
    if (lvl) a.level = lvl[1];
    if (!inView) a.offscreen = 'true';
    return a;
  };
  const nodes = document.querySelectorAll(SELECTOR);
  const cands = [];
  for (let i = 0; i < nodes.length && cands.length < args.maxCandidates; i++) {
    const el = nodes[i];
    const explicit = clean(el.getAttribute('role')).split(' ')[0].toLowerCase();
    const native = el.matches('a[href],button,input,select,textarea,[onclick]');
    if (explicit && !KEEP_ROLES.has(explicit) && !native) continue;
    if (el.tagName.toLowerCase() === 'input' && (el.type || '').toLowerCase() === 'hidden') continue;
    if (!visible(el)) continue;
    const role = explicit || implicitRole(el);
    const r = el.getBoundingClientRect();
    const inView = r.bottom > 0 && r.right > 0 && r.top < vh && r.left < vw;
    let ref = el.getAttribute('data-aura-ref');
    if (!ref) {
      ref = 'e' + window.__auraNext++;
      el.setAttribute('data-aura-ref', ref);
    }
    const tag = el.tagName.toLowerCase();
    const interactive = role !== 'heading' && (INTERACTIVE_ROLES.has(role) ||
      ['a', 'button', 'input', 'select', 'textarea', 'summary'].includes(tag) || el.isContentEditable ||
      el.hasAttribute('onclick') || el.tabIndex >= 0);
    const v = valueOf(el);
    cands.push({ idx: i, inView, el: {
      ref, role, name: trunc(accName(el), 200), value: v === null ? null : trunc(String(v), 500),
      bbox: { x: r.x, y: r.y, width: r.width, height: r.height }, interactive, attributes: attrs(el, inView) } });
  }
  let chosen = cands;
  let truncated = false;
  if (cands.length > args.maxElements) {
    truncated = true;
    const inV = cands.filter((c) => c.inView);
    const off = cands.filter((c) => !c.inView);
    chosen = inV.concat(off).slice(0, args.maxElements).sort((a, b) => a.idx - b.idx);
  }
  const ae = document.activeElement;
  let focused = null;
  const editable = ae && (ae.isContentEditable || ['input', 'textarea'].includes(ae.tagName.toLowerCase()));
  if (ae && ae !== document.body && editable) {
    focused = ae.getAttribute('data-aura-ref') || ae.tagName.toLowerCase();
  }
  const body = document.body;
  return {
    url: location.href,
    title: document.title,
    text: body ? (body.innerText || '').slice(0, args.maxHashText) : '',
    elements: chosen.map((c) => c.el),
    total_candidates: cands.length,
    truncated,
    focused,
    next_ref: window.__auraNext,
    scroll: { x: window.scrollX, y: window.scrollY, height: document.documentElement.scrollHeight,
              viewport_height: vh, viewport_width: vw },
  };
}
"""

EXTRACT_JS = r"""
(args) => {
  const root = args.selector ? document.querySelector(args.selector) : document.body;
  if (!root) return null;
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const links = [];
  for (const a of root.querySelectorAll('a[href]')) {
    if (links.length >= args.maxLinks) break;
    const text = clean(a.innerText || a.textContent || a.getAttribute('aria-label') || a.title);
    links.push({ text: text.slice(0, 200), href: a.href });
  }
  const tables = [];
  for (const t of root.querySelectorAll('table')) {
    if (tables.length >= args.maxTables) break;
    const rows = [];
    for (const tr of t.querySelectorAll('tr')) {
      if (rows.length >= args.maxRows) break;
      rows.push(Array.from(tr.querySelectorAll('th,td')).slice(0, 30).map((c) => clean(c.innerText).slice(0, 200)));
    }
    tables.push(rows);
  }
  return { text: (root.innerText || '').slice(0, args.maxChars), links, tables };
}
"""

SCROLL_JS = r"""
(args) => {
  const el = args.ref ? document.querySelector('[data-aura-ref="' + args.ref + '"]') : null;
  if (args.ref && !el) return null;
  const target = el || document.scrollingElement || document.documentElement;
  const before = { x: target.scrollLeft, y: target.scrollTop };
  const opts = { left: args.dx, top: args.dy, behavior: 'instant' };
  if (el) { el.scrollBy(opts); } else { window.scrollBy(opts); }
  return { before, after: { x: target.scrollLeft, y: target.scrollTop } };
}
"""

FIELD_VALUE_JS = r"""
(el) => {
  const tag = el.tagName.toLowerCase();
  const type = (el.getAttribute('type') || '').toLowerCase();
  let value;
  if (tag === 'input' || tag === 'textarea' || tag === 'select') value = el.value;
  else if (el.isContentEditable) value = el.innerText;
  else value = null;
  return { tag, type, value, is_password: tag === 'input' && type === 'password' };
}
"""

ACTIVE_FIELD_JS = r"""
() => {
  const el = document.activeElement;
  if (!el || el === document.body) return null;
  const tag = el.tagName.toLowerCase();
  const type = (el.getAttribute('type') || '').toLowerCase();
  let value = null;
  if (tag === 'input' || tag === 'textarea' || tag === 'select') value = el.value;
  else if (el.isContentEditable) value = el.innerText;
  return { tag, type, value, is_password: tag === 'input' && type === 'password',
           ref: el.getAttribute('data-aura-ref') };
}
"""
