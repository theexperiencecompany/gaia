"use client";

import { Chip } from "@heroui/react";
import { Globe02Icon } from "@icons";
import type { HttpRequestDescription } from "@shared/api/generated";
import { faviconUrl } from "@shared/cards/favicon";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";

const TILE_ICON_SIZE_PX = 21;
const GLOBE_TILE = "bg-zinc-700";

type MethodColor = "success" | "accent" | "warning" | "danger" | "default";

const METHOD_COLOR: Record<string, MethodColor> = {
  GET: "success",
  POST: "accent",
  PUT: "warning",
  PATCH: "warning",
  DELETE: "danger",
};

/** The tile of an HTTP request: the target host's favicon, or a globe when the host is unknown. */
export function HttpRequestTile({
  http,
}: Readonly<{ http: HttpRequestDescription }>) {
  if (!http.host) {
    return (
      <div className="relative rounded-lg p-1">
        <div className={`absolute inset-0 rounded-lg ${GLOBE_TILE}`} />
        <Globe02Icon
          width={TILE_ICON_SIZE_PX}
          height={TILE_ICON_SIZE_PX}
          className="relative text-zinc-300"
        />
      </div>
    );
  }
  return (
    <IntegrationIcon
      integrationId={http.host}
      iconUrl={faviconUrl(http.host, 64)}
      size={TILE_ICON_SIZE_PX}
      showBackground
    />
  );
}

/** A small badge with the request's method, toned by what the method does. */
export function HttpMethodChip({ method }: Readonly<{ method: string }>) {
  return (
    <Chip
      size="sm"
      variant="soft"
      color={METHOD_COLOR[method] ?? "default"}
      className="h-5 shrink-0 text-[10px] font-medium"
    >
      {method}
    </Chip>
  );
}
