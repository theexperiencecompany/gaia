import { type RefObject, useEffect, useRef } from "react";

/** What a cell does to its component after mount, to reach a state only a user can. */
export interface CellScript {
  /** Typed into the cell's key field. */
  key?: string;
  /** Press the button beside the key field once the key is in. */
  submitKey?: boolean;
  /** Press the button with this accessible name. */
  pressLabel?: string;
}

function typeInto(input: HTMLInputElement, value: string): void {
  // React tracks the value it last set; only the prototype setter makes the change visible to onChange.
  Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

function press(button: Element | null | undefined): void {
  if (button instanceof HTMLElement) button.click();
}

/** Run a cell's script once against the real component, through the DOM a user would touch. */
export function useCellScript(
  script: CellScript | undefined,
): RefObject<HTMLDivElement | null> {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const root = ref.current;
    if (!root || !script) return;
    const input = root.querySelector<HTMLInputElement>("input[type=password]");
    if (script.key && input) typeInto(input, script.key);
    // The button enables on the render the typed key causes.
    const frame = requestAnimationFrame(() => {
      if (script.submitKey)
        press(input?.parentElement?.querySelector("button"));
      if (script.pressLabel) {
        press(root.querySelector(`[aria-label="${script.pressLabel}"]`));
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [script]);
  return ref;
}
