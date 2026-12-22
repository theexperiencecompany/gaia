import { pickStarterPrompts } from "@gaia/shared/chat";
import { Image } from "expo-image";
import { useState } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { haptics } from "@/ui/haptics";
import { colors, fonts, radii } from "@/ui/theme";

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

/** Empty-state hero for a brand-new chat; suggestions come from the shared web/mobile pool. */
export function NewChatHero({
  onSuggestion,
}: {
  onSuggestion: (text: string) => void;
}) {
  const [suggestions] = useState(() =>
    pickStarterPrompts(undefined).map((prompt) => prompt.prompt),
  );

  return (
    <View style={styles.root} testID="new-chat-hero">
      <Image
        source={require("@/assets/icons/gaia-wordmark.png")}
        style={styles.wordmark}
        contentFit="contain"
        accessibilityLabel="GAIA"
      />
      <Text style={styles.greeting}>{greeting()}</Text>
      <Text style={styles.title}>What can I do for you today?</Text>
      <View style={styles.suggestions}>
        {suggestions.map((suggestion, index) => (
          <Pressable
            key={suggestion}
            testID={`suggestion-${index}`}
            accessibilityRole="button"
            accessibilityLabel={suggestion}
            onPress={() => {
              haptics.selection();
              onSuggestion(suggestion);
            }}
            style={({ pressed }) => [
              styles.suggestion,
              pressed && { opacity: 0.78 },
            ]}
          >
            <Text style={styles.suggestionText}>{suggestion}</Text>
          </Pressable>
        ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 28,
    paddingBottom: 24,
    gap: 8,
  },
  wordmark: {
    width: 232,
    height: 68,
    marginBottom: 14,
  },
  greeting: {
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 14.5,
    letterSpacing: 0.1,
  },
  title: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 25,
    lineHeight: 31,
    letterSpacing: -0.5,
    textAlign: "center",
  },
  suggestions: {
    flexDirection: "row",
    flexWrap: "wrap",
    justifyContent: "center",
    gap: 8,
    marginTop: 20,
  },
  suggestion: {
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderRadius: radii.pill,
    backgroundColor: "rgba(255,255,255,0.07)",
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.hairline,
  },
  suggestionText: {
    color: colors.text,
    fontFamily: fonts.medium,
    fontSize: 13.5,
  },
});
