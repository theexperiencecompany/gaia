import type { MascotLook } from "@gaia/shared/mascot/options";
import type { ImageSourcePropType } from "react-native";

/** An icon that ships in the app, and the GAIA that is on it. */
export interface AppIcon {
  id: string;
  label: string;
  picture: ImageSourcePropType;
  look: Partial<MascotLook> & Pick<MascotLook, "skin">;
  /** Drawn for an occasion: it stands for a GAIA only when that one is dressed for it too. */
  isOccasion?: true;
}

/** The icon the app is installed with: GAIA as nobody has changed it. */
export const GAIA_ICON: AppIcon = {
  id: "gaia",
  label: "GAIA",
  picture: require("@/assets/app-icons/gaia.webp"),
  look: { skin: "gaia" },
};
export const OWN_ICON = GAIA_ICON.id;

export const APP_ICON_GROUPS: readonly {
  label: string;
  icons: readonly AppIcon[];
}[] = [
  {
    label: "Colours and patterns",
    icons: [
      GAIA_ICON,
      {
        id: "my-snow",
        label: "Snow",
        picture: require("@/assets/app-icons/my-snow.webp"),
        look: { skin: "snow", headwear: "fisherman-beanie" },
      },
      {
        id: "my-gold",
        label: "Black gold",
        picture: require("@/assets/app-icons/my-gold.webp"),
        look: { skin: "black-gold", headwear: "laurel" },
      },
      {
        id: "my-coral",
        label: "Coral",
        picture: require("@/assets/app-icons/my-coral.webp"),
        look: { skin: "coral", headwear: "flower" },
      },
      {
        id: "my-mint",
        label: "Mint",
        picture: require("@/assets/app-icons/my-mint.webp"),
        look: { skin: "mint", earwear: "studio-headphones" },
      },
      {
        id: "my-violet",
        label: "Violet",
        picture: require("@/assets/app-icons/my-violet.webp"),
        look: { skin: "violet", headwear: "crown" },
      },
      {
        id: "my-rose",
        label: "Rose",
        picture: require("@/assets/app-icons/my-rose.webp"),
        look: { skin: "rose", headwear: "bow" },
      },
      {
        id: "chrome",
        label: "Chrome",
        picture: require("@/assets/app-icons/chrome.webp"),
        look: { skin: "chrome" },
      },
      {
        id: "royal",
        label: "Porcelain",
        picture: require("@/assets/app-icons/royal.webp"),
        look: { skin: "porcelain", headwear: "crown" },
      },
      {
        id: "golden",
        label: "Kintsugi",
        picture: require("@/assets/app-icons/golden.webp"),
        look: { skin: "kintsugi" },
      },
      {
        id: "my-glass",
        label: "Stained glass",
        picture: require("@/assets/app-icons/my-glass.webp"),
        look: { skin: "stained-glass", eyewear: "wire-rounds" },
      },
      {
        id: "my-koi",
        label: "Koi pond",
        picture: require("@/assets/app-icons/my-koi.webp"),
        look: { skin: "koi-pond", eyewear: "monocle" },
      },
      {
        id: "my-moss",
        label: "Moss garden",
        picture: require("@/assets/app-icons/my-moss.webp"),
        look: { skin: "moss-garden", headwear: "flower-crown" },
      },
      {
        id: "my-wave",
        label: "Great wave",
        picture: require("@/assets/app-icons/my-wave.webp"),
        look: { skin: "great-wave", headwear: "straw-hat" },
      },
      {
        id: "my-samurai",
        label: "Samurai",
        picture: require("@/assets/app-icons/my-samurai.webp"),
        look: { skin: "samurai" },
      },
      {
        id: "my-neon",
        label: "Neon city",
        picture: require("@/assets/app-icons/my-neon.webp"),
        look: { skin: "neon-city", earwear: "retro-foam" },
      },
      {
        id: "deep-sea",
        label: "Deep sea",
        picture: require("@/assets/app-icons/deep-sea.webp"),
        look: { skin: "deep-sea", gag: "snorkel" },
      },
      {
        id: "astronaut",
        label: "Astronaut",
        picture: require("@/assets/app-icons/astronaut.webp"),
        look: { skin: "astronaut" },
      },
      {
        id: "cowboy",
        label: "Cowboy",
        picture: require("@/assets/app-icons/cowboy.webp"),
        look: { skin: "dunes", headwear: "western-hat" },
      },
      {
        id: "artist",
        label: "Artist",
        picture: require("@/assets/app-icons/artist.webp"),
        look: { skin: "comic-print", headwear: "beret" },
      },
      {
        id: "racer",
        label: "Racer",
        picture: require("@/assets/app-icons/racer.webp"),
        look: { skin: "race-day" },
      },
      {
        id: "bookish",
        label: "Bookish",
        picture: require("@/assets/app-icons/bookish.webp"),
        look: { skin: "contour-map", eyewear: "thick-frames" },
      },
      {
        id: "chef",
        label: "Chef",
        picture: require("@/assets/app-icons/chef.webp"),
        look: { skin: "terrazzo", gag: "cooking-pot" },
      },
    ],
  },
  {
    label: "Moods",
    icons: [
      {
        id: "focus",
        label: "Focus",
        picture: require("@/assets/app-icons/focus.webp"),
        look: { skin: "stealth" },
      },
      {
        id: "night-owl",
        label: "Night owl",
        picture: require("@/assets/app-icons/night-owl.webp"),
        look: { skin: "aurora" },
      },
      {
        id: "rainy-day",
        label: "Rainy day",
        picture: require("@/assets/app-icons/rainy-day.webp"),
        look: { skin: "blueprint" },
      },
      {
        id: "gamer",
        label: "Gamer",
        picture: require("@/assets/app-icons/gamer.webp"),
        look: { skin: "neon-city", earwear: "retro-foam" },
        isOccasion: true,
      },
      {
        id: "music",
        label: "Music",
        picture: require("@/assets/app-icons/music.webp"),
        look: { skin: "violet", earwear: "studio-headphones" },
      },
      {
        id: "beach",
        label: "Beach",
        picture: require("@/assets/app-icons/beach.webp"),
        look: { skin: "great-wave", headwear: "straw-hat" },
        isOccasion: true,
      },
      {
        id: "movie-night",
        label: "Movie night",
        picture: require("@/assets/app-icons/movie-night.webp"),
        look: { skin: "stealth", gag: "3d-glasses" },
        isOccasion: true,
      },
      {
        id: "graduation",
        label: "Graduation",
        picture: require("@/assets/app-icons/graduation.webp"),
        look: { skin: "graphite", headwear: "grad-cap" },
        isOccasion: true,
      },
      {
        id: "birthday",
        label: "Birthday",
        picture: require("@/assets/app-icons/birthday.webp"),
        look: { skin: "coral", headwear: "party-hat" },
        isOccasion: true,
      },
    ],
  },
  {
    label: "Seasons and holidays",
    icons: [
      {
        id: "spring",
        label: "Spring",
        picture: require("@/assets/app-icons/spring.webp"),
        look: { skin: "moss-garden", headwear: "flower-crown" },
        isOccasion: true,
      },
      {
        id: "summer",
        label: "Summer",
        picture: require("@/assets/app-icons/summer.webp"),
        look: { skin: "sunshine", eyewear: "aviators" },
      },
      {
        id: "winter",
        label: "Winter",
        picture: require("@/assets/app-icons/winter.webp"),
        look: { skin: "knit", headwear: "fisherman-beanie" },
      },
      {
        id: "new-year",
        label: "New year",
        picture: require("@/assets/app-icons/new-year.webp"),
        look: { skin: "black-gold", headwear: "party-hat" },
        isOccasion: true,
      },
      {
        id: "lunar-new-year",
        label: "Lunar new year",
        picture: require("@/assets/app-icons/lunar-new-year.webp"),
        look: { skin: "cherry" },
        isOccasion: true,
      },
      {
        id: "valentines",
        label: "Valentine's",
        picture: require("@/assets/app-icons/valentines.webp"),
        look: { skin: "rose" },
        isOccasion: true,
      },
      {
        id: "carnival",
        label: "Carnival",
        picture: require("@/assets/app-icons/carnival.webp"),
        look: {
          skin: "disco",
          headwear: "flower-crown",
          eyewear: "heart-shades",
        },
      },
      {
        id: "st-patricks",
        label: "St Patrick's",
        picture: require("@/assets/app-icons/st-patricks.webp"),
        look: { skin: "emerald" },
        isOccasion: true,
      },
      {
        id: "holi",
        label: "Holi",
        picture: require("@/assets/app-icons/holi.webp"),
        look: { skin: "snow" },
        isOccasion: true,
      },
      {
        id: "easter",
        label: "Easter",
        picture: require("@/assets/app-icons/easter.webp"),
        look: { skin: "bubblegum" },
        isOccasion: true,
      },
      {
        id: "earth-day",
        label: "Earth Day",
        picture: require("@/assets/app-icons/earth-day.webp"),
        look: { skin: "earth", headwear: "flower" },
      },
      {
        id: "halloween",
        label: "Halloween",
        picture: require("@/assets/app-icons/halloween.webp"),
        look: { skin: "magma", headwear: "wizard" },
      },
      {
        id: "diwali",
        label: "Diwali",
        picture: require("@/assets/app-icons/diwali.webp"),
        look: { skin: "violet" },
        isOccasion: true,
      },
      {
        id: "christmas",
        label: "Christmas",
        picture: require("@/assets/app-icons/christmas.webp"),
        look: { skin: "gaia", headwear: "santa" },
        isOccasion: true,
      },
    ],
  },
];

export const APP_ICONS: readonly AppIcon[] = APP_ICON_GROUPS.flatMap(
  ({ icons }) => icons,
);
