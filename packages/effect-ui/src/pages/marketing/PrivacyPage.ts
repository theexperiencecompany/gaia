import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { LegalMessage, renderBlocks } from "./legalBlocks";
import { PRIVACY_BLOCKS } from "./privacyContent";

/**
 * `/privacy`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/privacy/page.tsx`. The React route is a
 * static document: no queries, no controls, so the copy is a module constant
 * and the Model is empty.
 *
 * `next/image` is absent here; the only link is the `SiteLink` to `/contact`,
 * rendered as the `<a href>` Next resolves. The route report covers the locale
 * difference and the three HeroUI `Link` anchors.
 */

const PrivacyModel = Schema.Struct({});

export type PrivacyModel = typeof PrivacyModel.Type;

type PrivacyH = H<typeof LegalMessage.Type>;

const PrivacyPageDef = Html.component({
  name: "MarketingPrivacyPage",
  model: PrivacyModel,
  message: LegalMessage,
});

export const PrivacyPageNoDeps = PrivacyPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h: PrivacyH) =>
    h.div
      .class("flex w-full flex-col items-center justify-center")
      .children(
        h.div
          .class(
            "privacy-policy w-full max-w-(--breakpoint-xl) px-4 pb-6 pt-24 sm:px-6 lg:px-8",
          )
          .children(renderBlocks(h, PRIVACY_BLOCKS)),
      ),
});

/** Nothing to provide: the page has no queries and no Commands. */
export const PrivacyPage = PrivacyPageNoDeps;
