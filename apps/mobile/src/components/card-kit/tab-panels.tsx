import { type ReactNode, useState } from "react";
import { ScrollView } from "react-native";
import { haptics } from "@/ui/haptics";
import { Box } from "./elements";
import { Press } from "./press";

interface TabPanelsProps {
  "aria-label": string;
  tabs: { id: string; label: string; icon?: ReactNode; content: ReactNode }[];
}

export function TabPanels({ "aria-label": label, tabs }: TabPanelsProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = tabs.find((tab) => tab.id === selectedId) ?? tabs[0];
  return (
    <Box className="gap-3">
      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        accessibilityRole="tablist"
        accessibilityLabel={label}
      >
        {tabs.map((tab) => (
          <Press
            key={tab.id}
            onPress={() => {
              haptics.selection();
              setSelectedId(tab.id);
            }}
            className={`flex items-center gap-2 rounded-xl px-3 py-1.5 text-sm font-medium ${tab === selected ? "bg-accent text-accent-foreground" : "text-ink-muted"}`}
          >
            {tab.icon}
            {tab.label}
          </Press>
        ))}
      </ScrollView>
      {selected?.content}
    </Box>
  );
}
