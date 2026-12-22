import { Box, CopyButton, Spinner, Text } from "@card-kit";
import {
  Cancel01Icon,
  CheckmarkCircle02Icon,
  SourceCodeCircleIcon,
} from "@icons";
import type { CodeData } from "../chat";

type CodeExecutionOutputProps = Pick<
  CodeData,
  "output" | "status" | "language"
>;

/** What the run came to, as its header names it. */
function outcome({ status, output }: CodeExecutionOutputProps) {
  if (status === "executing")
    return { label: "Running", icon: <Spinner size="sm" /> };
  if (status === "error" || output?.error)
    return {
      label: "Failed",
      icon: <Cancel01Icon className="h-3 w-3 text-red-400" />,
    };
  if (status === "completed" && output)
    return {
      label: "Success",
      icon: <CheckmarkCircle02Icon className="h-3 w-3 text-green-400" />,
    };
  return {
    label: "Output",
    icon: <SourceCodeCircleIcon className="h-3 w-3 text-gray-400" />,
  };
}

function Printed({ text, className }: { text: string; className: string }) {
  return (
    <Box className={`bg-black p-3 font-mono text-sm ${className}`}>
      <Text className="whitespace-pre-wrap">{text}</Text>
    </Box>
  );
}

function OutputBody({ output, status, language }: CodeExecutionOutputProps) {
  if (!output) {
    return (
      <Box className="py-4 text-center text-sm text-gray-500">
        {status === "executing"
          ? `Executing ${language} code...`
          : "Ready to execute"}
      </Box>
    );
  }
  const { stdout, stderr, results, error } = output;
  const isEmpty = !stdout && !stderr && !results?.length && !error;
  const isClean = !stderr && !error;
  return (
    <Box className="space-y-3">
      {stdout ? <Printed text={stdout} className="text-green-400" /> : null}
      {results?.length ? (
        <Printed text={results.join("\n")} className="text-blue-400" />
      ) : null}
      {stderr ? <Printed text={stderr} className="text-red-400" /> : null}
      {error ? (
        <Box className="space-y-2">
          <Text className="block text-xs font-medium text-gray-500">
            EXECUTION ERROR
          </Text>
          <Printed text={error} className="text-red-400" />
        </Box>
      ) : null}
      <Box className="flex items-center justify-between pb-3 text-xs text-gray-500">
        <Text>Status: {status || "unknown"}</Text>
        <Text className={isClean ? "text-green-400" : "text-red-400"}>
          {isClean ? "Success" : "Failed"}
        </Text>
      </Box>
      {isEmpty ? (
        <Box className="py-4 text-center text-sm text-gray-500">
          No output produced
        </Box>
      ) : null}
    </Box>
  );
}

export function CodeExecutionOutput(props: CodeExecutionOutputProps) {
  const { output } = props;
  const { label, icon } = outcome(props);
  const copyable = [output?.stdout, output?.stderr, ...(output?.results ?? [])]
    .filter(Boolean)
    .join("\n");
  return (
    <Box className="w-full overflow-hidden rounded-2xl bg-zinc-800">
      <Box className="flex items-center justify-between bg-zinc-900 px-4 py-2">
        <Box className="flex items-center gap-2">
          {icon}
          <Text className="text-sm font-medium text-gray-200">{label}</Text>
        </Box>
        {copyable ? <CopyButton textToCopy={copyable} variant="ghost" /> : null}
      </Box>
      <Box className="bg-zinc-900 p-3 pt-0">
        <OutputBody {...props} />
      </Box>
    </Box>
  );
}
