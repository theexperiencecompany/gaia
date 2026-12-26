"use client";

import * as m from "motion/react-m";
import type { ReactNode } from "react";

interface AppearProps {
  /** Its place among the things that arrive one after another. */
  turn?: number;
  className?: string;
  children: ReactNode;
}

/** Rises into place the first time it is on screen. */
export function Appear({
  turn = 0,
  className,
  children,
}: Readonly<AppearProps>) {
  return (
    <m.div
      className={className}
      initial={{ opacity: 0, y: 18 }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true, amount: 0.3 }}
      transition={{
        duration: 0.6,
        ease: [0.22, 1, 0.36, 1],
        delay: 0.1 + turn * 0.28,
      }}
    >
      {children}
    </m.div>
  );
}
