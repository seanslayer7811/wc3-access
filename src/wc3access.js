// WC3 Access menu reader. Runs inside Warcraft III's menu pages (injected over DevTools by
// winmm.dll) and speaks through window.wc3aSpeak, a DevTools binding the DLL sends to Tolk.
// The menus are Preact 8 components: event handlers sit in element._listeners and component
// instances in element._component.
//
// Keys while a menu is up (most are caught by the DLL's keyboard hook and passed to A.key):
//   Up / Down, Tab / Shift+Tab   previous / next control on the screen
//   Home / End                   first / last control
//   Enter / Space                activate the control (on a dropdown: open its list)
//   Left / Right                 change a slider, checkbox or dropdown
//   F1                           help text (tooltip) of the control
//   F2                           read the whole screen
//   F3                           repeat the current control
//   Escape on the main menu      press twice to exit the game
(function start() {
  // Injected before the page exists on each load: wait for the document.
  if (!document.body) { document.addEventListener('DOMContentLoaded', start, { once: true }); return; }
  // A newer copy (reconnect or development reload) replaces the old one, keeping what was
  // already announced so the current screen is not read again.
  const prev = window.__wc3a;
  if (prev) { if (prev.dispose) prev.dispose(); else return; }
  const A = (window.__wc3a = { items: [], index: -1, screenKey: '', lastSpoken: '', list: null });
  if (prev && prev.announced) { A.announced = prev.announced; A.index = prev.index; }
  const cleanup = [];
  function on(target, type, fn, opts) { target.addEventListener(type, fn, opts); cleanup.push(() => target.removeEventListener(type, fn, opts)); }
  A.dispose = () => { cleanup.forEach(f => f()); if (window.__wc3a === A) window.__wc3a = null; };

  // ---------- state for the DLL's key hook ----------
  // "#<menu><typing><main><offline>": a menu with controls is up / an edit field has focus /
  // main menu / the last game path started from Single Player (the in-game scanner only runs
  // then). The offline flag is kept on window so it survives a reconnect.
  let lastState = '';
  function isTyping() {
    const ae = document.activeElement;
    return !!(ae && (ae.tagName === 'TEXTAREA' || (ae.tagName === 'INPUT' && !/^(checkbox|radio|range|button|submit)$/i.test(ae.type))));
  }
  function onMainMenu() {
    const names = A.items.map(e => label(e).toLowerCase());
    return A.root === document.body && names.includes('single player') && names.includes('multiplayer');
  }
  function sendState() {
    const menu = A.items.length > 0 && document.visibilityState === 'visible';
    const main = onMainMenu();
    const s = '#' + (menu ? 1 : 0) + (isTyping() ? 1 : 0) + (main ? 1 : 0) + (window.__wc3aOffline ? 1 : 0);
    if (s === lastState) return;
    lastState = s;
    try { window.wc3aSpeak(s); } catch (e) {}
  }

  // ---------- speech ----------
  function speak(text, interrupt) {
    text = clean(text);
    if (!text) return;
    A.lastSpoken = text;
    const msg = (interrupt === false ? '+' : '!') + text;
    try { window.wc3aSpeak(msg); } catch (e) { (A.pending = A.pending || []).push(msg); }
  }
  function flushPending() {
    if (!A.pending || typeof window.wc3aSpeak !== 'function') return;
    const p = A.pending; A.pending = null;
    p.forEach(m => window.wc3aSpeak(m));
  }
  // Hotkey letters are separate spans, which can leave "CAmpaign": lower the stray capital.
  function clean(t) {
    return (t || '').replace(/\s+/g, ' ').trim().replace(/\b([A-Z])([A-Z])([a-z]{2,})/g, (m, a, b, c) => a + b.toLowerCase() + c);
  }
  function cls(el) { return el && typeof el.className === 'string' ? el.className : ''; }

  // Visible text of an element, without tooltips (they hold help text, read with F1).
  // With commas set, separate blocks of text are joined with ", " ("Human Campaign, The
  // Scourge of Lordaeron").
  function textOf(el, commas) {
    if (!el) return '';
    let out = '';
    const walk = n => {
      if (n.nodeType === 3) { out += n.nodeValue; return; }
      if (n.nodeType !== 1) return;
      if (/(^|\s)(Tooltip|TooltipContent)(\s|$)/.test(cls(n))) return;
      if (n !== el && /(^|\s)PopupMenu(\s|$)/.test(cls(n))) return;   // a menu opened inside it
      const s = getComputedStyle(n);
      if (s.display === 'none' || s.visibility === 'hidden') return;
      if (n.tagName === 'INPUT' || n.tagName === 'SELECT' || n.tagName === 'TEXTAREA') return;
      const block = /^(block|flex|grid|list-item|table)/.test(s.display);
      if (block) out += '\n';
      for (const c of n.childNodes) walk(c);
      if (block) out += '\n';
    };
    walk(el);
    if (!commas) return clean(out);
    // "Map Size:" + "Small" -> "Map Size: Small"
    return out.split('\n').map(clean).filter(Boolean).reduce((acc, p) => {
      if (acc && /:$/.test(acc)) return acc + ' ' + p;
      return acc ? acc + ', ' + p : p;
    }, '');
  }

  // ---------- finding controls ----------
  function handlers(el) {
    const l = el._listeners;
    if (l && (l.click || l.mousedown || l.mouseup || l.change || l.input)) return true;
    for (const k in el) {
      if (k.startsWith('__reactEventHandlers$') || k.startsWith('__reactProps$')) {
        const p = el[k];
        return !!(p && (p.onClick || p.onMouseDown || p.onMouseUp || p.onChange));
      }
    }
    return false;
  }
  function isActionable(el) {
    const tag = el.tagName;
    if (tag === 'BUTTON' || tag === 'SELECT' || tag === 'TEXTAREA') return true;
    if (tag === 'INPUT') return el.type !== 'hidden';
    if (tag === 'A' && el.hasAttribute('href')) return true;
    if (/(^|\s)(Dropdown|Dropdown-Disabled)(\s|$)/.test(cls(el))) return true;
    if (/(^|\s)GameLobbyDropdown(\s|$)/.test(cls(el)) && el.id) return true;
    const role = el.getAttribute('role');
    if (role && /^(button|link|checkbox|radio|tab|menuitem|option|slider|switch|combobox)$/.test(role)) return true;
    if (/(^|\s)Primary-Button(\s|$)/.test(cls(el))) return true;
    return handlers(el);
  }
  function scrollParent(el) {
    for (let e = el.parentElement; e && e !== document.body; e = e.parentElement) {
      const o = getComputedStyle(e).overflowY;
      if ((o === 'auto' || o === 'scroll') && e.scrollHeight > e.clientHeight) return e;
    }
    return null;
  }
  // The menus use CSS zoom (2 at 4K). In this Chromium (83) getBoundingClientRect inside a
  // zoomed element is in unzoomed units, so screen points are rect * zoom.
  function zoomOf(el) {
    let z = 1;
    for (let e = el; e && e !== document.documentElement; e = e.parentElement) {
      const v = parseFloat(getComputedStyle(e).zoom);
      if (v && v !== 1) z *= v;
    }
    return z;
  }
  function screenCenter(el) {
    const r = el.getBoundingClientRect(), z = zoomOf(el);
    return { x: (r.left + r.width / 2) * z, y: (r.top + r.height / 2) * z };
  }
  function isVisible(el) {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    for (let e = el; e && e !== document.body; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) < 0.05) return false;
    }
    const { x, y } = screenCenter(el);
    if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) {
      // Off screen: only counts inside a scrolling list that is itself on screen.
      const sp = scrollParent(el);
      return !!sp && el !== sp && isVisible(sp);
    }
    // Something else drawn on top (another screen opened over this one) hides it.
    const hit = document.elementFromPoint(x, y);
    if (!hit) return false;
    if (el.contains(hit) || hit.contains(el)) return true;
    // Its own tooltip may be showing on top of it.
    const tipBox = el.closest('[data-action="tooltip"]');
    return !!(tipBox && tipBox.contains(hit));
  }
  function isDisabled(el) {
    if (el.disabled) return true;
    if (el.getAttribute('aria-disabled') === 'true') return true;
    const c = cls(el) + ' ' + cls(el.parentElement) + ' ' + cls(el.parentElement && el.parentElement.parentElement);
    return /(^|\s)(isDisabled|disabled|Disabled|Dropdown-Disabled|locked|Locked)(\s|$)/.test(c);
  }
  function collect(root) {
    const found = [];
    for (const el of root.querySelectorAll('*')) {
      if (el.closest('.Tooltip')) continue;
      if (isActionable(el) && isVisible(el)) found.push(el);
    }
    // A dropdown's inner parts are not separate controls.
    const inDropdown = el => el.parentElement && el.parentElement.closest('.Dropdown,.Dropdown-Disabled,.GameLobbyDropdown[id]');
    const own = found.filter(el => !inDropdown(el));
    // Keep the innermost control: drop wrappers that contain another control.
    let items = own.filter(el => !own.some(o => o !== el && el.contains(o)));
    items = items.filter(el => label(el) || isFormField(el) || dropdownOf(el));
    findContexts(items);
    return items;
  }
  // Controls that share a label ("Play" on each campaign card) are told apart by the text of
  // their own card: the largest ancestor that holds no other control with the same label.
  // Rebuilt on every read: the game reuses the same elements from one screen to the next.
  let contexts = new WeakMap();
  function findContexts(items) {
    contexts = new WeakMap();
    // Lobby: every control in a player row is named after that player; the slot itself gets
    // its team.
    for (const el of items) {
      const row = el.closest('.GameLobby-PlayerRow,.Player-Row');
      if (!row) continue;
      const team = el.closest('.TeamContainer');
      const teamName = team ? textOf(team.querySelector('.TeamContainer-Name')) : '';
      if (/PlayerMenu|EmptyRow-AddButton/.test(cls(el))) { if (teamName) contexts.set(el, teamName); continue; }
      const who = row.querySelector('.nameTag');
      if (who) contexts.set(el, clean(who.textContent));
    }
    const byLabel = new Map();
    for (const el of items) {
      if (contexts.has(el)) continue;
      const l = label(el).toLowerCase();
      if (!byLabel.has(l)) byLabel.set(l, []);
      byLabel.get(l).push(el);
    }
    for (const [l, group] of byLabel) {
      if (group.length < 2 || !l) continue;
      for (const el of group) {
        if (contexts.has(el)) continue;
        let card = null;
        for (let e = el.parentElement; e && e !== document.body; e = e.parentElement) {
          if (group.some(o => o !== el && e.contains(o))) break;
          card = e;
        }
        if (!card) continue;
        const own = textOf(el);
        const t = textOf(card, true).split(', ').filter(p => p !== own).join(', ');
        if (t && t.length <= 120) contexts.set(el, t);
      }
    }
  }
  function isFormField(el) { return /^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName); }

  // ---------- describing controls ----------
  function fromClass(el) {
    // Icon-only buttons: "System-Menu-Icon" -> "System Menu"; else a "...-Button" class name.
    const tokens = [el, ...el.querySelectorAll('*')].flatMap(e => cls(e).split(/\s+/));
    const pick = suffix => {
      for (const t of tokens) {
        const m = t.match(new RegExp('^(?:[A-Za-z]+-)*?([A-Z][a-z]+(?:-[A-Z][a-z]+)*)-' + suffix + '$'));
        if (!m) continue;
        const words = m[1].split('-').filter(w => !/^(Primary|Button|Frame|Persistent|Back|Small|Large|Alternate|Escape|Campaigns?|Missions?)$/.test(w));
        if (words.length) return words.join(' ');
      }
      return '';
    };
    return pick('Icon') || pick('Button');
  }
  // The caption of a control that has none of its own: the nearest text before it, e.g. the
  // "Options-Label" of an options row.
  // Name in a control's own class or id: "CampaignMissions-Difficulty-Dropdown" -> "Difficulty",
  // id "campaignGraphics" -> "Graphics".
  function nameFromClassOrId(el) {
    for (const t of cls(el).split(/\s+/)) {
      const lobby = t.match(/^GameLobby-Player-?([A-Z][a-z]+)$/);   // Team, Color, Race, Handicap
      if (lobby) return lobby[1];
    }
    for (const t of cls(el).split(/\s+/)) {
      const m = t.match(/-([A-Z][a-z]+)-(Dropdown|Slider|Checkbox|Input|Field)$/);
      if (m) return m[1];
    }
    const id = el.id || '';
    if (id && !/^PREF_/.test(id)) {
      const words = id.replace(/([a-z])([A-Z])/g, '$1 $2').split(/[\s_-]+/);
      if (words.length > 1) words.shift();           // "campaign Graphics" -> "Graphics"
      return words.join(' ');
    }
    return '';
  }
  function captionOf(el) {
    // The last caption ("Options-Label", "...-HeaderText") before the control, a few levels up.
    for (let e = el.parentElement, depth = 0; e && e !== document.body && depth < 6; e = e.parentElement, depth++) {
      const labs = [...e.querySelectorAll('.Options-Label,[class$="-HeaderText"],[class*="-HeaderText "]')]
        .filter(l => !l.closest('.Tooltip') && (l.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING));
      if (labs.length) return textOf(labs[labs.length - 1]);
    }
    if (el.placeholder) return el.placeholder;
    const own = nameFromClassOrId(el);
    if (own) return own;
    for (let e = el, depth = 0; e && e !== document.body && depth < 5; e = e.parentElement, depth++) {
      for (let s = e.previousElementSibling; s; s = s.previousElementSibling) {
        if (s.closest('.Tooltip')) continue;
        const lab = s.matches('.Options-Label') ? s : s.querySelector('.Options-Label,[class*="Label"]:not(.Tooltip-Item-Label):not(.Options-Slider-Label)');
        const t = textOf(lab || s);
        if (t && t.length < 60 && !collectFast(s)) return t;
        if (t) break;
      }
    }
    return '';
  }
  function collectFast(el) { return [...el.querySelectorAll('*')].some(e => isActionable(e)) || isActionable(el); }
  function label(el) {
    let t = el.getAttribute('aria-label') || '';
    const dd = dropdownOf(el);
    if (!t && (dd || isFormField(el))) {
      const id = el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
      t = (id && textOf(id)) || captionOf(el) || el.placeholder || el.title || '';
    }
    if (!t) {
      // Map and folder rows: just the name (the player count is read as the value).
      // Lobby player slots: the name tag (the slot's pop-up menu is drawn inside it).
      const name = el.querySelector('[class$="MapItem-Label"],.nameTag');
      if (name) t = clean(name.textContent);
    }
    if (!t && !isFormField(el) && !dd) t = textOf(el, true);
    if (!t) t = el.title || (el.querySelector('img[alt]') || {}).alt || '';
    if (!t) t = fromClass(el);
    return clean(t);
  }
  function helpText(el) {
    // Tooltip of the control or of its caption.
    const near = el.closest('[data-action="tooltip"]');
    let tip = near && near.querySelector('.Tooltip');
    if (!tip) {
      for (let e = el, depth = 0; e && !tip && depth < 5; e = e.parentElement, depth++) {
        for (let s = e.previousElementSibling; s && !tip; s = s.previousElementSibling) tip = s.querySelector('.Tooltip');
      }
    }
    if (!tip) return '';
    const parts = [...tip.querySelectorAll('.Tooltip-Item')];
    if (!parts.length) return clean(tip.textContent);
    return parts.map(i => clean(i.textContent).replace(/[.!?]$/, '')).filter(Boolean).join('. ');
  }
  function sliderText(el) {
    const v = parseFloat(el.value), min = parseFloat(el.min) || 0;
    for (let e = el.parentElement, depth = 0; e && depth < 4; e = e.parentElement, depth++) {
      const val = e.querySelector('[class*="SliderHolder-Value"]');
      if (val && clean(val.textContent)) return clean(val.textContent);
      const ticks = e.querySelectorAll('[class$="Slider-Label"]');
      if (ticks.length && ticks.length === Math.round(parseFloat(el.max) - min) + 1) {
        const t = clean(ticks[Math.round(v - min)].textContent);
        return /^[A-Z ]+$/.test(t) ? t.charAt(0) + t.slice(1).toLowerCase() : t;   // "FAST" -> "Fast"
      }
    }
    return String(el.value);
  }
  // Every kind of dropdown, as { options(), selection(), select(i), close() }:
  //  - "Dropdown" (options, campaign): Preact component with menuItemClick / closeMenu; its
  //    list is not drawn for script clicks, so it is driven through the component.
  //  - "GameLobbyDropdown" (lobby team, color, race, handicap): options are in the page;
  //    the component's onOptionClick(i) picks one and tells the game.
  function dropdownOf(el) {
    if (!el) return null;
    const c = cls(el);
    if (/(^|\s)(Dropdown|Dropdown-Disabled)(\s|$)/.test(c)) {
      let comp = el._component;
      while (comp && typeof comp.menuItemClick !== 'function') comp = comp._component;
      if (!comp) return null;
      return {
        options: () => dropdownOptions(comp),
        selection: () => comp.state.selection,
        select: i => { if (i !== comp.state.selection) comp.menuItemClick(i); if (!comp.state.closed) comp.closeMenu(); },
        close: () => { if (!comp.state.closed) comp.closeMenu(); },
      };
    }
    if (/(^|\s)GameLobbyDropdown(\s|$)/.test(c) && el.id) {
      let comp = el._component;
      while (comp && typeof comp.onOptionClick !== 'function') comp = comp._component;
      if (!comp) return null;
      const opts = () => [...el.querySelectorAll('.GameLobbyDropdown-Options > *')];
      const isTeam = /Player-Team/.test(c);
      return {
        options: () => opts().map(o => { const t = optionText(o); return isTeam && /^\d/.test(t) ? 'Team ' + t : t; }),
        selection: () => comp.state.selection,
        select: i => { if (i !== comp.state.selection) comp.onOptionClick(i); else if (comp.state.isOpen) comp.setState({ isOpen: false }); },
        close: () => { if (comp.state.isOpen) comp.setState({ isOpen: false }); },
      };
    }
    return null;
  }
  // WC3 player colors, by the RGB the lobby draws them with.
  const COLORS = [['Red', 255, 3, 3], ['Blue', 0, 66, 255], ['Teal', 28, 230, 185], ['Purple', 84, 0, 129],
    ['Yellow', 255, 252, 1], ['Orange', 254, 138, 14], ['Green', 32, 192, 0], ['Pink', 229, 91, 176],
    ['Gray', 149, 150, 151], ['Light Blue', 126, 191, 241], ['Dark Green', 16, 98, 70], ['Brown', 78, 42, 4],
    ['Maroon', 155, 0, 0], ['Navy', 0, 0, 195], ['Turquoise', 0, 234, 255], ['Violet', 190, 0, 254],
    ['Wheat', 235, 205, 135], ['Peach', 248, 164, 139], ['Mint', 191, 255, 128], ['Lavender', 220, 185, 235],
    ['Coal', 40, 40, 40], ['Snow', 235, 240, 255], ['Emerald', 0, 120, 30], ['Peanut', 164, 111, 51]];
  function colorName(el) {
    const m = (el.style.backgroundColor || getComputedStyle(el).backgroundColor).match(/(\d+),\s*(\d+),\s*(\d+)/);
    if (!m) return '';
    let best = '', bestD = 1e9;
    for (const [n, r, g, b] of COLORS) {
      const d = (r - m[1]) ** 2 + (g - m[2]) ** 2 + (b - m[3]) ** 2;
      if (d < bestD) { bestD = d; best = n; }
    }
    return best;
  }
  function optionText(o) {
    // Options are hidden until the list opens, so textContent (not the visible text) is used.
    let t = clean(o.textContent);
    const sw = o.querySelector('[class*="ColorDropdownItem"]');
    if (!t && sw) t = colorName(sw);
    if (/(^|\s)invalid(\s|$)/.test(cls(o))) t += ', taken';
    return t;
  }
  function vtext(v) {
    if (v == null) return '';
    if (typeof v === 'string' || typeof v === 'number') return String(v);
    if (Array.isArray(v)) return v.map(vtext).join('');
    return vtext(v.children);
  }
  function dropdownOptions(dd) { return (dd.props.children || []).map(c => clean(vtext(c))); }
  function role(el) {
    const c = cls(el);
    if (dropdownOf(el) || /(^|\s)Dropdown(-Disabled)?(\s|$)/.test(c)) return 'dropdown';
    if (el.tagName === 'INPUT') {
      const type = (el.type || 'text').toLowerCase();
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio button';
      if (type === 'range') return 'slider';
      if (type === 'password') return 'password edit';
      return 'edit';
    }
    if (el.tagName === 'SELECT') return 'dropdown';
    if (el.tagName === 'TEXTAREA') return 'edit';
    if (/Checkbox/.test(c) || el.closest('.Checkbox')) return 'checkbox';
    if (/FolderItem/.test(c)) return 'folder';
    if (/GameLobby-PlayerMenu-Interactable|GameLobby-EmptyRow-AddButton/.test(c)) return 'player slot';
    if (/(^|\s)CreateGameMenu-MapItem(\s|$)/.test(c)) return 'map';
    if (/MenuItem|(^|\s)Tab|Tab-Button/.test(c) || el.getAttribute('role') === 'tab') return 'tab';
    return 'button';
  }
  function value(el, r) {
    if (r === 'slider') return sliderText(el);
    if (r === 'dropdown') {
      const dd = dropdownOf(el);
      if (dd) { const o = dd.options(); return o[dd.selection()] || textOf(el); }
      if (el.tagName === 'SELECT') return (el.options[el.selectedIndex] || {}).text || '';
      return textOf(el);
    }
    if (r === 'checkbox') {
      const box = el.closest('.Checkbox') || el;
      if (el.tagName === 'INPUT') return el.checked ? 'checked' : 'not checked';
      return box.querySelector('[class*="Checkbox-Button-Checked"],[class*="Checked"]:not([class*="Unchecked"])') ? 'checked' : 'not checked';
    }
    if (r === 'tab') return /Selected|Active/.test(cls(el)) ? 'selected' : '';
    if (r === 'map') {
      const n = el.querySelector('[class*="MaxPlayerSize"]');
      const players = n ? clean(n.textContent) + ' players' : '';
      return [players, /Selected/.test(cls(el)) ? 'selected' : ''].filter(Boolean).join(', ');
    }
    if (r === 'password edit') return el.value.length ? el.value.length + ' characters' : 'blank';
    if (r === 'edit') return el.value || 'blank';
    return '';
  }
  function describe(el, withPosition) {
    const r = role(el);
    const parts = [contexts.get(el), label(el), r === 'button' ? 'button' : r, value(el, r)];
    if (isDisabled(el)) {
      parts.push('unavailable');
      // Say why when the game gives a short reason ("Requires purchase of ...").
      const why = helpText(el);
      if (why && why.length < 120 && /requires|unlock|complete|purchase|not available|must/i.test(why)) parts.push(why.replace(/[.!]$/, ''));
    }
    let t = parts.filter(Boolean).join(', ');
    if (withPosition && A.items.length > 1) t += ', ' + (A.items.indexOf(el) + 1) + ' of ' + A.items.length;
    return t;
  }

  // ---------- screens ----------
  function modalRoot() {
    // A pop-up in #portal is modal. Some screens put the persistent Back / System Menu buttons
    // there too; those alone are not a dialog.
    const portal = document.getElementById('portal');
    if (portal && portal.children.length && collect(portal).some(el => !el.closest('.PersistentBackButton'))) return portal;
    return document.body;
  }
  function screenName(root) {
    if (root.id === 'portal') return 'Dialog. ' + textOf(root).slice(0, 400);
    const parts = [];
    const tab = A.items.find(el => role(el) === 'tab' && value(el, 'tab') === 'selected');
    if (document.querySelector('.Options') && isVisible(document.querySelector('.Options-MenuItem'))) parts.push('Options');
    if (tab) parts.push(label(tab) + ' tab');
    if (!parts.length) {
      for (const el of root.querySelectorAll('[class*="Title"],[class*="Header"],h1,h2,h3')) {
        if (el.closest('.Tooltip') || !isVisible(el) || collectFast(el)) continue;
        // A header repeated on every card of a list is not the screen's title.
        const c = cls(el).split(/\s+/)[0];
        if (c && document.getElementsByClassName(c).length > 1) continue;
        const t = textOf(el);
        if (t && t.length < 80) { parts.push(t); break; }
      }
    }
    if (!parts.length && onMainMenu()) parts.push('Main menu');
    // A screen with no title of its own is named after the button that opened it.
    if (!parts.length && A.opened && Date.now() - A.opened.at < 6000) parts.push(A.opened.name);
    return parts.join(', ');
  }
  function refresh(announce) {
    if (A.list) return;  // a dropdown list is open
    const root = modalRoot();
    const items = collect(root);
    const key = (root.id || 'body') + '|' + items.map(label).join('|');
    if (key === A.screenKey) return;
    const oldCur = A.items[A.index];
    A.items = items; A.screenKey = key;
    // New screen: most of its controls were not on the last screen announced. Comparing with
    // the announced screen (not the last refresh) skips the half-drawn states of a fade.
    const labels = items.map(label);
    const same = labels.filter(l => A.announced && A.announced.labels.has(l)).length;
    const newScreen = items.length > 0 && (!A.announced || root !== A.announced.root || same < labels.length / 2);
    A.root = root;
    if (!newScreen) {
      const keep = oldCur ? items.indexOf(oldCur) : -1;
      A.index = keep >= 0 ? keep : Math.min(Math.max(A.index, 0), items.length - 1);
      return;
    }
    A.index = 0;
    // Announce once the new screen has stopped changing (it fades in over several frames).
    if (!announce) { A.announced = { root, labels: new Set(labels) }; return; }
    clearTimeout(A.settle);
    const started = A.settleStart || (A.settleStart = Date.now());
    A.settle = setTimeout(function check() {
      const root2 = modalRoot(), items2 = collect(root2);
      const key2 = (root2.id || 'body') + '|' + items2.map(label).join('|');
      if (key2 !== A.screenKey && Date.now() - started < 2500) {
        A.items = items2; A.root = root2; A.screenKey = key2; A.index = 0;
        A.settle = setTimeout(check, 400);
        return;
      }
      A.settleStart = 0;
      // Stay on the control that changed the screen if it is still there (a tab).
      const kept = oldCur && oldCur.isConnected && role(oldCur) === 'tab' ? items2.indexOf(oldCur) : -1;
      A.items = items2; A.root = root2; A.screenKey = key2; A.index = Math.max(0, kept);
      A.announced = { root: root2, labels: new Set(items2.map(label)) };
      const name = screenName(root2);
      A.opened = null;
      let t = name ? name + '. ' : '';
      if (items2.length) t += describe(items2[A.index], true);
      speak(t, true);
    }, 400);
  }

  // ---------- acting ----------
  function moveTo(i) {
    if (!A.items.length) { speak('Nothing to select', true); return; }
    A.index = (i + A.items.length) % A.items.length;
    const el = A.items[A.index];
    if (el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
    hover(el);
    speak(describe(el, true), true);
  }
  function center(el) { const c = screenCenter(el); return { clientX: c.x, clientY: c.y }; }
  function hover(el) {
    const c = center(el);
    for (const type of ['mouseover', 'mouseenter', 'mousemove']) {
      el.dispatchEvent(new MouseEvent(type, Object.assign({ bubbles: type !== 'mouseenter', view: window }, c)));
    }
  }
  function click(el) {
    const target = el.closest('.Checkbox') ? (el.closest('.Checkbox').querySelector('.Checkbox-Container') || el) : el;
    const o = Object.assign({ bubbles: true, cancelable: true, view: window, button: 0 }, center(target));
    hover(target);
    target.dispatchEvent(new MouseEvent('mousedown', o));
    target.dispatchEvent(new MouseEvent('mouseup', o));
    target.dispatchEvent(new MouseEvent('click', o));
  }
  function activate(el) {
    if (!el) return;
    if (isDisabled(el)) { speak(label(el) + ', unavailable', true); return; }
    const r = role(el);
    if (r === 'edit' || r === 'password edit') {
      el.focus();
      speak('editing ' + describe(el, false) + '. Press Tab or Down to leave.', true);
      return;
    }
    if (r === 'slider') { speak(describe(el, false) + '. Use left and right to change.', true); return; }
    const dd = dropdownOf(el);
    if (dd) { openDropdownList(el, dd); return; }
    const key = A.screenKey;
    if (r === 'player slot') {
      click(el);
      setTimeout(() => {
        const popup = document.querySelector('.PopupMenu');
        if (!popup || !openPopupList(el, popup)) speak(label(el) + ', no choices', true);
      }, 300);
      return;
    }
    // Every way into a game passes Single Player or Multiplayer on the main menu.
    if (/^single player$/i.test(label(el))) window.__wc3aOffline = true;
    if (/^multiplayer$/i.test(label(el))) window.__wc3aOffline = false;
    if (r === 'button' && !/^(back|cancel|close|exit|ok)$/i.test(label(el))) A.opened = { name: label(el), at: Date.now() };
    else A.opened = null;
    click(el);
    if (r === 'map') {
      // Picking a map: say its details (players, size, description).
      setTimeout(() => speak(label(el) + ' selected. ' + mapDetails(), true), 400);
    } else if (r === 'checkbox' || r === 'tab') {
      // Re-read the control to give its new state.
      setTimeout(() => { if (el.isConnected && isVisible(el)) speak(describe(el, false), true); }, 250);
    } else {
      setTimeout(() => { if (A.screenKey === key && el.isConnected && isVisible(el)) speak(label(el) + ' pressed', true); }, 600);
    }
  }
  function setSlider(el, v) {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(el, v);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }
  function adjust(el, dir) {
    if (!el) return;
    if (isDisabled(el)) { speak(label(el) + ', unavailable', true); return; }
    const r = role(el);
    if (r === 'slider') {
      const min = parseFloat(el.min) || 0, max = parseFloat(el.max) || 100, step = parseFloat(el.step) || 1;
      // Big ranges (FPS 10 to 300) move in bigger steps.
      const n = (max - min) / step > 40 ? Math.round((max - min) / step / 20) * step : step;
      setSlider(el, Math.min(max, Math.max(min, parseFloat(el.value) + dir * n)));
      setTimeout(() => speak(sliderText(el), true), 120);
    } else if (r === 'dropdown') {
      const dd = dropdownOf(el);
      if (!dd) return;
      const opts = dd.options();
      const next = Math.min(opts.length - 1, Math.max(0, dd.selection() + dir));
      dd.select(next);
      // Re-read what the game kept (it can refuse, e.g. a color that is taken).
      setTimeout(() => speak(dd.options()[dd.selection()] + ', ' + (dd.selection() + 1) + ' of ' + opts.length, true), 150);
    } else if (el.tagName === 'SELECT') {
      el.selectedIndex = Math.min(el.options.length - 1, Math.max(0, el.selectedIndex + dir));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      speak(el.options[el.selectedIndex].text, true);
    } else if (r === 'checkbox') {
      activate(el);
    } else if (r === 'tab') {
      // Left / Right walk the tabs.
      const tabs = A.items.filter(i => role(i) === 'tab');
      const at = tabs.indexOf(el);
      const t = tabs[at + dir];
      if (t) { A.index = A.items.indexOf(t); activate(t); }
    }
  }
  // A list (dropdown options or a pop-up menu): Up / Down through it, Enter picks, Escape
  // cancels. L = { name, opts, at, pick(i), cancel(), after(i) }.
  function openList(L) {
    A.list = L;
    speak(L.name + ' list, ' + L.opts[L.at] + ', ' + (L.at + 1) + ' of ' + L.opts.length, true);
  }
  function openDropdownList(el, dd) {
    openList({
      name: label(el), opts: dd.options(), at: Math.max(0, dd.selection()),
      pick: i => dd.select(i), cancel: () => dd.close(),
      after: () => { const o = dd.options(); return o[dd.selection()] + ' selected'; },
    });
  }
  // A pop-up menu the game opened (the player slot menu): its items are clicked.
  function openPopupList(el, popup) {
    const items = [...popup.querySelectorAll('.PopupMenu-Item')].filter(i => clean(i.textContent));
    if (!items.length) return false;
    const opts = items.map(i => clean(i.textContent));
    openList({
      name: label(el), opts, at: Math.max(0, opts.indexOf(label(el))),
      pick: i => click(items[i]),
      cancel: () => { if (popup.isConnected) click(el); },
      after: i => opts[i] + ' selected',
    });
    return true;
  }
  function listKey(k) {
    const L = A.list;
    if (k === 'ArrowDown' || k === 'ArrowRight' || k === 'Tab') L.at = Math.min(L.opts.length - 1, L.at + 1);
    else if (k === 'ArrowUp' || k === 'ArrowLeft') L.at = Math.max(0, L.at - 1);
    else if (k === 'Home') L.at = 0;
    else if (k === 'End') L.at = L.opts.length - 1;
    else if (k === 'Enter' || k === ' ') {
      A.list = null;
      const at = L.at;
      L.pick(at);
      setTimeout(() => speak(L.after(at), true), 150);
      return;
    } else if (k === 'Escape') {
      A.list = null;
      L.cancel();
      speak('closed', true);
      return;
    } else return;
    speak(L.opts[L.at] + ', ' + (L.at + 1) + ' of ' + L.opts.length, true);
  }
  // The selected map's details panel: author, suggested players, size, description.
  function mapDetails() {
    const d = document.querySelector('.ImgDetails-GameDetailsFrame');
    if (!d || !isVisible(d.querySelector('.ImgDetails-MapName') || d)) return '';
    const parts = [];
    const author = d.querySelector('.ImgDetails-MapAuthor');
    if (author) parts.push(textOf(author));
    const opts = d.querySelector('.ImgDetails-Options');
    if (opts) parts.push(textOf(opts, true));
    return parts.filter(Boolean).join('. ');
  }

  // Every piece of text that is drawn on top (not covered by another screen), in page order.
  function readScreen() {
    const out = [];
    for (const el of modalRoot().querySelectorAll('*')) {
      if (el.closest('.Tooltip') || /^(SCRIPT|STYLE|VIDEO)$/.test(el.tagName)) continue;
      let own = '';
      for (const n of el.childNodes) if (n.nodeType === 3) own += n.nodeValue;
      own = clean(own);
      if (!own || !isVisible(el)) continue;
      if (out.length && /^(SPAN|B|I|EM|STRONG)$/.test(el.tagName) && el.previousElementSibling) out[out.length - 1] += own;
      else out.push(own);
    }
    speak(out.join(', ') || 'No text', true);
  }

  // ---------- keys ----------
  let escArmed = 0;
  function onKey(e) {
    const k = e.key;
    if (A.list) { listKey(k); e.preventDefault(); e.stopImmediatePropagation(); return; }
    const ae = document.activeElement;
    let handled = true;
    if (isTyping()) {
      if (k === 'Tab' || k === 'ArrowDown' || k === 'ArrowUp') { ae.blur(); moveTo(A.index + ((k === 'ArrowUp' || e.shiftKey) ? -1 : 1)); }
      else handled = false;
    } else if (k === 'ArrowDown' || (k === 'Tab' && !e.shiftKey)) moveTo(A.index + 1);
    else if (k === 'ArrowUp' || (k === 'Tab' && e.shiftKey)) moveTo(A.index - 1);
    else if (k === 'Home') moveTo(0);
    else if (k === 'End') moveTo(A.items.length - 1);
    else if (k === 'Enter' || k === ' ') activate(A.items[A.index]);
    else if (k === 'ArrowLeft') adjust(A.items[A.index], -1);
    else if (k === 'ArrowRight') adjust(A.items[A.index], 1);
    else if (k === 'F1') {
      const el = A.items[A.index];
      const help = el && (role(el) === 'map' ? mapDetails() : helpText(el));
      speak(help || 'No help for this item', true);
    }
    else if (k === 'F2') readScreen();
    else if (k === 'F3') speak(A.items[A.index] ? describe(A.items[A.index], true) : A.lastSpoken, true);
    else if (k === 'Escape' && onMainMenu()) {
      if (Date.now() - escArmed > 2000) { escArmed = Date.now(); speak('Press Escape again to exit the game', true); }
      else handled = false;
    } else handled = false;
    if (handled) { e.preventDefault(); e.stopImmediatePropagation(); }
  }
  // Swallow the keyup / keypress of keys we handled so the page does not see half a press.
  // (The game sends key events with an empty .code, so they are told apart by keyCode.)
  const swallowed = new Set();
  on(window, 'keydown', e => {
    onKey(e);
    if (e.defaultPrevented) swallowed.add(e.keyCode); else swallowed.delete(e.keyCode);
    setTimeout(sendState, 0);
  }, true);
  ['keyup', 'keypress'].forEach(t => on(window, t, e => {
    if (swallowed.has(e.keyCode)) { e.preventDefault(); e.stopImmediatePropagation(); if (t === 'keyup') swallowed.delete(e.keyCode); }
  }, true));
  on(document, 'focusin', () => setTimeout(sendState, 0), true);
  on(document, 'focusout', () => setTimeout(sendState, 0), true);
  on(document, 'visibilitychange', sendState);

  // Keys caught by the DLL's keyboard hook arrive here (the game does not pass arrows to the page).
  A.key = (key, shift) => {
    const ev = { key, shiftKey: !!shift, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopImmediatePropagation() {} };
    onKey(ev);
    setTimeout(sendState, 0);
  };

  // Echo typing in edit fields (passwords are never read out).
  on(document, 'input', e => {
    const el = e.target;
    if (el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') return;
    if (e.inputType === 'insertText' && e.data) speak(el.type === 'password' ? 'star' : e.data, true);
    else if (/^delete/.test(e.inputType || '')) speak(el.type === 'password' ? 'deleted' : 'deleted, ' + (el.value || 'blank'), true);
  }, true);

  // ---------- watching for screen changes ----------
  // Re-read at most every 300 ms while the page keeps changing, and 300 ms after it settles.
  let timer = 0, lastRun = 0;
  function run() { timer = 0; lastRun = Date.now(); flushPending(); refresh(true); watchToasts(); sendState(); }
  const observer = new MutationObserver(() => {
    if (timer) return;
    timer = setTimeout(run, Math.max(50, 300 - (Date.now() - lastRun)));
  });
  observer.observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'style', 'disabled'] });
  // Screens fade in with CSS animations, which change no DOM: re-read when they end, and once a
  // second in case one is missed.
  const kick = () => { if (!timer) timer = setTimeout(run, 50); };
  on(document, 'animationend', kick, true);
  on(document, 'transitionend', kick, true);
  const poll = setInterval(kick, 1000);
  cleanup.push(() => { observer.disconnect(); clearTimeout(timer); clearInterval(poll); });

  const seenToasts = new WeakSet();
  function watchToasts() {
    const tf = document.querySelector('.ToastFrame');
    if (!tf) return;
    for (const t of tf.children) {
      if (seenToasts.has(t)) continue;
      seenToasts.add(t);
      if (isVisible(t)) speak(textOf(t), false);
    }
  }

  A.refresh = refresh; A.describe = describe; A.collect = collect; A.speak = speak; A.helpText = helpText; A.onMainMenu = onMainMenu;
  setTimeout(() => { refresh(true); sendState(); }, 500);
})();
