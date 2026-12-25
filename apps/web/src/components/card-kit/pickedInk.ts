const ink = (color: string) =>
  `light-dark(color-mix(in oklab, ${color} 60%, black), ${color})`;

/** Turns a colour somebody picked into one for words: light deepens it as text-picked does (app/styles/roles.css). */
export const usePickedInk = () => ink;
