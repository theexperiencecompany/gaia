import type { MyIntegrationItem } from "@shared/api/generated";

/** A platform Composio integration the user has not connected; override status and connectionState together. */
export function makeMyIntegration(
  id: string,
  overrides: Partial<MyIntegrationItem> = {},
): MyIntegrationItem {
  return {
    id,
    name: id,
    description: `${id} integration`,
    category: "productivity",
    status: "not_connected",
    connectionState: "disconnected",
    disconnectRemoves: false,
    connectMethods: [],
    managedBy: "composio",
    source: "platform",
    slug: id.toLowerCase(),
    ...overrides,
  };
}
