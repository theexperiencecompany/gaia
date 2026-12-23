import {
  STAMP_HEIGHT,
  STAMP_OUTLINE,
  STAMP_WIDTH,
} from "@shared/settings/stampSheet";

/** A city still to collect: the stamp's perforated silhouette, in the album's grid. */
export function StampBlank() {
  return (
    <svg
      viewBox={`0 0 ${STAMP_WIDTH} ${STAMP_HEIGHT}`}
      aria-hidden
      className="h-full w-full"
    >
      <path d={STAMP_OUTLINE} className="fill-zinc-800" />
    </svg>
  );
}
