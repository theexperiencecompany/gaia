(() => {
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && el.checkVisibility({ checkVisibilityCSS: true });
  };
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim().slice(0, 60).toLowerCase();
  const kind = (el) => {
    if (el.tagName === "A") return "link";
    const isInput = /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable;
    return isInput ? "input" : "button";
  };
  const selector =
    'a[href], button, [role=button], input:not([type=hidden]), textarea, select, [contenteditable=""], [contenteditable=true]';
  const controls = [];
  let inView = 0;
  let hit = 0;
  let typeAt = null;
  for (const el of document.querySelectorAll(selector)) {
    if (!shown(el)) continue;
    const name = clean(el.getAttribute("aria-label") || el.innerText || el.placeholder || el.title || el.name);
    controls.push(`${kind(el)}:${name}`);
    const r = el.getBoundingClientRect();
    const x = r.left + r.width / 2;
    const y = r.top + r.height / 2;
    if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) continue;
    inView += 1;
    const top = document.elementFromPoint(x, y);
    const reached = !!top && (el === top || el.contains(top) || top.contains(el));
    if (reached) hit += 1;
    const typable = el.tagName === "TEXTAREA" || (el.tagName === "INPUT" && /^(text|search|email|)$/.test(el.type));
    if (!typeAt && reached && typable && !el.readOnly && !el.disabled) typeAt = { x, y };
  }
  return {
    title: document.title,
    text: document.body ? document.body.innerText : "",
    controls,
    inView,
    hit,
    typeAt,
  };
})()
