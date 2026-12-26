import { Box, Chip, IntegrationIcon } from "@card-kit";
import { Globe02Icon } from "@icons";
import type { HttpRequestDescription } from "../../api/generated";
import { faviconUrl } from "../favicon";
import { STEP_ICON_PX } from "./step-icon";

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
      <Box className="rounded-lg bg-control p-1">
        <Globe02Icon
          width={STEP_ICON_PX}
          height={STEP_ICON_PX}
          className="text-ink-body"
        />
      </Box>
    );
  }
  return (
    <IntegrationIcon
      integrationId={http.host}
      iconUrl={faviconUrl(http.host, 64)}
      size={STEP_ICON_PX}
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
      className="h-5 shrink-0 text-3xs font-medium"
    >
      <Chip.Label>{method}</Chip.Label>
    </Chip>
  );
}
