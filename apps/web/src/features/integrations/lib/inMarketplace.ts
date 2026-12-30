import type { MyIntegrationItem } from "@shared/api/generated";

/** Whether everyone can add it: GAIA's own apps, and those their makers published. */
export const isInMarketplace = ({
  source,
  isPublic,
}: Pick<MyIntegrationItem, "source" | "isPublic">): boolean =>
  source === "platform" || isPublic === true;
