import { cn } from "@/lib/utils";

/** How far GAIA has got with a file, from nothing to finished. */
export interface PageProps {
  step: number;
}

const PART = "transition-[opacity,translate] duration-500 ease-out";
/** A part of the file that fades in once it is there. */
export const partOf = (isThere: boolean) =>
  cn(PART, !isThere && "translate-y-2 opacity-0");
