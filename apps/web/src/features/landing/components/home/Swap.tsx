"use client";

import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import type { ReactNode } from "react";

interface SwapProps {
  /** Which example this is; a new one fades in once the last has left. */
  of: number;
  className?: string;
  children: ReactNode;
}

/** One example giving way to the next, in the same place. */
export function Swap({ of, className, children }: Readonly<SwapProps>) {
  return (
    <AnimatePresence mode="wait">
      <m.div
        key={of}
        className={className}
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        transition={{ duration: 0.3, ease: "easeOut" }}
      >
        {children}
      </m.div>
    </AnimatePresence>
  );
}
