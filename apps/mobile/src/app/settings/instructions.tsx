import { ApiError } from "@gaia/shared/api/apiError";
import {
  GLOBAL_INSTRUCTIONS_SCOPE,
  INSTRUCTIONS_CONFLICT_CODE,
  MAX_INSTRUCTIONS_CHARS,
} from "@gaia/shared/constants/instructions";
import { useInstructionsDraft } from "@gaia/shared/settings";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { View } from "react-native";
import { toast } from "sonner-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Field } from "@/components/card-kit/field";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import {
  instructionsApi,
  instructionsQuery,
} from "@/features/settings/settings-api";

const QUERY = instructionsQuery(GLOBAL_INSTRUCTIONS_SCOPE);

function conflictRevision(error: unknown): number | null {
  if (!(error instanceof ApiError) || error.code !== INSTRUCTIONS_CONFLICT_CODE)
    return null;
  const revision = error.envelope?.current_revision;
  return typeof revision === "number" ? revision : null;
}

export default function InstructionsRoute() {
  const cache = useQueryClient();
  const query = useQuery(QUERY);
  const { mutateAsync, isPending } = useMutation({
    mutationFn: (body: Parameters<typeof instructionsApi.update>[1]) =>
      instructionsApi.update(GLOBAL_INSTRUCTIONS_SCOPE, body),
    onSuccess: (saved) => cache.setQueryData(QUERY.queryKey, saved),
  });
  const editor = useInstructionsDraft({
    saved: query.data,
    update: mutateAsync,
    reload: () => cache.fetchQuery(QUERY),
    conflictRevisionOf: conflictRevision,
    onSaved: () => toast.success("Instructions saved"),
    onError: (_error, fallback) => toast.error(fallback),
  });

  const renderEditor = () => {
    if (query.isError)
      return <SettingsError onRetry={() => void query.refetch()} />;
    if (!query.data) return <SettingsSkeleton rows={3} />;
    return (
      <>
        <Field
          label="Included in every conversation"
          value={editor.draft}
          onChange={(text) =>
            editor.setDraft(text.slice(0, MAX_INSTRUCTIONS_CHARS))
          }
          placeholder="Keep replies short. Call me Sam. Never book meetings before 10."
          isMultiline
        />
        {editor.hasConflict ? (
          <SettingsGroup>
            <View className="gap-3 p-4">
              <Text className="text-sm text-ink-body">
                These changed somewhere else while you were editing.
              </Text>
              <View className="flex-row gap-2">
                <Button
                  size="sm"
                  variant="secondary"
                  onPress={() => void editor.loadLatest()}
                >
                  <Text>Use the newer one</Text>
                </Button>
                <Button size="sm" onPress={() => void editor.keepMine()}>
                  <Text>Keep mine</Text>
                </Button>
              </View>
            </View>
          </SettingsGroup>
        ) : (
          <Button
            isDisabled={!editor.isDirty}
            isPending={isPending}
            onPress={() => void editor.save()}
          >
            <Text>Save</Text>
          </Button>
        )}
      </>
    );
  };

  return (
    <SettingsScreen title="Custom instructions">
      {renderEditor()}
    </SettingsScreen>
  );
}
