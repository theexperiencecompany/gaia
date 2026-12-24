import {
  Box,
  ExternalLink,
  Heading,
  Paragraph,
  Picture,
  Text,
} from "@card-kit";
import { InternetIcon } from "@icons";
import { useState } from "react";
import type { SearchResultItem } from "../api/generated";
import { faviconUrl } from "./favicon";
import { safeUrl } from "./safeUrl";
import { surfaceVariants } from "./surface";

const FAVICON_PX = 64;

/** A site's icon, or a globe when it has none. */
export function Favicon({ host }: Readonly<{ host: string | undefined }>) {
  const [isMissing, setIsMissing] = useState(false);
  if (!host || isMissing)
    return <InternetIcon width={16} height={16} className="text-ink-faint" />;
  return (
    <Picture
      src={faviconUrl(host, FAVICON_PX)}
      alt={`${host} favicon`}
      width={16}
      height={16}
      className="size-4 rounded-full"
      onError={() => setIsMissing(true)}
    />
  );
}

type LinkRow = Pick<SearchResultItem, "url" | "title" | "content">;

function Row({ link: { url, title, content } }: Readonly<{ link: LinkRow }>) {
  const host = safeUrl(url)?.hostname.replace(/^www\./, "");
  const body = (
    <>
      <Box className="flex items-center gap-2">
        <Favicon host={host} />
        <Text className="truncate text-xs text-ink-faint">{host ?? url}</Text>
      </Box>
      <Heading className="line-clamp-2 text-sm font-medium text-ink">
        {title || host || url}
      </Heading>
      {content && (
        <Paragraph className="line-clamp-2 text-xs text-ink-muted">
          {content}
        </Paragraph>
      )}
    </>
  );
  const layout = "flex w-full flex-col gap-1 rounded-2xl p-3";
  // An address that is not a web page is shown, never opened.
  if (!host) return <Box className={layout}>{body}</Box>;
  return (
    <ExternalLink
      href={url}
      className={`${layout} transition-colors hover:bg-tint`}
    >
      {body}
    </ExternalLink>
  );
}

/** Web pages in one panel: the site, the title and a line or two of what it says. */
export function LinkRows({ links }: Readonly<{ links: LinkRow[] }>) {
  return (
    <Box className={surfaceVariants({ size: "sm", className: "w-full" })}>
      {links.map((link) => (
        <Row key={link.url + link.title} link={link} />
      ))}
    </Box>
  );
}
