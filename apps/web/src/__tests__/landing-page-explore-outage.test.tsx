/** A templates API outage costs the homepage its server-rendered icons, never the page. */
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TEMPLATE_CARD_ICON_SIZE } from "@/features/tasks/icons/taskIconStyle";
import { useTemplateIconElement } from "@/features/use-cases/icons/TemplateIconElements";

const { getFeaturedTemplatesServer } = vi.hoisted(() => ({
  getFeaturedTemplatesServer: vi.fn(),
}));

vi.mock("@/features/use-cases/lib/serverTemplatesApi", () => ({
  getFeaturedTemplatesServer,
}));

vi.mock("@/app/[locale]/(landing)/client", () => ({
  default: function LandingPageClient() {
    const icon = useTemplateIconElement("mail", null, TEMPLATE_CARD_ICON_SIZE);
    return <p>{icon === undefined ? "client icons" : "server icons"}</p>;
  },
}));

import LandingPage from "@/app/[locale]/(landing)/page";

describe("homepage templates read", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders with client icons and logs the failure when the templates API errors", async () => {
    const outage = new Error("templates API returned 503");
    getFeaturedTemplatesServer.mockRejectedValue(outage);
    const consoleError = vi
      .spyOn(console, "error")
      .mockImplementation(() => undefined);

    const html = renderToStaticMarkup(await LandingPage());

    expect(html).toContain("client icons");
    expect(consoleError).toHaveBeenCalledWith(
      expect.stringContaining("templates"),
      outage,
    );
  });
});
