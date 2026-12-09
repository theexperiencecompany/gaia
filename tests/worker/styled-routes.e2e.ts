import { test } from "@e2e-dev/web";
import { expect } from "e2e";
import { unstyledUtilities } from "../../apps/web/src/__tests__/support/unstyled-utilities";
import { MARKETING_PAGES } from "../support/marketing-pages";
import {
  collectRenderedStyles,
  stayOnWorker,
  waitForStyledContent,
} from "../support/worker-page";

const CHAT_ROUTE = "/c/00000000-0000-0000-0000-000000000000";
// No page answers it, so the root not-found renders with base.css alone.
const NOT_FOUND_ROUTE = "/marketplace/does-not-exist";
const STYLED_ROUTES = [
  ...MARKETING_PAGES,
  "/connect",
  CHAT_ROUTE,
  NOT_FOUND_ROUTE,
];

for (const route of STYLED_ROUTES) {
  test(`${route} renders no Tailwind utility its stylesheets lack`, async ({
    app,
    browser,
  }) => {
    await stayOnWorker(browser, app.baseUrl);

    await app.open(route);
    await waitForStyledContent(browser);

    const rendered = await browser.evaluate(collectRenderedStyles);
    expect(await unstyledUtilities(rendered)).toEqual([]);
  });
}
