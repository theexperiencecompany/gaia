/** Counts what must not be interrupted and has no store of its own, such as an open sheet. */
export function createHolds() {
  const held = new Set<symbol>();
  return {
    /** Take a hold; the returned call lets go of it. */
    hold: (): (() => void) => {
      const mine = Symbol();
      held.add(mine);
      return () => {
        held.delete(mine);
      };
    },
    isHeld: (): boolean => held.size > 0,
  };
}
