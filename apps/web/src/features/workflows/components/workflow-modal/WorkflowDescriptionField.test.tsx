// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { useForm } from "react-hook-form";
import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import WorkflowDescriptionField from "@/features/workflows/components/workflow-modal/WorkflowDescriptionField";
import {
  getDefaultFormValues,
  type WorkflowFormData,
} from "@/features/workflows/schemas/workflowFormSchema";

const { generatePrompt } = vi.hoisted(() => ({ generatePrompt: vi.fn() }));
vi.mock("@/features/workflows/api/workflowApi", () => ({
  workflowApi: { generatePrompt },
}));
vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({ integrations: [] }),
}));
vi.mock("torph/react", () => ({
  TextMorph: ({ children }: { children: string }) => <span>{children}</span>,
}));
vi.mock("@/features/integrations/components/LazyMentionEditor", () => ({
  LazyMentionEditor: () => null,
}));

// The tooltip around the generate button reads matchMedia, which jsdom lacks.
beforeAll(() => {
  window.matchMedia =
    window.matchMedia ||
    ((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }));
});

let form: ReturnType<typeof useForm<WorkflowFormData>>;

function Harness() {
  form = useForm<WorkflowFormData>({
    defaultValues: {
      ...getDefaultFormValues(),
      title: "Morning digest",
      delivery: "brief",
    },
  });
  return (
    <WorkflowDescriptionField
      control={form.control}
      errors={form.formState.errors}
      setValue={form.setValue}
      selectedIntegrationSlugs={[]}
    />
  );
}

const generate = async () => {
  render(<Harness />);
  fireEvent.click(
    screen.getByText("Generate with AI").closest("button") as HTMLButtonElement,
  );
  await waitFor(() => expect(generatePrompt).toHaveBeenCalledTimes(1));
};

describe("WorkflowDescriptionField generating instructions", () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(cleanup);

  it("moves a chat app the description named into the delivery settings", async () => {
    generatePrompt.mockResolvedValue({
      prompt: "Summarize my mail",
      suggested_trigger: null,
      delivery_channel: "whatsapp",
    });

    await generate();

    await waitFor(() =>
      expect(form.getValues("delivery_channel")).toBe("whatsapp"),
    );
    expect(form.getValues("delivery")).toBe("now");
    expect(form.getValues("prompt")).toBe("Summarize my mail");
  });

  it("leaves the delivery settings alone when no app was named", async () => {
    generatePrompt.mockResolvedValue({
      prompt: "Summarize my mail",
      suggested_trigger: null,
      delivery_channel: null,
    });

    await generate();

    await waitFor(() =>
      expect(form.getValues("prompt")).toBe("Summarize my mail"),
    );
    expect(form.getValues("delivery")).toBe("brief");
    expect(form.getValues("delivery_channel")).toBeNull();
  });
});
