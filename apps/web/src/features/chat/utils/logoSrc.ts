/** Whether a logo is a drawing on nothing, which needs a tile behind it; a raster logo is its own tile. */
export const isSvgSrc = (src: string): boolean =>
  src.toLowerCase().endsWith(".svg");
