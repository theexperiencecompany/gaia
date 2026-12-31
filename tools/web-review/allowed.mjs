/** Looks that break a rule on purpose, each with its reason. Match the narrowest class or words that name the thing. */
export const ALLOWED = [
  { rule: "a box is the shade of what it sits on", match: /h-50.*bg-picked|h-72.*scheme-(light|dark)/, page: /^\/brand$/, reason: "/brand shows the logo on its light and its dark, and the swatches, in either theme" },
  { rule: "a grey outside the approved few", match: /h-72.*scheme-(light|dark)/, page: /^\/brand$/, reason: "/brand shows the logo on its light and its dark, in either theme" },
  { rule: "a box is the shade of what it sits on", match: /(^| )opacity-30( |$)/, reason: "a finished todo is dimmed whole" },
  { rule: "a faded icon", match: /./, page: /^\/(todos\/completed|c\/)/, reason: "a finished todo is dimmed whole" },
  { rule: "text is hard to read", match: /./, page: /^\/wake-listener$/, reason: "a hidden window that only listens; nobody reads it" },
  { rule: "a grey outside the approved few", match: /h-14 w-14 .*rounded-full/, reason: "the dark veil that asks for a new photo" },
  { rule: "a shadow", match: /__popover|(modal|alert-dialog|drawer)__dialog|(^| )(popover|tooltip|floats)( |$)/, reason: "HeroUI's own elevation of what floats over the page" },
  { rule: "a shadow", match: /^div$/, page: /^\/settings\/profile$/, reason: "the colour picker's own handles (react-best-gradient-color-picker)" },
  { rule: "a grey outside the approved few", match: /^div$/, page: /^\/settings\/profile$/, reason: "the colour picker's own tabs" },
  { rule: "text is hard to read", match: /^div$/, page: /^\/settings\/profile$/, reason: "the colour picker's own tabs" },
  { rule: "a shadow", match: /w-64 rounded-3xl shadow-object/, page: /^\/use-cases/, reason: "a pile of real workflow cards, lying on each other" },
  { rule: "a shadow", match: /h-auto w-full shadow-object|button--icon-only.*shadow-object/, page: /^\/$/, reason: "the pile of morning letters, and the control that floats over it" },
  { rule: "a shadow", match: /rounded-app-icon bg-sheet shadow-object/, page: /^\/$/, reason: "an app's white tile on a white page, as on a home screen" },
  { rule: "a shadow", match: /rounded-t-3xl bg-card shadow-object/, page: /^\/$/, reason: "a picture of GAIA's own computer window" },
  { rule: "a shadow", match: /^glass$/, page: /^\/(login|signup|desktop-login|redirect)$/, reason: "the blue light round GAIA's sign-in card, as in the desktop app, not a shadow under it" },
];
