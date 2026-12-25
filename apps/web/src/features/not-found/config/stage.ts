/** The 404 pages are drawn on a 1440 by 900 board; everything on them is placed in its units. */
export const BOARD = { width: 1440, height: 900 };
export const BALL = { x: 720, y: 392, size: 344 };
/** What must stay on screen of the board: the "404" and the words under it. */
export const SHOWN = { width: 1080, height: 860 };
export const MAX_SCALE = 1.2;
/** A prop's own units, which are the ball's at 400 across. */
export const PROP_SCALE = BALL.size / 400;

export const PICTURE = {
  box: "/images/mascot/not-found/box.svg",
  moth: "/images/mascot/not-found/moth.svg",
  map: "/images/mascot/not-found/map.webp",
} as const;

export const POSTERS = [
  { src: "/images/mascot/not-found/poster-page.webp", mood: "hopeful" },
  { src: "/images/mascot/not-found/poster-sock.webp", mood: "teary" },
  { src: "/images/mascot/not-found/poster-tab.webp", mood: "worried" },
] as const;
