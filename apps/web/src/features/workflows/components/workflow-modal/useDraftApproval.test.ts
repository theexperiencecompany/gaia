// @vitest-environment jsdom
import type { DraftedWorkflow } from "@shared/api/generated";
import type { DraftApproval } from "@shared/cards/workflow-draft";
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useDraftApproval } from "./useDraftApproval";

const postApprovalDecision = vi.fn();
vi.mock("@/features/chat/api/chatApi", () => ({
  chatApi: {
    postApprovalDecision: (...args: unknown[]) => postApprovalDecision(...args),
  },
}));
vi.mock("@/lib/toast", () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

afterEach(() => {
  cleanup();
  postApprovalDecision.mockReset();
});

const DRAFT: DraftedWorkflow = {
  title: "Standup digest",
  prompt: "Summarise standup notes",
  trigger_config: { type: "manual" },
  delivery: "now",
};

function setup() {
  const dispatch = vi.fn();
  const onCreated = vi.fn(() => Promise.resolve());
  const initialApproval: DraftApproval = {
    approval_id: "appr-1",
    status: "waiting",
    action: null,
  };
  const hook = renderHook(
    ({ approval }: { approval: DraftApproval }) =>
      useDraftApproval(approval, dispatch, onCreated),
    { initialProps: { approval: initialApproval } },
  );
  return { hook, dispatch, onCreated };
}

describe("saving a drafted workflow through its approval", () => {
  it("approves once with the form's values and succeeds only when the action ran", async () => {
    postApprovalDecision.mockResolvedValue({ success: true });
    const { hook, dispatch, onCreated } = setup();

    await act(() => hook.result.current?.(DRAFT) ?? Promise.resolve());

    expect(postApprovalDecision).toHaveBeenCalledWith("appr-1", {
      decision: "approve",
      scope: "once",
      args: DRAFT,
    });
    hook.rerender({
      approval: {
        approval_id: "appr-1",
        status: "approved",
        action: "executing",
      },
    });
    expect(dispatch).not.toHaveBeenCalledWith({
      type: "phase",
      phase: "success",
    });
    expect(onCreated).not.toHaveBeenCalled();

    hook.rerender({
      approval: {
        approval_id: "appr-1",
        status: "approved",
        action: "executed",
      },
    });
    expect(dispatch).toHaveBeenCalledWith({ type: "phase", phase: "success" });
    expect(onCreated).toHaveBeenCalledTimes(1);
  });

  it("shows the error state when the creation failed", async () => {
    postApprovalDecision.mockResolvedValue({ success: true });
    const { hook, dispatch, onCreated } = setup();

    await act(() => hook.result.current?.(DRAFT) ?? Promise.resolve());
    hook.rerender({
      approval: { approval_id: "appr-1", status: "approved", action: "failed" },
    });

    expect(dispatch).toHaveBeenCalledWith({ type: "phase", phase: "error" });
    expect(onCreated).not.toHaveBeenCalled();
  });

  it("does not wait on an approval someone else already decided", async () => {
    postApprovalDecision.mockResolvedValue({
      success: false,
      reason: "already_decided",
      outcome: "denied",
    });
    const { hook, dispatch, onCreated } = setup();

    await act(() => hook.result.current?.(DRAFT) ?? Promise.resolve());
    hook.rerender({
      approval: {
        approval_id: "appr-1",
        status: "approved",
        action: "executed",
      },
    });

    expect(dispatch).toHaveBeenCalledWith({ type: "phase", phase: "error" });
    expect(onCreated).not.toHaveBeenCalled();
  });

  it("ends the wait when the work was stopped before the workflow was created", async () => {
    postApprovalDecision.mockResolvedValue({ success: true });
    const { hook, dispatch, onCreated } = setup();

    await act(() => hook.result.current?.(DRAFT) ?? Promise.resolve());
    hook.rerender({
      approval: { approval_id: "appr-1", status: "cancelled", action: null },
    });

    expect(dispatch).toHaveBeenCalledWith({ type: "phase", phase: "error" });
    expect(onCreated).not.toHaveBeenCalled();
  });
});
