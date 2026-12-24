/** A colour somebody picked, as words: light deepens it as text-picked does (app/styles/roles.css). */
export const pickedInk = (color: string) =>
  `light-dark(color-mix(in oklab, ${color} 60%, black), ${color})`;
