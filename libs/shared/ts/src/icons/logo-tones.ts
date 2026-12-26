import tones from "./logo-tones.generated.json";

/** What a logo of ours needs to be seen on a light surface: its white turned dark, or a line round it. */
export type LogoTone = keyof typeof tones;

const TONES: ReadonlyMap<string, LogoTone> = new Map([
  ...tones.flip.map((path) => [path, "flip"] as const),
  ...tones.edge.map((path) => [path, "edge"] as const),
]);

/** The treatment for a logo by its address on the website, or undefined when it already reads. */
export const logoToneOf = (src: string): LogoTone | undefined =>
  TONES.get(src.replace(/^https?:\/\/[^/]+/, ""));
