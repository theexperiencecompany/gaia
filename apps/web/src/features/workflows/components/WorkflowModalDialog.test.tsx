// @vitest-environment jsdom
/** The editor opens before the trigger list has loaded, so the list's arrival must not touch what was typed. */
import type { DraftedWorkflow } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { WorkflowFormData } from "../schemas/workflowFormSchema";

let triggerSchemas: { slug: string; composio_slug: string }[] | undefined;

vi.mock("../triggers/hooks/useTriggerSchemas", () => ({
  useTriggerSchemas: () => ({ data: triggerSchemas }),
}));
vi.mock(
  "@/features/workflows/components/workflow-modal/useWorkflowModalActions",
  () => ({
    useWorkflowModalActions: () => ({
      clearCreationError: vi.fn(),
      missingIntegrations: [],
      selectedIntegrationSlugs: [],
      isCreating: false,
    }),
  }),
);
vi.mock(
  "@/features/workflows/components/workflow-modal/WorkflowModalFormView",
  () => ({
    default: ({
      formData,
      setValue,
    }: {
      formData: WorkflowFormData;
      setValue: (
        name: "title",
        value: string,
        options: { shouldDirty: boolean },
      ) => void;
    }) => (
      <>
        <input
          aria-label="Name"
          value={formData.title}
          onChange={(event) =>
            setValue("title", event.target.value, { shouldDirty: true })
          }
        />
        <output>{formData.selectedTrigger}</output>
      </>
    ),
  }),
);

const { default: WorkflowModalDialog } = await import("./WorkflowModalDialog");

const LOADED = [{ slug: "gmail_new_message", composio_slug: "GMAIL_NEW" }];

const DRAFT = {
  title: "Reply to billing",
  prompt: "Draft a reply",
  trigger_config: { type: "integration", trigger_name: "GMAIL_NEW" },
  delivery: "now",
} as unknown as DraftedWorkflow;

const editor = (draftData?: DraftedWorkflow) => (
  <QueryClientProvider client={new QueryClient()}>
    <WorkflowModalDialog
      isOpen
      onOpenChange={vi.fn()}
      mode="create"
      draftData={draftData}
    />
  </QueryClientProvider>
);

const name = () => screen.getByLabelText<HTMLInputElement>("Name");

describe("WorkflowModalDialog", () => {
  beforeEach(() => {
    triggerSchemas = undefined;
  });

  it("keeps a typed name when the trigger list loads after it", () => {
    const { rerender } = render(editor());
    fireEvent.change(name(), { target: { value: "Weekly digest" } });

    triggerSchemas = LOADED;
    rerender(editor());

    expect(name().value).toBe("Weekly digest");
  });

  it("resolves a draft's trigger once the list loads, keeping what was edited", () => {
    const { rerender } = render(editor(DRAFT));
    fireEvent.change(name(), { target: { value: "Billing replies" } });

    triggerSchemas = LOADED;
    rerender(editor(DRAFT));

    expect(screen.getByRole("status").textContent).toBe("gmail_new_message");
    expect(name().value).toBe("Billing replies");
  });
});
