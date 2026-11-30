import { Html } from "@effect/ui/html";
import { HomeMessage, HomeModel, HomeProps } from "./home.types";
import { BotsShowcase } from "./homeBots";
import { TiredBoringAssistants } from "./homeConstellation";
import { FAQAccordion } from "./homeFaq";
import { DemoSection, Hero } from "./homeHero";
import { OpenSource } from "./homeOpenSource";
import { PricingSection } from "./homePricingSection";
import { Memory, RunsYourDay, Workflows } from "./homeSplits";
import { UseCasesSectionLanding } from "./homeUseCasesSection";

/**
 * `/`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/client.tsx and the sections it composes:
 * hero/{HeroSection,HeroImage}, demo/ChatDemoSection, sections/{RunsYourDay,
 * TiredBoringAssistants, Workflows, Memory, BotsShowcase, Productivity,
 * OpenSource, PricingSection}, pricing/FAQAccordion and shared/{TextSoftBlurIn,
 * GetStartedButton,LargeHeader}.
 *
 * The page is the landing content only. The navbar, footer and `FinalSection`
 * stay React in the branch: they are landing chrome shared with every marketing
 * route, and `FinalSection` carries its own scroll animation and image output.
 *
 * Every reveal is painted settled: `TextSoftBlurIn` writes per-character spans
 * whose CSS animation the gate's reduced-motion rule disables, so the resting
 * frame is the same spans at opacity 1 with no transform. The signed-out
 * pricing card and the contributors strip are the two live reads; the route
 * hands both in as props so the preview renders the same snapshot it fetches.
 *
 * `next/image` is a plain `<img>` at the same src, width and height; the one
 * place the optimizer changes the box is the hero wallpaper, whose layer height
 * is pinned below so the section keeps its 100vh.
 */

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const HomePageDef = Html.component({
  name: "MarketingHomePage",
  props: HomeProps,
  model: HomeModel,
  message: HomeMessage,
});

export const HomePageNoDeps = HomePageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  /**
   * React's `client.tsx` wraps every section in one `relative overflow-hidden`
   * box; the branch owns that box and appends `FinalSection` inside it.
   */
  view: (h) =>
    h.div.class("contents").children(
      Hero(
        h,
        h.props.latestRelease,
        h.props.heroWallpaper,
        h.props.heroBotIcons,
      ),
      DemoSection(h),
      h.div.children(
        RunsYourDay(h),
        TiredBoringAssistants(h),
        Workflows(h),
        Memory(h),
        BotsShowcase(h),
        UseCasesSectionLanding(h, h.props.useCases),
        OpenSource(h, h.props.contributors),
        PricingSection(h, {
          plans: h.props.plans,
          advertisedMonthly: h.props.advertisedMonthly,
        }),
        FAQAccordion(h, h.props.faqs),
      ),
    ),
});

/** Nothing to provide: the page reads its content from props. */
export const HomePage = HomePageNoDeps;

export type { HomeFaq, HomeIcon, HomeUseCase } from "./home.types";
export { HomeMessage, HomeModel, HomeProps } from "./home.types";
