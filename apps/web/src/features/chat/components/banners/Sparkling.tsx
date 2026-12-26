import styles from "./Sparkling.module.css";

/** A word with a little magic on it: light runs over it and sparkles come and go. */
export function Sparkling({ children }: Readonly<{ children: string }>) {
  return (
    <span className={styles.word}>
      {children}
      <span aria-hidden className={styles.first} />
      <span aria-hidden className={styles.second} />
      <span aria-hidden className={styles.third} />
      <span aria-hidden className={styles.fourth} />
    </span>
  );
}
