/** The shells, accessories and eyes a GAIA can be drawn with. */

export type MascotSkin =
  | "gaia"
  | "snow"
  | "graphite"
  | "black-gold"
  | "violet"
  | "coral"
  | "sunshine"
  | "mint"
  | "rose"
  | "titanium"
  | "burgundy"
  | "lime"
  | "sage"
  | "emerald"
  | "midnight"
  | "ultraviolet"
  | "lavender"
  | "cherry"
  | "teal"
  | "sky"
  | "orchid"
  | "bubblegum"
  | "sun"
  | "mercury"
  | "venus"
  | "earth"
  | "moon"
  | "mars"
  | "jupiter"
  | "saturn"
  | "uranus"
  | "neptune"
  | "event-horizon"
  | "nebula"
  | "magma"
  | "agate"
  | "dragon-scale"
  | "samurai"
  | "deep-sea"
  | "neon-city"
  | "thermal"
  | "stealth"
  | "race-day"
  | "astronaut"
  | "comic-print"
  | "guilloche"
  | "dunes"
  | "kintsugi"
  | "porcelain"
  | "koi-pond"
  | "aurora"
  | "golden-hour"
  | "great-wave"
  | "clear-shell"
  | "disco"
  | "pearl"
  | "terrazzo"
  | "contour-map"
  | "knit"
  | "stained-glass"
  | "chrome"
  | "moss-garden"
  | "blueprint";

type MascotEyeStyle = "smooth" | "pixel";

type MascotEyeColour =
  | "white"
  | "blue"
  | "green"
  | "amber"
  | "red"
  | "pink"
  | "violet";

type MascotGag =
  | "traffic-cone"
  | "rubber-duck"
  | "fried-egg"
  | "tinfoil-hat"
  | "cooking-pot"
  | "pigeon"
  | "octopus"
  | "silly-disguise"
  | "spa-day"
  | "sleep-mask"
  | "snorkel"
  | "3d-glasses"
  | "googly-eyes"
  | "cone-of-shame"
  | "flamingo-float"
  | "travel-pillow"
  | "lobster-bib"
  | "rain-cloud"
  | "ufo"
  | "out-of-office"
  | "price-tag"
  | "raccoon"
  | "sticky-notes"
  | "coffee-drip"
  | "name-badge";

type MascotHeadwear =
  | "fisherman-beanie"
  | "bucket-hat"
  | "dad-cap"
  | "beret"
  | "straw-hat"
  | "western-hat"
  | "laurel"
  | "crown"
  | "hoodie"
  | "bear-hood"
  | "cat-hood"
  | "grad-cap"
  | "santa"
  | "wizard"
  | "flower-crown"
  | "antlers"
  | "party-hat"
  | "bow"
  | "flower";

type MascotEyewear =
  | "wire-rounds"
  | "thick-frames"
  | "aviators"
  | "cat-eye"
  | "slim-shades"
  | "heart-shades"
  | "ski-goggles"
  | "cyber-visor"
  | "pixel-shades"
  | "monocle"
  | "shades";

type MascotEarwear =
  | "studio-headphones"
  | "retro-foam"
  | "earbuds"
  | "ram-horns"
  | "fox-ears";

type MascotNeckwear =
  | "chunky-scarf"
  | "bow-tie"
  | "bandana"
  | "pearls"
  | "gold-chain";

type MascotCompanion =
  | "napping-cat"
  | "mini-gaia"
  | "origami-crane"
  | "little-bird"
  | "butterflies"
  | "koi-orbit"
  | "satellite"
  | "halo"
  | "wings"
  | "cape"
  | "katana"
  | "thrusters"
  | "fireflies";

/** One GAIA's look. */
export interface Mascot {
  name: string;
  skin: MascotSkin;
  eye_style: MascotEyeStyle;
  /** Left out, its eyes take the colour of its skin. */
  eye_colour?: MascotEyeColour;
  gag?: MascotGag;
  headwear?: MascotHeadwear;
  eyewear?: MascotEyewear;
  earwear?: MascotEarwear;
  neckwear?: MascotNeckwear;
  companion?: MascotCompanion;
}
