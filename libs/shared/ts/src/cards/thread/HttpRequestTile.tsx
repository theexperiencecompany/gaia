import { Box, Chip, IntegrationIcon } from "@card-kit";
import { Globe02Icon } from "@icons";
import type { HttpRequestDescription } from "../../api/generated";
import { faviconUrl } from "../favicon";

const TILE_ICON_SIZE_PX = 21;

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
      <Box className="rounded-lg bg-zinc-700 p-1">
        <Globe02Icon
          width={TILE_ICON_SIZE_PX}
          height={TILE_ICON_SIZE_PX}
          className="text-zinc-300"
        />
      </Box>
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
      <Chip.Label>{method}</Chip.Label>
    </Chip>
  );
}
