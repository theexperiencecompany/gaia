import { Command } from "@effect/ui";
import { Effect, Schema } from "effect";
import { TOAST_EVENT, type ToastDetail } from "./toastEvents";

const ToastKind = Schema.Literals(["success", "info", "warning", "error"]);

export const dispatchToast = (detail: ToastDetail): Effect.Effect<void> =>
  Effect.sync(() => {
    if (typeof document === "undefined") return;
    document.dispatchEvent(
      new CustomEvent<ToastDetail>(TOAST_EVENT, { detail }),
    );
  });

/**
 * Shows one toast through the React shell that hosts the Effect root. React
 * pages call `toast.*` directly; this is the same surface for an Effect page.
 */
export class NotifyToast extends Command.Service<NotifyToast>()(
  "Ui/NotifyToast",
  {
    args: { kind: ToastKind, message: Schema.String },
  },
) {
  static readonly layer = this.toLayer(({ kind, message }) =>
    dispatchToast({ kind, message }),
  );
}
