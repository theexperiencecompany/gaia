import { useRef } from "react";
import { StyleSheet, View } from "react-native";
import { Cancel01Icon, Search01Icon } from "@/components/icons";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { SearchField, type TextInputRef } from "@/ui/SearchField";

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
  const input = useRef<TextInputRef>(null);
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
        <SearchField
          inputRef={input}
          autoFocus
          testID="sidebar-search-input"
          label="Search chats"
          value={query}
          onChange={onChange}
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
  field: { flex: 1 },
});
