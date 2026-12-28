// @vitest-environment jsdom
/** A workflow made from a published one says which, so its words are not taken for the user's own. */
import { act, renderHook } from "@testing-library/react";
import { expect, it, vi } from "vitest";

const { createWorkflow } = vi.hoisted(() => ({
  createWorkflow: vi.fn(async () => ({ success: false })),
}));
vi.mock("@/features/workflows/hooks/useWorkflowCreation", () => ({
  useWorkflowCreation: () => ({ createWorkflow }),
}));
vi.mock("@/features/auth/hooks/useAuth", () => ({
  useAuth: () => ({ isAuthenticated: true, openLoginModal: vi.fn() }),
}));
vi.mock("@/features/chat/hooks/useWorkflowSelection", () => ({
  useWorkflowSelection: () => ({ selectWorkflow: vi.fn() }),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

import { useWorkflowCardActions } from "@/features/workflows/components/shared/useWorkflowCardActions";

it("names the published workflow a card's copy came from", async () => {
  const { result } = renderHook(() =>
    useWorkflowCardActions({
      title: "Weekly digest",
      displayDescription: "Sums up the week.",
      description: "Sums up the week.",
      steps: [],
      publishedId: "wf_published",
      variant: "community",
      resolvedAction: "create",
    }),
  );

  await act(() => result.current.handlePrimaryAction());

  expect(createWorkflow).toHaveBeenCalledWith(
    expect.objectContaining({
      title: "Weekly digest",
      copied_from: "wf_published",
    }),
  );
});
