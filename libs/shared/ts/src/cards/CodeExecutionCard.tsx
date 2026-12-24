import {
  Accordion,
  accordionVariants,
  Box,
  Chip,
  CodeBlock,
  CopyButton,
  Spinner,
  Text,
} from "@card-kit";
import { SourceCodeCircleIcon } from "@icons";
import type { CodeData } from "../chat";
import { CodeCharts } from "./CodeCharts";
import { surfaceVariants } from "./surface";

const accordionStyles = accordionVariants({ density: "compact" });

const LANGUAGE_NAMES: Record<string, string> = {
  python: "Python",
  javascript: "JavaScript",
  typescript: "TypeScript",
  bash: "Shell",
};

function RunStatus({ status, output, error }: Readonly<CodeData>) {
  if (status === "executing") return <Spinner size="sm" />;
  const hasFailed = status === "error" || !!output?.error || !!error;
  if (!hasFailed && !output) return null;
  return (
    <Chip size="sm" variant="soft" color={hasFailed ? "danger" : "success"}>
      <Chip.Label>{hasFailed ? "Failed" : "Finished"}</Chip.Label>
    </Chip>
  );
}

/** What the run printed, in the order a terminal would: output, results, then errors. */
function Printed({ output, error }: Readonly<CodeData>) {
  const printed = [output?.stdout, ...(output?.results ?? [])]
    .filter(Boolean)
    .join("\n");
  const failures = [output?.stderr, output?.error ?? error]
    .filter(Boolean)
    .join("\n");
  if (!printed && !failures) return null;
  return (
    <Box
      className={surfaceVariants({
        tone: "inset",
        size: "sm",
        className: "flex items-start justify-between gap-2",
      })}
    >
      <Box className="min-w-0 flex-1 space-y-2 py-1 font-mono text-xs leading-relaxed">
        {printed ? (
          <Text className="block whitespace-pre-wrap text-ink">{printed}</Text>
        ) : null}
        {failures ? (
          <Text className="block whitespace-pre-wrap text-danger">
            {failures}
          </Text>
        ) : null}
      </Box>
      <CopyButton
        textToCopy={[printed, failures].filter(Boolean).join("\n")}
        variant="ghost"
      />
    </Box>
  );
}

/** A run of code: how it ended, what it printed and drew, and the code itself one press away. */
export function CodeExecutionCard({
  code_data,
}: Readonly<{ code_data: CodeData }>) {
  const { code, language, charts } = code_data;
  return (
    <Box
      className={surfaceVariants({ className: "w-full max-w-xl space-y-3" })}
    >
      <Box className="flex items-center justify-between gap-2">
        <Box className="flex items-center gap-2">
          <SourceCodeCircleIcon
            width={20}
            height={20}
            className="text-ink-muted"
          />
          <Text className="text-sm font-medium text-ink">
            {LANGUAGE_NAMES[language.toLowerCase()] ?? language} code
          </Text>
        </Box>
        <RunStatus {...code_data} />
      </Box>
      <Printed {...code_data} />
      {charts && charts.length > 0 ? <CodeCharts charts={charts} /> : null}
      <Accordion>
        <Accordion.Item id="code">
          <Accordion.Heading>
            <Accordion.Trigger className={accordionStyles.trigger()}>
              <Text className="text-sm font-normal text-ink-muted">
                View code
              </Text>
              <Accordion.Indicator className={accordionStyles.indicator()} />
            </Accordion.Trigger>
          </Accordion.Heading>
          <Accordion.Panel>
            <Box className="w-full overflow-hidden rounded-2xl">
              <CodeBlock code={code} language={language} />
            </Box>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Box>
  );
}
