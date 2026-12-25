/** Looks that break a rule on purpose, each with its reason. Match the narrowest class or words that name the thing. */
export const ALLOWED = [
  { rule: "a box is the shade of what it sits on", match: /aspect-\[4\/3\].*bg-(sheet|void)|h-50.*bg-picked/, reason: "/brand shows the logo on pure white and pure black, and the two swatches" },
  { rule: "a box is the shade of what it sits on", match: /(^| )opacity-30( |$)/, reason: "a finished todo is dimmed whole" },
  { rule: "a faded icon", match: /./, page: /^\/(todos\/completed|c\/)/, reason: "a finished todo is dimmed whole" },
  { rule: "text is hard to read", match: /./, page: /^\/wake-listener$/, reason: "a hidden window that only listens; nobody reads it" },
  { rule: "a grey outside the approved few", match: /h-14 w-14 .*rounded-full/, reason: "the dark veil that asks for a new photo" },
  { rule: "a shadow", match: /^div$/, page: /^\/settings\/profile$/, reason: "the colour picker's own handles (react-best-gradient-color-picker)" },
  { rule: "a grey outside the approved few", match: /^div$/, page: /^\/settings\/profile$/, reason: "the colour picker's own tabs" },
  { rule: "text is hard to read", match: /^div$/, page: /^\/settings\/profile$/, reason: "the colour picker's own tabs" },
  { rule: "a shadow", match: /^rounded-\[31px\]$/, page: /^\/$/, reason: "the blue light behind the home page's phone, not a shadow under it" },
  { rule: "a shadow", match: /^glass$/, page: /^\/(login|signup|desktop-login)$/, reason: "the blue light round GAIA's sign-in card, as in the desktop app, not a shadow under it" },
  { rule: "a shadow", match: /^desktop-login-card /, page: /^\/desktop-login$/, reason: "the blue light round GAIA's card, as in the desktop app, not a shadow under it" },
];
