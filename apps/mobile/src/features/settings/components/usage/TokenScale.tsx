import { tokenComparisons } from "@gaia/shared/settings";
import { useEffect, useState } from "react";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { ShuffleIcon } from "@/components/icons";

const SHOWN_MS = 6000;

/** An eight-digit number as something a person can picture, a new one every few seconds. */
export function TokenScale({ tokens }: { tokens: number }) {
  const lines = tokenComparisons(tokens);
  const [index, setIndex] = useState(0);
  const hasMore = lines.length > 1;

  useEffect(() => {
    if (!hasMore) return;
    const timer = setTimeout(() => setIndex((now) => now + 1), SHOWN_MS);
    return () => clearTimeout(timer);
  }, [hasMore, index]);

  if (lines.length === 0) return null;
  return (
    <View className="min-h-11 flex-row items-center gap-2">
      <Text className="flex-1 text-sm text-ink-muted">
        {`That's about ${lines[index % lines.length]}.`}
      </Text>
      {hasMore ? (
        <Button
          isIconOnly
          size="sm"
          shape="pill"
          variant="ghost"
          aria-label="Show another comparison"
          onPress={() => setIndex((now) => now + 1)}
        >
          <ShuffleIcon className="size-4 text-ink-muted" />
        </Button>
      ) : null}
    </View>
  );
}
