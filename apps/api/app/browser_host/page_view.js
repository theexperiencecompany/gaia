// What the live view must know of a page to answer the user by itself, read near the screen only.
// Runs in GAIA's isolated world: the page's own code can neither see nor change it.
(() => {
  if (globalThis.view || !document.body) return !!globalThis.view;

  const HOVER_LIMIT = 160;
  const HIT_LIMIT = 2000;
  const LINES_LIMIT = 40;
  const STUCK_LIMIT = 8;
  const FIELD_LIMIT = 40;
  const SCAN_INTERVAL_MS = 700;
  const UNTYPED = new Set([
    "hidden", "button", "submit", "reset", "image", "checkbox", "radio", "file", "range",
    "color", "date", "time", "month", "week", "datetime-local",
  ]);

  // data-gaia-view on the document: "ahead" while screens the user has not reached are pictured,
  // "hover" while every link is pictured as pointed at.
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(`
    html[data-gaia-view=ahead] [data-gaia-fixed],
    html[data-gaia-view=ahead] [data-gaia-fixed] * { visibility: hidden !important }
    html[data-gaia-view=ahead] [data-gaia-sticky] { position: static !important }
    html[data-gaia-view=hover] *, html[data-gaia-view=hover] *::before,
    html[data-gaia-view=hover] *::after { transition: none !important }
    html[data-gaia-view] { scroll-behavior: auto !important }`);

  const root = document.documentElement;
  let changed = true;
  let scannedAt = Number.NEGATIVE_INFINITY;
  let stuck = [];
  new MutationObserver((records) => {
    if (records.some((r) => !r.attributeName?.startsWith("data-gaia"))) changed = true;
  }).observe(root, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ["class", "style", "open", "hidden"],
  });

  // Every element once, and only after the page changed. All read first, then marked: a mark between
  // two reads makes Chrome lay the page out again for each.
  const scan = () => {
    if (!changed || performance.now() - scannedAt < SCAN_INTERVAL_MS) return;
    changed = false;
    scannedAt = performance.now();
    const fixed = new Set();
    const sticky = new Set();
    for (const e of document.body.querySelectorAll("*")) {
      const { position } = getComputedStyle(e);
      if (position === "fixed") fixed.add(e);
      else if (position === "sticky") sticky.add(e);
    }
    for (const [name, marked] of [["data-gaia-fixed", fixed], ["data-gaia-sticky", sticky]]) {
      for (const e of document.querySelectorAll(`[${name}]`)) if (!marked.has(e)) e.removeAttribute(name);
      for (const e of marked) if (!e.hasAttribute(name)) e.setAttribute(name, "");
    }
    stuck = [...fixed, ...sticky];
  };

  const onScreen = (r) => {
    const x = Math.max(0, r.left);
    const y = Math.max(0, r.top);
    return [
      Math.floor(x), Math.floor(y),
      Math.ceil(Math.min(innerWidth, r.right) - x), Math.ceil(Math.min(innerHeight, r.bottom) - y),
    ];
  };
  const offScreen = (r) =>
    r.width < 4 || r.height < 4 ||
    r.bottom <= 0 || r.top >= innerHeight || r.right <= 0 || r.left >= innerWidth;
  const moved = (r, dx, dy) => new DOMRect(r.x + dx, r.y + dy, r.width, r.height);

  // Links and buttons whose look under the mouse was asked for, and how often: a page still loading
  // its styles shows none the first time.
  const asked = new WeakMap();
  const settled = new WeakSet();
  let pointable = [];
  const dueForHover = (e) => {
    if (settled.has(e)) return false;
    const times = asked.get(e) ?? 0;
    if (times >= 2) return false;
    asked.set(e, times + 1);
    settled.add(e);
    return true;
  };

  const stuckBoxes = () => {
    const boxes = [];
    for (const e of stuck) {
      if (!e.isConnected) continue;
      const s = getComputedStyle(e);
      const r = e.getBoundingClientRect();
      if (s.visibility === "hidden" || s.display === "none" || Number(s.opacity) === 0) continue;
      if (r.width < 8 || r.height < 8 || offScreen(r)) continue;
      const top = Number.parseFloat(s.top);
      const held = e.hasAttribute("data-gaia-fixed")
        ? !e.parentElement?.closest("[data-gaia-fixed]")
        : scrollY >= 2 && Math.abs(r.top - top) <= 1;
      if (held) boxes.push(onScreen(r));
    }
    return boxes.slice(0, STUCK_LIMIT);
  };

  // A plain colour behind the field, for the viewer to type on; none when it is a picture or see-through.
  const paper = (e) => {
    for (let at = e; at; at = at.parentElement) {
      const s = getComputedStyle(at);
      if (s.backgroundImage !== "none") return "";
      const alpha = s.backgroundColor.match(/[\d.]+/g)?.[3];
      if (alpha === undefined || Number(alpha) === 1) return s.backgroundColor;
      if (Number(alpha) > 0) return "";
    }
    return "rgb(255, 255, 255)";
  };

  const ids = new WeakMap();
  const byId = new Map();
  const idOf = (e) => {
    if (!ids.has(e)) {
      const id = byId.size + 1;
      ids.set(e, id);
      byId.set(id, new WeakRef(e));
    }
    return ids.get(e);
  };

  const fieldOf = (e, s, box, fixed) => ({
    id: idOf(e),
    x: box.x, y: box.y + (fixed ? 0 : scrollY), width: box.width, height: box.height,
    stuck: fixed,
    focused: e.getRootNode().activeElement === e,
    kind: e.tagName === "INPUT" ? "line" : e.tagName === "TEXTAREA" ? "lines" : "rich",
    type: e.tagName === "INPUT" ? e.type : "text",
    inputmode: e.inputMode || "",
    autocomplete: e.getAttribute("autocomplete") || "",
    // A password only ever travels from the user to the page.
    value: e.tagName === "INPUT" && e.type === "password" ? null : (e.value ?? null),
    font: `${s.fontStyle} ${s.fontWeight} ${s.fontSize} / ${s.lineHeight} ${s.fontFamily}`,
    color: s.color,
    paper: paper(e),
    spacing: s.letterSpacing,
    align: s.textAlign,
    padding: `${s.paddingTop} ${s.paddingRight} ${s.paddingBottom} ${s.paddingLeft}`,
    borders: [s.borderTopWidth, s.borderRightWidth, s.borderBottomWidth, s.borderLeftWidth].map(Number.parseFloat),
    radius: s.borderRadius,
  });

  const look = () => {
    if (!document.adoptedStyleSheets.includes(sheet)) {
      document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
    }
    scan();
    const hits = [];
    const scrollers = [];
    const fields = [];
    const hover = [];
    pointable = [];

    // dx and dy carry a frame's own coordinates to the page's.
    const visit = (e, around, inFixed, dx, dy) => {
      const s = e.ownerDocument.defaultView.getComputedStyle(e);
      if (s.display === "none") return;
      const fixed = inFixed || (s.position === "fixed" && !dx && !dy);
      const own = e.getBoundingClientRect();
      const r = moved(own, dx, dy);
      const far = r.bottom < -innerHeight || r.top > innerHeight * 2;
      if (far && !fixed && r.height > 0 && e !== document.body && s.display !== "contents") return;

      const { cursor } = s;
      if (s.visibility !== "hidden" && s.display !== "contents") {
        const reaches = (q) => {
          const x = q.left + q.width / 2;
          const y = q.top + q.height / 2;
          if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) return true;
          const top = e.getRootNode().elementFromPoint(x - dx, y - dy);
          return !!top && (e.contains(top) || top.contains(e));
        };
        const link = cursor === "pointer" && !!e.closest("a[href]");
        const hit = (box, shape) => {
          const q = moved(box, dx, dy);
          if (q.width < 2 || q.height < 2 || hits.length >= HIT_LIMIT || !reaches(q)) return false;
          hits.push([
            Math.round(q.left), Math.round(q.top + (fixed ? 0 : scrollY)),
            Math.round(q.width), Math.round(q.height),
            shape, fixed, link && shape === "pointer",
          ]);
          return true;
        };
        if (cursor === "auto" && s.userSelect !== "none") {
          for (const words of e.childNodes) {
            if (words.nodeType !== Node.TEXT_NODE || !words.data.trim()) continue;
            const range = e.ownerDocument.createRange();
            range.selectNodeContents(words);
            for (const line of [...range.getClientRects()].slice(0, LINES_LIMIT)) hit(line, "text");
          }
        } else if (cursor !== around || (cursor === "pointer" && e.tagName === "A")) {
          const boxes = s.display === "inline" ? [...e.getClientRects()].slice(0, 4) : [own];
          const shape = cursor.split(",").pop().trim();
          const seen = boxes.map((box) => hit(box, shape === "auto" ? "default" : shape)).includes(true);
          const small = r.width < innerWidth * 0.7 && r.height < innerHeight * 0.5;
          if (seen && cursor === "pointer" && small && !offScreen(r) && pointable.length < HOVER_LIMIT && dueForHover(e)) {
            // Line by line: the box around a link that wraps holds its neighbours too.
            for (const box of boxes) {
              const line = moved(box, dx, dy);
              if (!offScreen(line)) hover.push([...onScreen(line), fixed, pointable.length]);
            }
            pointable.push(e);
          }
        }
        const typed =
          (e.tagName === "INPUT" && !UNTYPED.has(e.type)) || e.tagName === "TEXTAREA" ||
          (e.isContentEditable && !e.parentElement?.isContentEditable);
        if (typed && !e.disabled && !e.readOnly && r.width > 8 && r.height > 8 && fields.length < FIELD_LIMIT) {
          const top = offScreen(r) ? e : e.getRootNode().elementFromPoint(own.x + own.width / 2, own.y + own.height / 2);
          // A label drawn over its own field is part of it; anything else covers it.
          const open = !top || e.contains(top) || top.contains(e) || [...(e.labels ?? [])].some((l) => l.contains(top));
          if (open) fields.push(fieldOf(e, s, r, fixed));
        }
        if (/auto|scroll/.test(s.overflowY) && e !== document.body && !typed && r.height > 60 && e.scrollHeight > e.clientHeight + 4 && !offScreen(r)) {
          scrollers.push(onScreen(r));
        }
      }
      if (e.tagName === "IFRAME" && e.contentDocument?.body) {
        visit(e.contentDocument.body, "auto", fixed, r.x + e.clientLeft, r.y + e.clientTop);
        return;
      }
      for (const child of (e.shadowRoot ?? e).children) visit(child, cursor, fixed, dx, dy);
      if (e.shadowRoot) for (const child of e.children) visit(child, cursor, fixed, dx, dy);
    };
    visit(document.body, "auto", false, 0, 0);
    return { stuck: stuckBoxes(), hits, scrollers, fields, hover };
  };

  // The page hears only the user's own scrolling: being moved ahead and back would have a header
  // that hides on the way down come out again.
  let heardAt = scrollY;
  const hear = (e) => {
    if (e.target !== document) return;
    if (root.dataset.gaiaView === "ahead" || scrollY === heardAt) e.stopImmediatePropagation();
    else if (e.type === "scrollend") heardAt = scrollY;
  };
  addEventListener("scroll", hear, true);
  addEventListener("scrollend", hear, true);

  // A picture under way when the page changed is of what it was: two frames on, none is.
  const drawn = () =>
    new Promise((done) => {
      const give = () => done({ y: scrollY, at: Date.now() / 1000, change: "look" });
      setTimeout(give, 100);
      requestAnimationFrame(() => requestAnimationFrame(give));
    });

  globalThis.view = {
    look,
    /** The elements the last look asked the hover looks of. */
    pointable: () => pointable.slice(),
    /** These changed nothing under the mouse, or were not pictured: they may be asked once more. */
    askAgain: (indexes) => {
      for (const i of indexes ?? pointable.keys()) {
        settled.delete(pointable[i]);
        if (!indexes) asked.set(pointable[i], (asked.get(pointable[i]) ?? 1) - 1);
      }
    },
    /** Where the page is, how tall it is, and whether it holds its own scrolling still. */
    place: () => {
      const locked = [root, document.body].some((e) => /hidden|clip/.test(getComputedStyle(e).overflowY));
      return { y: scrollY, height: locked && scrollY < 1 ? innerHeight : root.scrollHeight };
    },
    /** Go to y, pictured as mode says (null: as it really looks). */
    goTo: (y, mode) => {
      if (mode) root.dataset.gaiaView = mode;
      // Kept through the jump, so a page that animates its scrolling does not here.
      else root.dataset.gaiaView = "rest";
      const from = scrollY;
      scrollTo(0, y);
      if (!mode) delete root.dataset.gaiaView;
      // Elsewhere, a picture's own place says whether it is of the page before or after.
      if (scrollY !== from) return { y: scrollY, at: Date.now() / 1000, change: "place" };
      return stuck.length ? drawn() : { y: scrollY, at: Date.now() / 1000, change: "none" };
    },
    dress: (mode) => {
      // Read before it goes, so what it held back does not animate into place.
      void getComputedStyle(document.body).color;
      if (mode) root.dataset.gaiaView = mode;
      else delete root.dataset.gaiaView;
      return drawn();
    },
    /** Put the caret in a field the viewer is typing into, if it is not there. */
    focus: (id) => {
      const e = byId.get(id)?.deref();
      if (!e?.isConnected) return false;
      if (e.getRootNode().activeElement !== e) e.focus({ preventScroll: true });
      return true;
    },
  };
  return true;
})();
