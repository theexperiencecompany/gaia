import * as m from "motion/react-m";
import styles from "./ThoughtCloud.module.css";

const POP = { type: "spring", stiffness: 480, damping: 22 } as const;
const HIDDEN = { opacity: 0, scale: 0.3 };
const SHOWN = { opacity: 1, scale: 1 };
const GONE = { opacity: 0, scale: 0.6, transition: { duration: 0.12 } };
/** The dots rise one after the other, then the cloud. */
const STEP_S = 0.07;
const DOTS = [styles.small, styles.middle, styles.large];

/** A thought over GAIA's top right: three dots rising to a cloud with a word in it. */
export function ThoughtCloud({ children }: Readonly<{ children: string }>) {
  return (
    <div aria-hidden className={styles.thought}>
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
        <span className={styles.word}>{children}</span>
      </m.div>
    </div>
  );
}
