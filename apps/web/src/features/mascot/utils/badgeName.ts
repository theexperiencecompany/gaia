/** The gag that has GAIA's name written on it. */
export const NAME_BADGE = "name-badge";

/** The white strip the name goes on, in the drawing's units. */
const STRIP_WIDTH = 126;
const TALLEST = 36;

/** About how wide a character is for its size: Latin letters are narrow, most other scripts and emoji square. */
const widthOf = (character: string) =>
  (character.codePointAt(0) ?? 0) < 0x2000 ? 0.66 : 1.05;

const escaped = (text: string) =>
  text.replace(/[&<>]/g, (character) => `&#${character.charCodeAt(0)};`);

/** The name for the badge as a picture laid out like the other top pictures, as large as fits. */
export function badgeName(name: string): string {
  const width = Array.from(name).reduce((sum, c) => sum + widthOf(c), 0);
  const size = Math.min(TALLEST, STRIP_WIDTH / width);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="-400 -440 800 800" width="1000" height="1000"><text transform="translate(-72 168) rotate(-9)" y="10" text-anchor="middle" dominant-baseline="central" font-family="ui-rounded, system-ui, sans-serif" font-weight="800" font-size="${size.toFixed(1)}" fill="#1c3fae">${escaped(name)}</text></svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
}
