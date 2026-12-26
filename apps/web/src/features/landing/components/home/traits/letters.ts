export interface Letter {
  name: string;
  /** Its top, all that shows in the pile: a tenth of the whole letter to load. */
  cover: string;
  src: string;
  width: number;
  height: number;
}

/** Built by apps/api/scripts/build_edition_thumbnails.py, all this wide. */
const EDITION_WIDTH = 1144;
const cover = (letter: string) => `/images/landing/letters/${letter}.webp`;
const edition = (name: string, family: string, height: number): Letter => ({
  name,
  cover: cover(family),
  src: `/images/briefing/editions/demo/${family}.webp`,
  width: EDITION_WIDTH,
  height,
});

/** The same kind of morning in some of the designs a letter comes in, mixed so that neighbours look nothing alike. */
export const LETTERS: readonly Letter[] = [
  {
    name: "Starry Night",
    cover: cover("starry-night"),
    src: "/images/landing/brief-starry-night.webp",
    width: 1144,
    height: 2681,
  },
  {
    name: "Air mail",
    cover: cover("air-mail"),
    src: "/images/landing/brief-air-mail.webp",
    width: 1004,
    height: 2315,
  },
  edition("Swiss", "swiss", 5042),
  edition("Broadsheet", "broadsheet", 6277),
  edition("Exhibition", "exhibition", 5741),
  edition("Metro map", "metromap", 4947),
  edition("Playfair", "playfair", 4938),
  edition("Memo", "memo", 5405),
  edition("Flight plan", "flightplan", 4811),
  edition("Menu", "menu", 4269),
  edition("Gradient", "gradient", 4726),
  edition("Receipt", "receipt", 6204),
];

/** How a cover is asked for, the same in the pile and under the open letter, so it is loaded once. */
export const COVER_IMAGE = {
  width: 800,
  height: 1400,
  sizes: "(min-width: 1024px) 260px, 68vw",
} as const;
