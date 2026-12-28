import { toast } from "@/lib/toast";
import { sanitizeRedirectUrl } from "@/lib/url-safety";

/** Follow an address someone else wrote; one that is not safe to open is refused with a toast. */
export function openUrl(url: string, { newTab }: { newTab: boolean }): void {
  const safeUrl = sanitizeRedirectUrl(url);
  if (!safeUrl) toast.error("This link can't be opened");
  else if (newTab) window.open(safeUrl, "_blank", "noopener,noreferrer");
  else window.location.href = safeUrl;
}
