import "react";

declare module "react" {
  interface CSSProperties {
    /** A colour somebody picked, read by the bg-picked, text-picked and border-picked classes. */
    "--picked"?: string;
    /** How wide one chip of a row may be, where their number depends on it. */
    "--widest"?: string;
    /** The picture mask-mark fills with the background. */
    "--mark"?: string;
    /** The 404 scene's own colours: its page, its 4s and its finer lines. */
    "--page"?: string;
    "--ink"?: string;
    "--trail"?: string;
    /** How much of it bg-picked-soft keeps, as a percentage; 20% unless set. */
    "--picked-share"?: string;
  }
}
