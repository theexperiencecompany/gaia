import "react";

declare module "react" {
  interface CSSProperties {
    /** A colour somebody picked, read by the bg-picked, text-picked and border-picked classes. */
    "--picked"?: string;
    "--mark"?: string;
    /** How much of it bg-picked-soft keeps, as a percentage; 20% unless set. */
    "--picked-share"?: string;
  }
}
