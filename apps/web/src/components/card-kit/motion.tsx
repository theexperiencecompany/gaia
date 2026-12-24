import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import type { CSSProperties, ReactNode } from "react";

interface CollapseProps {
  isOpen: boolean;
  children: ReactNode;
}

/** Fades a card's body in and out with its header's toggle. */
export function Collapse({ isOpen, children }: Readonly<CollapseProps>) {
  return (
    <AnimatePresence initial={false}>
      {isOpen && (
        <m.div
          layout
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2, ease: "easeInOut" }}
          className="overflow-hidden"
        >
          {children}
        </m.div>
      )}
    </AnimatePresence>
  );
}

interface PopInProps {
  /** Its place in the row: each pops in just after the one before. */
  index: number;
  className?: string;
  style?: CSSProperties;
  children: ReactNode;
}

export function PopIn({
  index,
  className,
  style,
  children,
}: Readonly<PopInProps>) {
  return (
    <m.div
      className={className}
      style={style}
      initial={{ scale: 0.6, filter: "blur(10px)" }}
      animate={{ scale: 1, filter: "blur(0px)" }}
      transition={{
        delay: index * 0.07,
        duration: 0.15,
        ease: [0.19, 1, 0.22, 1],
      }}
    >
      {children}
    </m.div>
  );
}
