// @vitest-environment jsdom
/** Every workflow picked outside the composer runs, not only the first one on the page. */
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { sendMessage, plan } = vi.hoisted(() => ({
  sendMessage: vi.fn(async (_text: string, _options: unknown) => undefined),
  plan: { isPaid: true, isUnknown: false },
}));
vi.mock("@/features/chat/live/sendMessage", () => ({ sendMessage }));
vi.mock("@/features/pricing/hooks/useIsPaid", () => ({
  useIsPaid: () => ({ ...plan }),
}));

import { useWorkflowAutoSend } from "@/features/chat/components/interface/hooks/useWorkflowAutoSend";
import { useComposerStore } from "@/stores/composerStore";
import { useUpgradeModalStore } from "@/stores/upgradeModalStore";

/** Picks a workflow and waits for the hook to take it: it clears the selection as it acts. */
async function pick(id: string): Promise<void> {
  act(() =>
    useComposerStore.setState({
      selectedWorkflow: { id, title: id } as never,
      workflowAutoSend: true,
    }),
  );
  await waitFor(() =>
    expect(useComposerStore.getState().selectedWorkflow).toBeNull(),
  );
}

const sent = () =>
  sendMessage.mock.calls.map(
    ([, options]) =>
      (options as { selected_workflow: { id: string } }).selected_workflow.id,
  );

describe("useWorkflowAutoSend", () => {
  beforeEach(() => {
    sendMessage.mockClear();
    plan.isPaid = true;
  });

  it("runs each workflow picked, once", async () => {
    renderHook(() => useWorkflowAutoSend());

    await pick("first");
    await pick("second");

    expect(sent()).toEqual(["first", "second"]);
  });

  it("runs a workflow picked again after upgrading", async () => {
    plan.isPaid = false;
    const openModal = vi.fn();
    useUpgradeModalStore.setState({ openModal } as never);
    const { rerender } = renderHook(() => useWorkflowAutoSend());
    await pick("paid-only");
    expect(openModal).toHaveBeenCalledTimes(1);
    expect(sent()).toEqual([]);

    plan.isPaid = true;
    rerender();
    await pick("paid-only");

    await waitFor(() => expect(sent()).toEqual(["paid-only"]));
  });
});
