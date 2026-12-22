import { useRef } from "react";
import { StyleSheet, TextInput, View } from "react-native";
import { Cancel01Icon, Search01Icon } from "@/components/icons";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { colors, fonts } from "@/ui/theme";

interface ConversationSearchProps {
  /** Null while the search is closed. */
  query: string | null;
  onChange: (query: string | null) => void;
}

/** A round search button that opens into a field. */
export function ConversationSearch({
  query,
  onChange,
}: ConversationSearchProps) {
  const input = useRef<TextInput>(null);
  if (query === null)
    return (
      <GlassIconButton
        icon={Search01Icon}
        accessibilityLabel="Search chats"
        testID="sidebar-search-button"
        onPress={() => onChange("")}
      />
    );
  return (
    <View style={styles.open}>
      <View style={styles.field}>
        <Search01Icon size={18} color={colors.textMuted} />
        <TextInput
          ref={input}
          autoFocus
          testID="sidebar-search-input"
          accessibilityLabel="Search chats"
          value={query}
          onChangeText={onChange}
          placeholder="Search chats"
          placeholderTextColor={colors.textMuted}
          selectionColor={colors.accent}
          returnKeyType="search"
          autoCorrect={false}
          style={styles.input}
        />
      </View>
      <GlassIconButton
        icon={Cancel01Icon}
        iconSize={18}
        accessibilityLabel="Close search"
        onPress={() => {
          input.current?.blur();
          onChange(null);
        }}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  open: { flex: 1, flexDirection: "row", alignItems: "center", gap: 10 },
  field: {
    flex: 1,
    height: 44,
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    paddingHorizontal: 14,
    borderRadius: 22,
    backgroundColor: colors.surfaceStrong,
  },
  input: {
    flex: 1,
    height: 44,
    color: colors.text,
    fontFamily: fonts.regular,
    fontSize: 16,
  },
});
