// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import OpenUIRenderer from "@/features/chat/components/interface/OpenUIRenderer";
import { ManageBillingButton } from "@/features/settings/components/ManageBillingButton";
import { api } from "@/lib/api/typed";
import { toast } from "@/lib/toast";

vi.mock("@/lib/toast", () => ({ toast: { error: vi.fn() } }));
vi.mock("@/lib/api/typed", () => ({ api: { post: vi.fn() } }));

const SCRIPT_URL = "javascript:alert(document.domain)";

afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe("a button the model wrote", () => {
  function press(url: string) {
    render(
      <OpenUIRenderer
        code={`root = Button("Go", Action([@OpenUrl("${url}")]))`}
        isStreaming={false}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
  }

  it("does not run a script address", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    press(SCRIPT_URL);
    await vi.waitFor(() => expect(toast.error).toHaveBeenCalledTimes(1));
    expect(open).not.toHaveBeenCalled();
  });

  it("opens a web address in a new tab", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    press("https://example.com/");
    await vi.waitFor(() =>
      expect(open).toHaveBeenCalledWith(
        "https://example.com/",
        "_blank",
        "noopener,noreferrer",
      ),
    );
  });
});

describe("ManageBillingButton", () => {
  it("closes the tab it reserved and says so when the portal address is unsafe", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    const tab = { opener: window, location: { href: "" }, close: vi.fn() };
    open.mockReturnValue(tab as unknown as Window);
    vi.mocked(api.post).mockResolvedValue({ url: SCRIPT_URL });
    render(<ManageBillingButton />);
    fireEvent.click(screen.getByRole("button", { name: "Manage billing" }));
    await vi.waitFor(() => expect(tab.close).toHaveBeenCalledTimes(1));
    expect(tab.location.href).toBe("");
    expect(toast.error).toHaveBeenCalledTimes(1);
  });
});
