import { Component } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { it } from "@effect/vitest";
import { Effect } from "effect";
import { WorkflowsMessage } from "../src/pages/workflows/messages";
import {
  RefreshWorkflow,
  type WorkflowDetail,
  WorkflowDetailPageNoDeps,
  WorkflowNotFound,
} from "../src/pages/workflows/WorkflowDetailPage";
import { ApiError } from "../src/services/Api";

const workflow: WorkflowDetail = {
  id: "wf_morning",
  title: "Morning briefing",
  description: "Summarize my inbox every morning.",
  prompt: "Read unread email, check the calendar, then send a briefing.",
  steps: [
    {
      id: "step_1",
      title: "Read inbox",
      category: "gmail",
      description: "Find the new email that needs an answer.",
    },
    {
      id: "step_2",
      title: "Send the briefing",
      category: "slack",
      description: "Post the three-bullet summary to Slack.",
    },
  ],
  icon: "ZapIcon",
  icon_color: "#72a3fe",
  trigger_config: { type: "schedule", cron_expression: "0 9 * * *" },
  activated: true,
  total_executions: 3,
  is_system_workflow: false,
  is_public: false,
  missing_integrations: null,
  creator: null,
};

it.effect(
  "a workflow renders its header, trigger, instructions and steps",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(WorkflowDetailPageNoDeps, {
        id: workflow.id,
      });
      scene.given({}, { workflow });

      scene.expect(Locator.text("Morning briefing")).toExist();
      scene.expect(Locator.text("Summarize my inbox every morning.")).toExist();
      scene.expect(Locator.text("Active")).toExist();
      scene.expect(Locator.text("When should this run?")).toExist();
      // The card title-cases the schedule description word by word.
      scene.expect(Locator.text("Daily At 9:00 Am")).toExist();
      scene.expect(Locator.text("Instructions")).toExist();
      scene
        .expect(
          Locator.text(
            "Read unread email, check the calendar, then send a briefing.",
          ),
        )
        .toExist();
      scene.expect(Locator.text("Steps")).toExist();
      scene.expect(Locator.text("Read inbox")).toExist();
      scene
        .expect(Locator.text("Find the new email that needs an answer."))
        .toExist();
      scene.expect(Locator.text("Send the briefing")).toExist();
      scene.expect(Locator.text("Gmail")).toExist();
      scene.expect(Locator.text("Slack")).toExist();
    }),
);

it.effect("the Edit action links to the React edit modal", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(WorkflowDetailPageNoDeps, {
      id: workflow.id,
    });
    scene.given({}, { workflow });

    scene
      .expect(HtmlLocator.role("button", { name: "Edit workflow" }))
      .toHaveAttribute("href", `/workflows?id=${workflow.id}`);
  }),
);

it.effect("a paused workflow with missing integrations says Needs setup", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(WorkflowDetailPageNoDeps, {
      id: "wf_manual",
    });
    scene.given(
      {},
      {
        workflow: {
          ...workflow,
          id: "wf_manual",
          trigger_config: { type: "manual" },
          activated: false,
          missing_integrations: [{ id: "notion", name: "Notion" }],
        },
      },
    );

    scene.expect(Locator.text("Needs setup")).toExist();
    scene.expect(Locator.text("Paused")).toBeAbsent();
    scene.expect(Locator.text("Manual")).toExist();
  }),
);

it.effect("a 404 renders the not-found state, not a retry", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(WorkflowDetailPageNoDeps, {
      id: "wf_missing",
    });
    scene.given({}, {});

    scene.loadFailed("workflow", new WorkflowNotFound({ id: "wf_missing" }));

    scene.expect(Locator.text("Workflow not found")).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: /Back to workflows/ }))
      .toHaveAttribute("href", "/workflows");
    scene
      .expect(HtmlLocator.role("button", { name: "Try Again" }))
      .toBeAbsent();
  }),
);

it.effect("the retry message issues RefreshWorkflow", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(WorkflowDetailPageNoDeps, {
      id: workflow.id,
    });
    story.given({}, { workflow });

    story.send(WorkflowsMessage.PressedTryAgain());
    story.expectExact(RefreshWorkflow.make());
    story.resolve(RefreshWorkflow, Component.noop);
  }),
);

it.effect("a load failure offers Try Again and refetches", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(WorkflowDetailPageNoDeps, {
      id: workflow.id,
    });
    scene.given({}, {});
    scene.loadFailed(
      "workflow",
      new ApiError({ status: 500, message: "boom" }),
    );

    scene.expect(Locator.text("Failed to load workflow")).toExist();
    scene.click(HtmlLocator.role("button", { name: "Try Again" }));
    scene.expectExact(RefreshWorkflow.make());
    scene.resolve(RefreshWorkflow, Component.noop);
  }),
);
