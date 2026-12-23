import { pickStarterPrompts } from "@gaia/shared/chat";
import { getSimpleTimeGreeting } from "@gaia/shared/utils";
import { Image } from "expo-image";
import { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { useSessionStore } from "@/lib/session";
import { haptics } from "@/ui/haptics";
import { fonts, radii, themedStyles } from "@/ui/theme";

interface NewChatHeroProps {
  onSuggestion: (text: string) => void;
}

/** An empty chat: a greeting and a few things to ask for. */
export function NewChatHero({ onSuggestion }: NewChatHeroProps) {
  const styles = useStyles();
  const name = useSessionStore((state) => state.session?.user.name);
  const [suggestions] = useState(() =>
    pickStarterPrompts(undefined).map(({ prompt }) => prompt),
  );
  const firstName = name?.trim().split(/\s+/)[0];

  return (
    <View style={styles.root} testID="new-chat-hero">
      <Image
        source={require("@/assets/icons/gaialogo-mark.png")}
        style={styles.mark}
        contentFit="contain"
        accessibilityLabel="GAIA"
      />
      <Text style={styles.greeting}>
        {getSimpleTimeGreeting()}
        {firstName ? `, ${firstName}` : ""}
      </Text>
      <View style={styles.suggestions}>
        {suggestions.map((suggestion, index) => (
          <Pressable
            key={suggestion}
            testID={`suggestion-${index}`}
            accessibilityRole="button"
            onPress={() => {
              haptics.selection();
              onSuggestion(suggestion);
            }}
            style={({ pressed }) => [
              styles.suggestion,
              pressed && { opacity: 0.7 },
            ]}
          >
            <Text style={styles.suggestionText}>{suggestion}</Text>
          </Pressable>
        ))}
      </View>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  root: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 24,
  },
  mark: { width: 36, height: 36 },
  greeting: {
    marginTop: 16,
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 24,
    letterSpacing: -0.4,
    textAlign: "center",
  },
  suggestions: { marginTop: 24, alignItems: "center", gap: 8 },
  suggestion: {
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderRadius: radii.pill,
    backgroundColor: colors.surface,
  },
  suggestionText: {
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 14,
  },
}));
