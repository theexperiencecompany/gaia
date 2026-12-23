import type { TaskTemplateResponse } from "@shared/api/generated";
import { fitDescription, fitTitle } from "@/lib/seo";

/** When a copy runs, by what starts it. */
const TRIGGER_SENTENCES: Record<
  NonNullable<TaskTemplateResponse["trigger"]>["kind"],
  string
> = {
  at: "Runs once, when you say.",
  schedule: "Runs on a schedule.",
  event: "Runs on its own when a connected app sends a new event.",
  webhook: "Runs when another service calls it.",
  watch: "Runs when something GAIA keeps an eye on changes.",
  task: "Runs after another of your tasks.",
};

/** Searchers prefix "ai" ("ai rent reminder", "ai assignment tracker"); titles that already say AI keep theirs. */
function withAiLead(title: string): string {
  return /\bAI\b/.test(title) ? title : `AI ${title}`;
}

/** Title for /use-cases/[slug]: the task as searched, then the apps it runs on. */
export function generateUseCaseTitle(
  template: Pick<TaskTemplateResponse, "title" | "apps">,
): string {
  const lead = withAiLead(template.title);
  const [first, second] = template.apps.map((app) => app.name);
  const workflowSuffixes = /\bworkflow\b/i.test(template.title)
    ? []
    : [`${lead}: Automated Workflow`, `${lead} Workflow`];
  return fitTitle([
    ...(first && second ? [`${lead} with ${first} and ${second}`] : []),
    ...(first ? [`${lead} with ${first}`] : []),
    ...workflowSuffixes,
    lead,
  ]);
}

const NAMES = new Intl.ListFormat("en");

/** Description for /use-cases/[slug]: what it does, which apps it uses, and when it runs. */
export function generateUseCaseDescription(
  template: Pick<TaskTemplateResponse, "summary" | "apps" | "trigger">,
): string {
  const apps = NAMES.format(template.apps.map((app) => app.name));
  return fitDescription([
    template.summary,
    apps ? `A GAIA workflow using ${apps}.` : "",
    template.trigger
      ? TRIGGER_SENTENCES[template.trigger.kind]
      : "Run it whenever you need it.",
    "Add it to your GAIA from this page.",
  ]);
}
