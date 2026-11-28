import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { LegalMessage, renderBlocks } from "./legalBlocks";
import { TERMS_BLOCKS } from "./termsContent";

/**
 * `/terms`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/terms/page.tsx`. The React route is a
 * static document: no queries, no controls, so the copy is a module constant
 * and the Model is empty.
 *
 * The page reuses the privacy page's container class, and carries no images;
 * the final mailto anchor is the only link. The route report covers the locale
 * question for links and the missing i18n.
 */

const TermsModel = Schema.Struct({});

export type TermsModel = typeof TermsModel.Type;

type TermsH = H<typeof LegalMessage.Type>;

const TermsPageDef = Html.component({
  name: "MarketingTermsPage",
  model: TermsModel,
  message: LegalMessage,
});

export const TermsPageNoDeps = TermsPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h: TermsH) =>
    h.div
      .class("flex w-full flex-col items-center justify-center")
      .children(
        h.div
          .class(
            "privacy-policy w-full max-w-(--breakpoint-xl) px-4 pb-6 pt-24 sm:px-6 lg:px-8",
          )
          .children(renderBlocks(h, TERMS_BLOCKS)),
      ),
});

/** Nothing to provide: the page has no queries and no Commands. */
export const TermsPage = TermsPageNoDeps;
