import * as m from "motion/react-m";

/** A finger on whatever is around it. */
export function Tap() {
  return (
    <m.span
      aria-hidden
      initial={{ opacity: 0, scale: 1.8 }}
      animate={{ opacity: [0, 1, 1, 0], scale: [1.8, 1, 0.85, 1.3] }}
      transition={{ duration: 0.9, times: [0, 0.35, 0.6, 1] }}
      className="pointer-events-none absolute top-1/2 left-1/2 -mt-5 -ml-5 size-10 rounded-full bg-frost ring-2 ring-line-strong"
    />
  );
}
