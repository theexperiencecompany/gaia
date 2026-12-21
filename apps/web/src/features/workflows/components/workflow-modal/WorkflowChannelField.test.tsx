// @vitest-environment jsdom
import { zodResolver } from "@hookform/resolvers/zod";
import type { WorkflowDelivery } from "@shared/api/generated";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useForm } from "react-hook-form";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { platformLinks } from "@/__tests__/helpers/platformLinks";
import { renderWithQueryClient } from "@/__tests__/helpers/queryClient";
import WorkflowChannelField from "@/features/workflows/components/workflow-modal/WorkflowChannelField";
import {
  chosenDeliveryChannel,
  getDefaultFormValues,
  type WorkflowFormData,
  workflowFormSchema,
} from "@/features/workflows/schemas/workflowFormSchema";

const { getLinks, getPriority } = vi.hoisted(() => ({
  getLinks: vi.fn(),
  getPriority: vi.fn(),
}));
const READS: Record<string, () => unknown> = {
  "/api/v1/platform-links": () => getLinks(),
  "/api/v1/user/chat-channel-priority": () => getPriority(),
};
vi.mock("@/lib/api/typed", () => ({
  api: { get: (path: string) => READS[path]() },
}));

const READY: WorkflowFormData = {
  ...getDefaultFormValues(),
  title: "Morning digest",
  prompt: "Summarize my unread email",
};

function ChannelForm({
  onValid,
  delivery,
  channel = null,
}: {
  onValid: (data: WorkflowFormData) => void;
  delivery: WorkflowDelivery;
  channel?: WorkflowFormData["delivery_channel"];
}) {
  const { control, handleSubmit } = useForm<WorkflowFormData>({
    resolver: zodResolver(workflowFormSchema),
    defaultValues: { ...READY, delivery, delivery_channel: channel },
  });
  return (
    <form onSubmit={handleSubmit(onValid)}>
      <WorkflowChannelField control={control} />
      <button type="submit">Create Workflow</button>
    </form>
  );
}

const renderForm = (
  delivery: WorkflowDelivery = "now",
  channel: WorkflowFormData["delivery_channel"] = null,
) => {
  const onValid = vi.fn();
  renderWithQueryClient(
    <ChannelForm onValid={onValid} delivery={delivery} channel={channel} />,
  );
  return { onValid };
};

const findPicker = () =>
  screen.findByRole("button", { name: /Send results to/ });

describe("WorkflowChannelField", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getLinks.mockResolvedValue(platformLinks("telegram", "whatsapp"));
    getPriority.mockResolvedValue({
      priority: ["whatsapp", "telegram", "slack", "discord", "imessage"],
    });
  });

  it("names no default app in the placeholder and saves no channel when nothing is picked", async () => {
    const { onValid } = renderForm();

    const trigger = await findPicker();
    expect(trigger.textContent).toContain("My default chat app");
    expect(trigger.textContent).not.toContain("WhatsApp");
    expect(trigger.querySelector("[data-placeholder]")).not.toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Create Workflow" }));
    await waitFor(() => expect(onValid).toHaveBeenCalledTimes(1));
    expect(onValid.mock.calls[0][0].delivery_channel).toBeNull();
  });

  it("saves the chat app the user picks instead of the default", async () => {
    const { onValid } = renderForm();
    fireEvent.click(await findPicker());
    fireEvent.click(
      within(await screen.findByRole("listbox")).getByText("Telegram"),
    );

    await waitFor(async () =>
      expect((await findPicker()).textContent).toContain("Telegram"),
    );
    fireEvent.click(screen.getByRole("button", { name: "Create Workflow" }));
    await waitFor(() => expect(onValid).toHaveBeenCalledTimes(1));
    expect(onValid.mock.calls[0][0].delivery_channel).toBe("telegram");
  });

  it("is offered only for results sent now", async () => {
    renderForm("brief");
    await waitFor(() => expect(getLinks).toHaveBeenCalled());
    expect(
      screen.queryByRole("button", { name: /Send results to/ }),
    ).toBeNull();
  });

  it("is absent when no chat app is linked", async () => {
    getLinks.mockResolvedValue(platformLinks());
    renderForm();
    await waitFor(() => expect(getLinks).toHaveBeenCalled());
    expect(
      screen.queryByRole("button", { name: /Send results to/ }),
    ).toBeNull();
  });

  it("keeps a saved channel in view after its app is unlinked, and lets the user clear it", async () => {
    getLinks.mockResolvedValue(platformLinks());
    const { onValid } = renderForm("now", "telegram");

    const trigger = await findPicker();
    expect(trigger.textContent).toContain("Telegram");
    fireEvent.click(trigger);
    fireEvent.click(
      within(await screen.findByRole("listbox")).getByText(
        "My default chat app",
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "Create Workflow" }));

    await waitFor(() => expect(onValid).toHaveBeenCalledTimes(1));
    expect(onValid.mock.calls[0][0].delivery_channel).toBeNull();
  });

  it("sends no channel once the delivery is no longer 'now'", () => {
    const stale = { ...READY, delivery_channel: "telegram" as const };
    expect(chosenDeliveryChannel({ ...stale, delivery: "now" })).toBe(
      "telegram",
    );
    expect(chosenDeliveryChannel({ ...stale, delivery: "brief" })).toBeNull();
  });
});
