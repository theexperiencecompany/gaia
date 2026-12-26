import * as m from "motion/react-m";
import { TextMorph } from "torph/react";
import styles from "./ThoughtCloud.module.css";

const POP = { type: "spring", stiffness: 480, damping: 22 } as const;
const HIDDEN = { opacity: 0, scale: 0.3 };
const SHOWN = { opacity: 1, scale: 1 };
const GONE = { opacity: 0, scale: 0.6, transition: { duration: 0.12 } };
/** The dots rise one after the other, then the cloud. */
const STEP_S = 0.07;
/** One feeling turning into the next, letter by letter; the cloud goes with its width. */
const MORPH_MS = 320;
const DOTS = [styles.small, styles.middle, styles.large];

interface ThoughtCloudProps {
  /** For a GAIA beside words. */
  isSmall: boolean;
  children: string;
}

/** A thought at GAIA's top left: three dots rising to a cloud with a word in it. */
export function ThoughtCloud({
  isSmall,
  children,
}: Readonly<ThoughtCloudProps>) {
  return (
    <div
      aria-hidden
      data-small={isSmall || undefined}
      className={styles.thought}
    >
      {DOTS.map((dot, index) => (
        <m.span
          key={dot}
          className={dot}
          initial={HIDDEN}
          animate={SHOWN}
          exit={GONE}
          transition={{ ...POP, delay: index * STEP_S }}
        />
      ))}
      <m.div
        className={styles.cloud}
        initial={HIDDEN}
        animate={SHOWN}
        exit={GONE}
        transition={{ ...POP, delay: DOTS.length * STEP_S }}
      >
        <span className={styles.puffs} />
        <TextMorph className={styles.word} duration={MORPH_MS}>
          {children}
        </TextMorph>
      </m.div>
    </div>
  );
}
