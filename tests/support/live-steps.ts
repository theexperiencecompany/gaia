import type { FinishedRun, Reporter } from "e2e";

type ReportStep =
  FinishedRun["report"]["run"]["results"][number]["attempts"][number]["steps"][number];

/** An `agent.act` that paid for model calls because no committed recording finished it. */
interface LiveStep {
  file: string;
  line: number;
  label: string;
  modelCalls: number;
  why: string;
}

function toLiveStep(step: ReportStep, testFile: string): LiveStep | null {
  const modelCalls = step.metrics?.modelCalls ?? 0;
  if (step.api !== "agent.act" || modelCalls === 0) return null;
  return {
    file: step.source?.file ?? testFile,
    line: step.source?.line ?? 1,
    label: step.label,
    modelCalls,
    why: step.cache?.reason ?? "no recording",
  };
}

function liveSteps(run: FinishedRun): LiveStep[] {
  return run.report.run.results.flatMap((result) =>
    result.attempts.flatMap((attempt) =>
      attempt.steps.flatMap((step) => toLiveStep(step, result.file) ?? []),
    ),
  );
}

/**
 * Names every agent step that ran on the model instead of its replay, so a
 * UI change that was never re-recorded shows up as a cost on the PR. On
 * GitHub Actions each one is a warning annotation at the step's test line.
 */
export function liveStepWarnings(): Reporter {
  return {
    name: "live-steps",
    onRunFinished: async (run) => {
      const steps = liveSteps(run);
      if (steps.length === 0) return;
      const calls = steps.reduce((total, step) => total + step.modelCalls, 0);
      return [
        {
          label: "Live agent steps",
          text: `${steps.length} ran on the model (${calls} calls); re-record them locally and commit .e2e/cache`,
        },
      ];
    },
    onSummary: (_rows, run) => {
      if (process.env.GITHUB_ACTIONS !== "true") return;
      for (const step of liveSteps(run)) {
        process.stdout.write(
          `::warning file=${step.file},line=${step.line},title=e2e step ran live::` +
            `"${step.label}" made ${step.modelCalls} model calls (${step.why}). ` +
            "Run this test locally and commit the re-recorded .e2e/cache.\n",
        );
      }
    },
  };
}
