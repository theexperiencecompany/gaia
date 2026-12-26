import type { MemoryEntry } from "@gaia/shared/api/generated";
import { useMemoryList } from "@gaia/shared/settings";
import { useState } from "react";
import { Alert, View } from "react-native";
import { toast } from "sonner-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Field, TextEntry } from "@/components/card-kit/field";
import { FormSheet } from "@/components/card-kit/sheet";
import { showActions } from "@/components/card-kit/show-actions";
import { GaiaNote } from "@/features/mascot/notes/GaiaNote";
import { NOTES, nothingCalled } from "@/features/mascot/notes/notes";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { memoryApi } from "@/features/settings/settings-api";

/** The memory being written: an existing one by id, or a new one. */
interface MemoryDraft {
  id: string | null;
  content: string;
}

export default function MemoriesRoute() {
  const list = useMemoryList(memoryApi);
  const [draft, setDraft] = useState<MemoryDraft | null>(null);

  const change = (request: Promise<unknown>, failure: string) =>
    request.then(list.refresh).catch(() => toast.error(failure));

  const save = () => {
    const content = draft?.content.trim();
    setDraft(null);
    if (!draft || !content) return;
    void change(
      draft.id
        ? memoryApi.update(draft.id, content)
        : memoryApi.create(content),
      "Couldn't save that memory",
    );
  };

  const confirmForget = ({ id, content }: MemoryEntry) =>
    Alert.alert("Forget this?", content, [
      { text: "Cancel", style: "cancel" },
      {
        text: "Forget",
        style: "destructive",
        onPress: () => {
          if (id)
            void change(memoryApi.forget(id), "Couldn't forget that memory");
        },
      },
    ]);

  const openMemory = (memory: MemoryEntry) =>
    showActions(
      [
        {
          id: "edit",
          label: "Edit",
          onPress: () => setDraft({ id: memory.id, content: memory.content }),
        },
        {
          id: "forget",
          label: "Forget",
          isDestructive: true,
          onPress: () => confirmForget(memory),
        },
      ],
      () => undefined,
    );

  const renderMemories = () => {
    if (list.loading) return <SettingsSkeleton rows={6} />;
    if (list.hasFailed) return <SettingsError onRetry={list.refresh} />;
    if (list.memories.length === 0)
      return (
        <GaiaNote
          testID="memories-empty"
          {...(list.isSearching
            ? nothingCalled(list.query, "Try fewer words.")
            : NOTES.noMemories)}
          action={
            list.isSearching
              ? {
                  label: "Show all memories",
                  onPress: () => list.setQuery(""),
                }
              : {
                  label: "Add a memory",
                  onPress: () => setDraft({ id: null, content: "" }),
                }
          }
        />
      );
    return (
      <SettingsGroup>
        {list.memories.map((memory) => (
          <SettingsRow
            key={memory.id ?? memory.content}
            label={memory.content}
            onPress={() => openMemory(memory)}
          />
        ))}
      </SettingsGroup>
    );
  };

  return (
    <SettingsScreen title="Memories">
      <View className="flex-row items-center gap-2">
        <TextEntry
          className="h-11 flex-1 rounded-2xl text-base"
          placeholder="Search memories"
          value={list.query}
          onChange={list.setQuery}
        />
        <Button
          className="h-11"
          onPress={() => setDraft({ id: null, content: "" })}
        >
          <Text>Add</Text>
        </Button>
      </View>
      {renderMemories()}
      {!list.isSearching && list.totalPages > 1 ? (
        <View className="flex-row items-center justify-between">
          <Button
            size="sm"
            variant="secondary"
            isDisabled={list.page === 1}
            onPress={() => list.setPage(list.page - 1)}
          >
            <Text>Newer</Text>
          </Button>
          <Text className="text-sm text-ink-muted">
            {`${list.page} of ${list.totalPages}`}
          </Text>
          <Button
            size="sm"
            variant="secondary"
            isDisabled={list.page === list.totalPages}
            onPress={() => list.setPage(list.page + 1)}
          >
            <Text>Older</Text>
          </Button>
        </View>
      ) : null}
      <FormSheet
        title={draft?.id ? "Edit memory" : "New memory"}
        saveLabel="Save"
        isOpen={draft !== null}
        onClose={() => setDraft(null)}
        onSave={save}
      >
        <Field
          label="What should GAIA remember?"
          value={draft?.content ?? ""}
          onChange={(content) =>
            setDraft((current) => current && { ...current, content })
          }
          placeholder="I'm allergic to peanuts"
          isMultiline
        />
      </FormSheet>
    </SettingsScreen>
  );
}
