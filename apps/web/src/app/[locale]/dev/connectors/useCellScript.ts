import { type RefObject, useEffect, useRef } from "react";

/** What a cell does to its component after mount, to reach a state only a user can. */
export interface CellScript {
  /** Typed into the cell's key fields, by field name. */
  fields?: Record<string, string>;
  /** Submit the key form once the fields are in. */
  submitKey?: boolean;
  /** Press the button with this accessible name. */
  pressLabel?: string;
}

type TextControl = HTMLInputElement | HTMLTextAreaElement;

function typeInto(control: TextControl, value: string): void {
  // React tracks the value it last set; only the prototype setter makes the change visible to onChange.
  const prototype =
    control instanceof HTMLTextAreaElement
      ? HTMLTextAreaElement.prototype
      : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(prototype, "value")?.set?.call(
    control,
    value,
  );
  control.dispatchEvent(new Event("input", { bubbles: true }));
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
    for (const [name, value] of Object.entries(script.fields ?? {})) {
      const control = root.querySelector<TextControl>(
        `input[name="${name}"], textarea[name="${name}"]`,
      );
      if (control) typeInto(control, value);
    }
    // The button enables on the render the typed fields cause.
    const frame = requestAnimationFrame(() => {
      if (script.submitKey) press(root.querySelector("button[type=submit]"));
      if (script.pressLabel) {
        press(root.querySelector(`[aria-label="${script.pressLabel}"]`));
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [script]);
  return ref;
}
