import type { ConnectorCardInfo } from "@shared/api/generated";

/** The connect button's label: a connector's key is checked against its service before it is saved. */
export function keyActionLabel(
  connector: ConnectorCardInfo | null | undefined,
  isPending: boolean,
  idleLabel: string,
): string {
  return isPending && connector ? "Verifying…" : idleLabel;
}
