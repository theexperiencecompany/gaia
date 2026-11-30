/**
 * Toast bridge from an Effect page to the React shell.
 *
 * The toast surface (sileo) is mounted by the React layouts, so an Effect page
 * reports one as a document event and `apps/web`'s `Toaster` renders it. This
 * module has no imports so the React side can read the name and the detail
 * type without pulling `@effect/ui` into its bundle.
 */

export const TOAST_EVENT = "gaia:toast";

export type ToastKind = "success" | "info" | "warning" | "error";

export interface ToastDetail {
  readonly kind: ToastKind;
  readonly message: string;
}
