import { getToolDisplayName, normalizeCategoryName } from "@gaia/shared/icons";
import { SymbolView } from "expo-symbols";
import { useMemo, useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { getToolCategoryIcon } from "@/features/chat/utils/tool-icons";
import { colors, fonts, radii } from "@/ui/theme";

type StepData = Record<string, unknown>;

type DisplayStep =
  | { kind: "reasoning"; key: string; text: string }
  | {
      kind: "tool";
      key: string;
      label: string;
      category: string;
      iconUrl: string | null;
      running: boolean;
    }
  | {
      kind: "subagent";
      key: string;
      label: string;
      detail: string | null;
      running: boolean;
    };

export interface TimelineStepsProps {
  steps: readonly {
    key: string;
    kind: string;
    data: unknown;
  }[];
  isStreaming: boolean;
}

function asRecord(value: unknown): StepData {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as StepData)
    : {};
}

function str(value: unknown): string | null {
  return typeof value === "string" && value.trim().length > 0
    ? value.trim()
    : null;
}

function truncate(text: string, max = 96): string {
  const compact = text.replace(/\s+/g, " ").trim();
  return compact.length <= max ? compact : `${compact.slice(0, max - 1)}…`;
}

function toDisplayStep(
  step: TimelineStepsProps["steps"][number],
  index: number,
  isStreaming: boolean,
): DisplayStep {
  const key = step.key || `step-${index}`;
  const data = asRecord(step.data);
  if (step.kind === "subagent") {
    const nested = Array.isArray(data.tool_calls) ? data.tool_calls.length : 0;
    const detail =
      str(data.handoff_input) ??
      str(data.task) ??
      str(data.message) ??
      (nested > 0 ? `${nested} tool ${nested === 1 ? "call" : "calls"}` : null);
    const done = "handoff_output" in data || "output" in data;
    return {
      kind: "subagent",
      key,
      label: str(data.subagent_name) ?? "Subagent",
      detail: detail ? truncate(detail) : null,
      running: isStreaming && !done,
    };
  }
  const reasoning = str(data.reasoning);
  const toolName = str(data.tool_name);
  if (reasoning && (!toolName || toolName === "reasoning")) {
    return { kind: "reasoning", key, text: truncate(reasoning, 140) };
  }
  const label =
    str(data.message) ??
    (toolName ? getToolDisplayName(toolName) : "Running a tool");
  const category = normalizeCategoryName(
    str(data.tool_category) ?? toolName ?? "general",
  );
  const hasOutput = data.output !== undefined && data.output !== null;
  return {
    kind: "tool",
    key,
    label,
    category,
    iconUrl: str(data.icon_url),
    running: isStreaming && !hasOutput,
  };
}

/** Compact, collapsible tool activity thread ("Used 4 tools") shown above the reply text. */
export function TimelineSteps({ steps, isStreaming }: TimelineStepsProps) {
  const [expanded, setExpanded] = useState(false);
  const display = useMemo(
    () => steps.map((step, index) => toDisplayStep(step, index, isStreaming)),
    [steps, isStreaming],
  );

  if (display.length === 0) return null;

  const toolCount = display.filter((step) => step.kind === "tool").length;
  const subagentCount = display.length - toolCount;
  const totalTools =
    toolCount +
    display.reduce((sum, step) => {
      if (step.kind !== "subagent") return sum;
      return sum + 1;
    }, 0);
  const reasoningOnly = toolCount === 0 && subagentCount === 0;
  const headerLabel = reasoningOnly
    ? "Thought it through"
    : totalTools === 1
      ? "Used 1 tool"
      : `Used ${totalTools} tools`;

  const categories = [
    ...new Set(
      display.flatMap((step) =>
        step.kind === "tool" ? [step.category] : ["subagent"],
      ),
    ),
  ].slice(0, 4);
  const anyRunning = display.some(
    (step) => step.kind !== "reasoning" && step.running,
  );

  return (
    <View style={styles.wrap}>
      <Pressable
        testID="timeline-steps-toggle"
        accessibilityRole="button"
        accessibilityLabel={`${headerLabel}, ${expanded ? "collapse" : "expand"}`}
        onPress={() => setExpanded((value) => !value)}
        style={({ pressed }) => [styles.header, pressed && { opacity: 0.75 }]}
      >
        <View style={styles.iconStack}>
          {categories.map((category, index) => (
            <View
              key={category}
              style={[
                styles.iconBubble,
                index > 0 ? { marginLeft: -7 } : null,
                { zIndex: categories.length - index },
              ]}
            >
              {category === "subagent" ? (
                <View style={styles.subagentBubble}>
                  <SymbolView
                    name="sparkles"
                    size={10}
                    tintColor={colors.textSecondary}
                  />
                </View>
              ) : (
                <View style={styles.categoryIcon}>
                  {getToolCategoryIcon(category, {
                    size: 11,
                    showBackground: true,
                  })}
                </View>
              )}
            </View>
          ))}
        </View>
        <Text style={styles.headerLabel}>{headerLabel}</Text>
        {anyRunning ? (
          <ActivityIndicator size="small" color={colors.textMuted} />
        ) : null}
        <SymbolView
          name={expanded ? "chevron.up" : "chevron.down"}
          size={11}
          tintColor={colors.textMuted}
          weight="semibold"
        />
      </Pressable>

      {expanded ? (
        <View style={styles.list}>
          {display.map((step) => {
            if (step.kind === "reasoning") {
              return (
                <View key={step.key} style={styles.row}>
                  <View style={styles.rowIcon}>
                    <SymbolView
                      name="brain"
                      size={13}
                      tintColor={colors.textMuted}
                    />
                  </View>
                  <Text style={styles.reasoningText}>{step.text}</Text>
                </View>
              );
            }
            if (step.kind === "subagent") {
              return (
                <View key={step.key} style={styles.row}>
                  <View style={styles.rowIcon}>
                    <SymbolView
                      name="sparkles"
                      size={13}
                      tintColor={colors.accent}
                    />
                  </View>
                  <View style={styles.rowCopy}>
                    <Text style={styles.rowLabel} numberOfLines={1}>
                      {step.label}
                    </Text>
                    {step.detail ? (
                      <Text style={styles.rowDetail} numberOfLines={1}>
                        {step.detail}
                      </Text>
                    ) : null}
                  </View>
                  {step.running ? (
                    <ActivityIndicator size="small" color={colors.textMuted} />
                  ) : (
                    <SymbolView
                      name="checkmark"
                      size={12}
                      tintColor={colors.success}
                      weight="semibold"
                    />
                  )}
                </View>
              );
            }
            return (
              <View key={step.key} style={styles.row}>
                <View style={styles.rowIcon}>
                  {getToolCategoryIcon(
                    step.category,
                    { size: 13, showBackground: false },
                    step.iconUrl,
                  ) ?? (
                    <SymbolView
                      name="wrench.and.screwdriver"
                      size={12}
                      tintColor={colors.textSecondary}
                    />
                  )}
                </View>
                <Text style={styles.rowLabel} numberOfLines={1}>
                  {step.label}
                </Text>
                {step.running ? (
                  <ActivityIndicator size="small" color={colors.textMuted} />
                ) : (
                  <SymbolView
                    name="checkmark"
                    size={12}
                    tintColor={colors.textMuted}
                    weight="semibold"
                  />
                )}
              </View>
            );
          })}
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: {
    paddingHorizontal: 16,
    marginBottom: 8,
  },
  header: {
    flexDirection: "row",
    alignItems: "center",
    alignSelf: "flex-start",
    gap: 8,
    paddingVertical: 6,
    paddingLeft: 4,
    paddingRight: 10,
    borderRadius: radii.pill,
  },
  iconStack: { flexDirection: "row", alignItems: "center" },
  iconBubble: {
    width: 22,
    height: 22,
    borderRadius: 11,
    backgroundColor: "rgba(255,255,255,0.07)",
    alignItems: "center",
    justifyContent: "center",
  },
  categoryIcon: { alignItems: "center", justifyContent: "center" },
  subagentBubble: { alignItems: "center", justifyContent: "center" },
  headerLabel: {
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 13.5,
  },
  list: {
    marginTop: 6,
    borderRadius: radii.md + 2,
    backgroundColor: "rgba(255,255,255,0.04)",
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.hairline,
    paddingVertical: 4,
    paddingHorizontal: 10,
    gap: 2,
  },
  row: {
    flexDirection: "row",
    alignItems: "center",
    gap: 9,
    paddingVertical: 6,
  },
  rowIcon: {
    width: 20,
    alignItems: "center",
    justifyContent: "center",
  },
  rowCopy: { flex: 1, gap: 1 },
  rowLabel: {
    flex: 1,
    color: "#d6dcea",
    fontFamily: fonts.regular,
    fontSize: 13.5,
  },
  rowDetail: {
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 12,
  },
  reasoningText: {
    flex: 1,
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontStyle: "italic",
    fontSize: 12.5,
    lineHeight: 18,
  },
});
