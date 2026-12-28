import type { IntegrationToolsResponse } from "@gaia/shared/api/generated";
import { expect } from "e2e";
import { test } from "./support/fixtures";

type ChipStyle = {
  radius: string;
  borderWidth: string;
  borderColor: string;
  background: string;
  fontWeight: string;
};

/** Runs in the page: computed style of the first tools-sidebar chip whose text matches pattern. */
function readChipStyle(pattern: string): ChipStyle | null {
  const sidebar = [
    ...document.querySelectorAll("aside, [role=complementary]"),
  ].find((el) => el.textContent?.includes("Available tools"));
  const chip = [...(sidebar?.querySelectorAll(".chip") ?? [])].find((el) =>
    new RegExp(pattern).test(el.textContent?.trim() ?? ""),
  );
  if (!chip) return null;
  const style = getComputedStyle(chip);
  return {
    radius: style.borderRadius,
    borderWidth: style.borderWidth,
    borderColor: style.borderColor,
    background: style.backgroundColor,
    fontWeight: style.fontWeight,
  };
}

const NOTION_TOOLS = {
  integrationId: "notion",
  count: 2,
  tools: [
    {
      name: "NOTION_ADD_MULTIPLE_PAGE_CONTENT",
      approval_key: "NOTION_ADD_MULTIPLE_PAGE_CONTENT",
      description: "Add content blocks to a Notion page.",
    },
    {
      name: "NOTION_ADD_PAGE_CONTENT",
      approval_key: "NOTION_ADD_PAGE_CONTENT",
      description: "Add one content block to a Notion page.",
    },
  ],
  connectorTools: [],
} satisfies IntegrationToolsResponse;

// HeroUI v3's secondary chip ships no border, so a bare `border-1` fell through
// to the near-white default: the white ring this pins shut, on the real page and in both themes.
test("an integration's tool chips keep the bordered pill look", async ({
  app,
  browser,
  screen,
}) => {
  // The tool catalogue is indexed from Composio at API startup, which needs a key
  // the sim stack does not have; this test pins the chips' CSS, not the catalogue.
  await browser.route(/\/integrations\/notion\/tools$/, (route) =>
    route.fulfill({ json: NOTION_TOOLS }),
  );
  await app.open("/integrations/marketplace");
  await screen.getByRole("button", "Notion", { exact: false }).first().tap();
  await screen.getByRole("heading", "Available tools").waitFor();
  // The heading renders over skeletons; the chips arrive with the tools request.
  await screen.getByText("Add Multiple Page Content").waitFor();

  // --separator in app/styles/tokens.css, as each theme draws it.
  for (const [colorScheme, border] of [
    ["dark", "rgba(255, 255, 255, 0.15)"],
    ["light", "rgba(130, 110, 78, 0.24)"],
  ] as const) {
    await browser.emulateMedia({ colorScheme });
    await expect
      .poll(
        async () =>
          (await browser.evaluate(readChipStyle, "^Add Multiple Page Content$"))
            ?.borderColor,
      )
      .toBe(border);
  }
  const tool = await browser.evaluate(
    readChipStyle,
    "^Add Multiple Page Content$",
  );
  expect(tool?.radius).toBe("9999px");
  expect(tool?.borderWidth).toBe("1px");
  expect(tool?.background).toBe("rgba(0, 0, 0, 0)");

  // The count badge sets no weight of its own, so it proves the shared chip rule.
  const count = await browser.evaluate(readChipStyle, "^\\d+$");
  expect(count?.fontWeight).toBe("400");
});
