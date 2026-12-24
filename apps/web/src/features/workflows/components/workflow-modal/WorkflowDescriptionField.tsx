import { Tooltip } from "@heroui/react";
import { SparklesIcon } from "@icons";
import type {
  PromptTriggerHint,
  SuggestedTrigger,
} from "@shared/api/generated";
import { useMemo, useState } from "react";
import {
  type Control,
  Controller,
  type FieldErrors,
  type UseFormSetValue,
  useWatch,
} from "react-hook-form";
import { TextMorph } from "torph/react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { LazyMentionEditor } from "@/features/integrations/components/LazyMentionEditor";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { getUserHomeTimezone } from "@/lib/timezone";
import { toast } from "@/lib/toast";
import { workflowApi } from "../../api/workflowApi";
import type { WorkflowFormData } from "../../schemas/workflowFormSchema";
import { mentionableIntegrations } from "../../utils/integrationMentions";
import WorkflowSection from "./WorkflowSection";

/** The trigger facts the prompt generator can use; the draft carries more. */
const toPromptTriggerHint = (
  draft: WorkflowFormData["trigger_config"] | undefined,
): PromptTriggerHint | undefined =>
  draft
    ? {
        type: draft.type,
        cron_expression:
          typeof draft.cron_expression === "string"
            ? draft.cron_expression
            : undefined,
        trigger_name: draft.trigger_data?.trigger_name,
      }
    : undefined;

/** Set the form's trigger tab and config from the trigger the generator suggests. */
const fillTrigger = (
  setValue: UseFormSetValue<WorkflowFormData>,
  suggested: SuggestedTrigger,
) => {
  const { type, cron_expression, trigger_name } = suggested;

  if (type === "schedule") {
    setValue("activeTab", "schedule");
    setValue("trigger_config", {
      type: "schedule",
      enabled: true,
      cron_expression: cron_expression || "0 9 * * *",
      timezone: getUserHomeTimezone(),
    });
  } else if (type === "manual") {
    setValue("activeTab", "manual");
    setValue("trigger_config", { type: "manual", enabled: true });
  } else if (type === "integration" && trigger_name) {
    setValue("activeTab", "trigger");
    setValue("selectedTrigger", trigger_name);
    setValue("trigger_config", {
      type: "integration",
      enabled: true,
      trigger_name,
      trigger_data: { trigger_name },
    });
  }
};

interface WorkflowDescriptionFieldProps {
  control: Control<WorkflowFormData>;
  errors: FieldErrors<WorkflowFormData>;
  setValue?: UseFormSetValue<WorkflowFormData>;
  isPreview?: boolean;
  selectedIntegrationSlugs: string[];
}

export default function WorkflowDescriptionField({
  control,
  errors,
  setValue,
  isPreview = false,
  selectedIntegrationSlugs,
}: Readonly<WorkflowDescriptionFieldProps>) {
  const [isGenerating, setIsGenerating] = useState(false);

  const { integrations } = useIntegrations();
  // Only integrations the user can actually use are mentionable.
  const mentionable = useMemo(
    () => mentionableIntegrations(integrations),
    [integrations],
  );
  const toolNames = useMemo(
    () => mentionable.map((i) => i.name),
    [mentionable],
  );
  const integrationByName = useMemo(
    () => new Map(mentionable.map((i) => [i.name, i])),
    [mentionable],
  );
  const renderMentionIcon = (name: string) => {
    const integ = integrationByName.get(name);
    if (!integ) return null;
    return (
      <IntegrationIcon
        integrationId={integ.id}
        iconUrl={integ.iconUrl}
        size={14}
      />
    );
  };

  const [title, description, triggerConfig, currentPrompt] = useWatch({
    control,
    name: ["title", "description", "trigger_config", "prompt"],
  });

  const hasExistingPrompt = !!currentPrompt?.trim();

  // Generation needs something to work from — a title, a description, or an
  // existing prompt to improve. With a blank form there's nothing to generate.
  const canGenerate = !!(
    title?.trim() ||
    description?.trim() ||
    currentPrompt?.trim()
  );

  const handleGenerate = async () => {
    if (isGenerating || !setValue || !canGenerate) return;
    setIsGenerating(true);
    try {
      const result = await workflowApi.generatePrompt({
        title: title?.trim() || undefined,
        description: description ?? undefined,
        trigger_config: toPromptTriggerHint(triggerConfig),
        existing_prompt: hasExistingPrompt ? currentPrompt : undefined,
        integration_ids:
          selectedIntegrationSlugs.length > 0
            ? selectedIntegrationSlugs
            : undefined,
      });
      setValue("prompt", result.prompt, { shouldDirty: true });

      // A chat app the description named is a delivery setting, not instructions.
      if (result.delivery_channel) {
        setValue("delivery", "now", { shouldDirty: true });
        setValue("delivery_channel", result.delivery_channel, {
          shouldDirty: true,
        });
      }

      if (result.suggested_trigger) {
        fillTrigger(setValue, result.suggested_trigger);
      }
    } catch {
      toast.error("Failed to generate instructions");
    } finally {
      setIsGenerating(false);
    }
  };

  const generateButton = isPreview ? undefined : (
    <Tooltip isDisabled={canGenerate}>
      <Tooltip.Trigger>
        {/* span wrapper keeps the tooltip hoverable while the button is disabled */}
        <span className="inline-flex">
          <GaiaButton
            size="sm"
            variant="ghost"
            tone="accent"
            inset="tight"
            className="h-7 text-xs"
            isPending={isGenerating}
            isDisabled={isGenerating || !canGenerate}
            onPress={handleGenerate}
          >
            {!isGenerating && <SparklesIcon className="h-4 w-4" />}
            <TextMorph duration={300}>
              {hasExistingPrompt ? "Improve with AI" : "Generate with AI"}
            </TextMorph>
          </GaiaButton>
        </span>
      </Tooltip.Trigger>
      <Tooltip.Content placement="top">
        Add a title, description, or instructions first
      </Tooltip.Content>
    </Tooltip>
  );

  return (
    <WorkflowSection label="Instructions" action={generateButton}>
      <Controller
        name="prompt"
        control={control}
        render={({ field }) => (
          <>
            <LazyMentionEditor
              value={field.value ?? ""}
              onChange={field.onChange}
              toolNames={toolNames}
              renderMentionIcon={renderMentionIcon}
              mentionRadius="sm"
              mentionRemovable={false}
              readOnly={isPreview}
              placeholder="E.g.: Every morning, check my unread emails for action items, review my calendar, then send me a 3-bullet briefing via Slack"
              // Match the HeroUI flat Textarea this replaced: same surface
              // (default-100), radius, padding and line height.
              className={`relative rounded-xl transition-colors ${
                errors.prompt
                  ? "bg-danger-50"
                  : "bg-zinc-800 hover:bg-zinc-700 focus-within:bg-zinc-800"
              }`}
              textClassName="px-3 py-2 text-sm leading-relaxed"
              surfaceClassName="min-h-24 max-h-72"
            />
            {errors.prompt?.message && (
              <p className="mt-1.5 px-1 text-xs text-danger">
                {errors.prompt.message}
              </p>
            )}
          </>
        )}
      />
    </WorkflowSection>
  );
}
