import type { URLResponse } from "@gaia/shared/api/generated";
import { useQuery } from "@tanstack/react-query";
import { Linking, Text as RNText } from "react-native";
import { api } from "@/lib/api";

const STALE_AFTER_MS = 5 * 60 * 1000;

/** An address inside a line of text, by its page's title once known. */
export function LinkPreview({ href }: { href: string }) {
  const { data } = useQuery({
    queryKey: ["url-metadata", href],
    queryFn: async () => {
      const { results } = await api.post<{
        results: Record<string, URLResponse | null>;
      }>("/fetch-url-metadata", { urls: [href] });
      return results[href] ?? null;
    },
    staleTime: STALE_AFTER_MS,
  });
  return (
    <RNText
      accessibilityRole="link"
      className="text-ink-strong underline decoration-ink-faint"
      onPress={() => void Linking.openURL(href)}
    >
      {data?.title?.trim() || href}
    </RNText>
  );
}
