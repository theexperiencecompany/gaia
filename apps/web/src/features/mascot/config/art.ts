/** Everything in the shared art folder, by its path there. next.config.mjs turns each file into its address. */
const art = import.meta.glob<string>("./**/*.webp", {
  base: "../../../../../../libs/shared/assets/mascot",
  query: "?url",
  import: "default",
  eager: true,
});

/** Where the browser finds a picture of the shared art folder. */
export function artUrl(path: string): string {
  const url = art[`./${path}`];
  if (!url) throw new Error(`GAIA has no picture at ${path}`);
  return url;
}
