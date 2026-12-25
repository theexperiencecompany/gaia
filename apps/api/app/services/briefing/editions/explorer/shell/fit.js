/* Sets an over-long headline smaller until it fits the family's line budget (ours, not vendored).
   Every family prints ed.deck in its own element and size; this finds each element printing it and
   steps its size down, never below EXPLORER.deck.minScale of the family's own, so a long headline
   costs a smaller setting, never the brief. Run once on render and again when the faces load. */
EXPLORER.fitDeck = (() => {
  const STEP = 0.94;
  const plain = (text) => text.replace(/\s+/g, " ").trim();

  // The text's own height: a family's padding and border under the headline are no line of it.
  const lines = (el) => {
    const style = getComputedStyle(el);
    const lineHeight = Number.parseFloat(style.lineHeight) || Number.parseFloat(style.fontSize) * 1.2;
    const frame = ["paddingTop", "paddingBottom", "borderTopWidth", "borderBottomWidth"]
      .map((side) => Number.parseFloat(style[side]) || 0)
      .reduce((a, b) => a + b, 0);
    return Math.round((el.getBoundingClientRect().height - frame) / lineHeight);
  };

  function fit(el) {
    if (!el.dataset.deckSize) {
      const style = getComputedStyle(el);
      el.dataset.deckSize = style.fontSize;
      el.dataset.deckLine = style.lineHeight;
    }
    const size = Number.parseFloat(el.dataset.deckSize);
    const line = el.dataset.deckLine;
    const set = (scale) => {
      el.style.fontSize = `${size * scale}px`;
      if (line.endsWith("px")) el.style.lineHeight = `${Number.parseFloat(line) * scale}px`;
    };
    // A long unbroken title wraps, so the line budget sees it instead of a box clipping it.
    el.style.overflowWrap = "anywhere";
    let scale = 1;
    set(scale);
    while (lines(el) > EXPLORER.deck.maxLines && scale * STEP >= EXPLORER.deck.minScale) {
      scale *= STEP;
      set(scale);
    }
  }

  return (deck) => {
    const wanted = plain(deck);
    // The innermost elements printing exactly the headline: a family may print it more than once.
    const printing = [...document.querySelectorAll("#root *")].filter(
      (el) => plain(el.innerText || "") === wanted && ![...el.children].some((c) => plain(c.innerText || "") === wanted)
    );
    const run = () => printing.forEach(fit);
    run();
    void document.fonts.ready.then(run);
  };
})();
