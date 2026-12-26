/** The animated file's colour settings; null hides what the colour paints. */
export interface MascotColours {
  eyeRim: string;
  eyeLight: string;
  eyeGlow: string;
  screen: string;
  screenMid: string;
  screenDeep: string;
  edgeDark: string;
  edgeLight: string;
  shine: string;
  shineDots: string | null;
  vent: string;
}

/** Where a skin's picture sits: the shell itself, behind the ball or over it. */
export type SkinLayer = "shell" | "back" | "body";

/** Where an accessory's picture sits: behind the ball, over it, on the glass (it turns with the face) or on top (it hops off when the ball spins). */
export type AccessoryLayer = "back" | "body" | "face" | "top";

export interface SkinLook {
  label: string;
  /** The ball's size against the plain one: skins that reach past the outline draw it smaller. */
  size: number;
  colours: MascotColours;
  layers: readonly SkinLayer[];
}

export interface AccessoryLook {
  label: string;
  layers: readonly AccessoryLayer[];
}
