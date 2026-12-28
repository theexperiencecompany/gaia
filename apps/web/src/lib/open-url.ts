import { toast } from "@/lib/toast";
import { sanitizeRedirectUrl } from "@/lib/url-safety";

/** The address when it is safe to open; otherwise null, and a toast says so. */
export function checkUrl(url: string): string | null {
  const safeUrl = sanitizeRedirectUrl(url);
  if (!safeUrl) toast.error("This link can't be opened");
  return safeUrl;
}

/** Follow an address someone else wrote; one that is not safe to open is refused with a toast. */
export function openUrl(url: string, { newTab }: { newTab: boolean }): void {
  const safeUrl = checkUrl(url);
  if (!safeUrl) return;
  if (newTab) window.open(safeUrl, "_blank", "noopener,noreferrer");
  else window.location.href = safeUrl;
}
