import { Component } from "@effect/ui";
import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import { CHECKOUT_EVENT } from "../src/pages/marketing/dodoCheckout";
import {
  ConfirmCheckout,
  PricingMessage,
  PricingPageNoDeps,
  type PricingProps,
  StartProCheckout,
  WatchComparison,
} from "../src/pages/marketing/PricingPage";
import { NotifyToast } from "../src/services/Toast";

/**
 * /pricing's contract: the resting catalogue at the monthly price, the same
 * cards repriced by the Yearly tab, the FAQ's single open answer, and the
 * comparison table's reveal-in-place heading. Prices come from the plan rows,
 * so the fixture is the API's own catalogue shape.
 */

const PRO_FEATURES = [
  "Chat on iMessage, WhatsApp, Telegram, Slack and Discord",
  "Inbox triage and drafted replies every morning",
  "Meeting briefs and reminders from your calendar",
  "Todos GAIA works on, not just tracks",
  "Workflows that run without you",
  "Long jobs it keeps working on while you are away",
  "Remembers what you tell it, once",
  "Priority support",
];

const props: PricingProps = {
  plans: [
    {
      name: "Pro",
      plan_type: "pro",
      description: "Everything GAIA does, in one plan.",
      amount: 3000,
      currency: "USD",
      duration: "monthly",
      features: PRO_FEATURES,
    },
    {
      name: "Pro",
      plan_type: "pro",
      description: "Everything GAIA does, in one plan.",
      amount: 30000,
      currency: "USD",
      duration: "yearly",
      features: PRO_FEATURES,
    },
    {
      name: "Enterprise",
      plan_type: "enterprise",
      description: "For teams ready to roll GAIA out to every employee.",
      amount: 0,
      currency: "USD",
      duration: "monthly",
      features: ["Everything in Pro", "Private Slack support"],
    },
  ],
  faqs: [
    { question: "What is included in GAIA Pro?", answer: "Everything." },
    {
      question: "Can I self-host GAIA for free?",
      answer: "Yes, non-commercially.",
    },
    { question: "How does pricing compare?", answer: "One paid plan." },
  ],
  advertisedMonthly: { amount: 3000, currency: "USD" },
};

// A visitor's two session reads answer 401 in the app; here they stay
// unsettled, which is the same anonymous paint.
it.effect("pricing: the hero, the tabs and both cards render at rest", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
    scene.keepPending("user").keepPending("subscription");
    scene.expectMount(WatchComparison());

    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "$1 a day to never do busywork again.",
          level: 1,
        }),
      )
      .toHaveText("$1 a day to never do busywork again.");
    scene
      .expect(
        Locator.text(
          "The cheapest hire you'll ever make, whether you're running a company or just trying to get through your week.",
          { exact: true },
        ),
      )
      .toExist();
    scene
      .expect(Locator.attr("src", "/images/wallpapers/glowing_doorway.webp"))
      .toHaveAttribute("alt", "GAIA Pricing page Wallpaper");

    // Monthly is the resting billing period.
    scene
      .expect(HtmlLocator.role("tab", { name: "Monthly" }))
      .toHaveAttribute("aria-selected", "true");
    scene
      .expect(HtmlLocator.role("tab", { name: /Yearly/ }))
      .toHaveAttribute("aria-selected", "false");

    // Two tiers, so PricingCards sizes the grid for two columns.
    scene.expect(Locator.attr("class", "mx-auto w-full max-w-2xl")).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "grid grid-cols-1 items-stretch gap-3 sm:grid-cols-2",
        ),
      )
      .toExist();

    scene.expect(Locator.text("GAIA", { exact: true })).toExist();
    scene.expect(Locator.text("$30", { exact: true })).toExist();
    // NumberFlow pads its 1em line box to 1.5em for the digit mask, which is
    // what puts the headline's baseline where React's is.
    scene
      .expect(Locator.text("$30", { exact: true }))
      .toHaveStyle({ paddingTop: "0.25em", paddingBottom: "0.25em" });
    scene.expect(Locator.text("Billed monthly", { exact: true })).toExist();
    scene.expect(Locator.text("/ month", { exact: true })).toExist();
    scene.expect(Locator.text("Enterprise", { exact: true })).toExist();
    scene.expect(Locator.text("Custom", { exact: true })).toExist();
    scene
      .expect(Locator.text("Priced around your team", { exact: true }))
      .toExist();

    // "Includes:" on both cards; each Pro feature row carries a tick.
    scene.expect(Locator.text("Includes:", { exact: true })).toHaveCount(2);
    scene
      .expect(
        Locator.attr("class", "flex items-start gap-3 text-sm font-light"),
      )
      .toHaveCount(10);
    scene
      .expect(Locator.attr("src", "/images/icons/macos/slack.webp"))
      .toHaveCount(2);

    // A visitor's CTA is the login link React's router pushes to, not a
    // button with no handler.
    const subscribe = scene.expect(
      HtmlLocator.role("link", { name: "Subscribe" }),
    );
    subscribe.toHaveAttribute("href", "/login?return_url=%2Fpricing");
    subscribe.toHaveStyle({ backgroundColor: "#00bbff", color: "#000000" });
    subscribe.toHaveAttribute("class", /hover:bg-\[color:var\(--hover-bg\)\]/);
    scene
      .expect(HtmlLocator.role("link", { name: "Talk to the team" }))
      .toHaveAttribute(
        "href",
        /^\/contact\?type=support&title=Enterprise%20inquiry&description=/,
      );

    // The yearly saving is derived from the two Pro rows.
    scene.expect(Locator.text("2 months free", { exact: true })).toHaveCount(1);
  }),
);

it.effect("pricing: Yearly reprices the Pro card and keeps the layout", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
    scene.keepPending("user").keepPending("subscription");
    scene.expectMount(WatchComparison());

    scene
      .click(HtmlLocator.role("tab", { name: /Yearly/ }))
      .expect(HtmlLocator.role("tab", { name: /Yearly/ }))
      .toHaveAttribute("aria-selected", "true")
      .expect(HtmlLocator.role("tab", { name: "Monthly" }))
      .toHaveAttribute("aria-selected", "false")
      .expect(Locator.text("$25", { exact: true }))
      .toExist()
      .expect(Locator.text("Billed yearly", { exact: true }))
      .toExist()
      .expect(Locator.text("$300", { exact: true }))
      .toExist()
      // The tab chip plus the card chip.
      .expect(Locator.text("2 months free", { exact: true }))
      .toHaveCount(2)
      .expect(Locator.text("Billed monthly", { exact: true }))
      .toBeAbsent()
      .expect(Locator.text("$30", { exact: true }))
      .toBeAbsent();

    // Back to monthly: the same figures return.
    scene
      .click(HtmlLocator.role("tab", { name: "Monthly" }))
      .expect(Locator.text("$30", { exact: true }))
      .toExist()
      .expect(Locator.text("Billed monthly", { exact: true }))
      .toExist()
      .expect(HtmlLocator.role("link", { name: "Subscribe" }))
      .toExist();
  }),
);

it.effect(
  "pricing: the first FAQ answer starts open and only one is open",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
      scene.keepPending("user").keepPending("subscription");
      scene.expectMount(WatchComparison());
      scene.expectMount(WatchComparison());
      const [first, second] = props.faqs;

      scene
        .expect(HtmlLocator.role("button", { name: first.question }))
        .toHaveAttribute("aria-expanded", "true");
      scene
        .expect(HtmlLocator.role("button", { name: second.question }))
        .toHaveAttribute("aria-expanded", "false");
      scene
        .expect(Locator.attr("id", "pricing-faq-region-0"))
        .toHaveAttribute("hidden", false);
      scene
        .expect(Locator.attr("id", "pricing-faq-region-1"))
        .toHaveAttribute("hidden");
      scene.expect(Locator.tag("hr")).toHaveCount(props.faqs.length - 1);

      scene
        .click(HtmlLocator.role("button", { name: second.question }))
        .expect(HtmlLocator.role("button", { name: second.question }))
        .toHaveAttribute("aria-expanded", "true")
        .expect(HtmlLocator.role("button", { name: first.question }))
        .toHaveAttribute("aria-expanded", "false")
        .expect(Locator.attr("id", "pricing-faq-region-1"))
        .toHaveAttribute("hidden", false);

      // A second press closes the open answer.
      scene
        .click(HtmlLocator.role("button", { name: second.question }))
        .expect(HtmlLocator.role("button", { name: second.question }))
        .toHaveAttribute("aria-expanded", "false")
        .expect(Locator.attr("id", "pricing-faq-region-1"))
        .toHaveAttribute("hidden");
    }),
);

it.effect("pricing: the comparison table keeps its reveal and its cells", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
    scene.keepPending("user").keepPending("subscription");
    scene.expectMount(WatchComparison());

    // The heading is sr-only until the section intersects; its decorative copy
    // is 29 characters, each still hidden at rest.
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Your chatbot doesn't do this.",
          level: 2,
        }),
      )
      .toExist();
    scene.expect(Locator.attr("class", "sbi-anim")).toHaveCount(29);
    scene
      .expect(
        Locator.text("Everything ChatGPT does. Plus everything it doesn't.", {
          exact: true,
        }),
      )
      .toHaveStyle({ opacity: "0", filter: "blur(12px)" });

    scene.expect(Locator.tag("table")).toHaveCount(1);
    scene.expect(Locator.tag("th")).toHaveCount(7);
    scene.expect(Locator.tag("tr")).toHaveCount(11);
    scene
      .expect(Locator.text("Acts before you ask", { exact: true }))
      .toExist();
    scene.expect(Locator.text("Basic recipes", { exact: true })).toExist();

    const claude = scene.expect(
      HtmlLocator.role("link", { name: "Compare with Claude" }),
    );
    claude.toHaveAttribute("href", "/compare/claude");
    claude.toHaveAttribute(
      "class",
      "inline-flex transition-transform hover:scale-110",
    );
    scene
      .expect(HtmlLocator.role("link", { name: "See full comparisons" }))
      .toHaveAttribute("href", "/compare");
  }),
);

it.effect(
  "pricing: the billing period and the open answer land in the Model",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(PricingPageNoDeps, props);
      story.keepPending("user").keepPending("subscription");
      assert.strictEqual(story.model.isYearly, false);
      assert.strictEqual(story.model.openQuestion, props.faqs[0].question);
      assert.strictEqual(story.model.comparisonRevealed, false);

      story.send(PricingMessage.SelectedBillingPeriod({ isYearly: true }));
      assert.strictEqual(story.model.isYearly, true);

      story.send(PricingMessage.SelectedBillingPeriod({ isYearly: false }));
      assert.strictEqual(story.model.isYearly, false);

      story.send(
        PricingMessage.PressedQuestion({ question: props.faqs[1].question }),
      );
      assert.strictEqual(story.model.openQuestion, props.faqs[1].question);

      story.send(PricingMessage.RevealedComparison());
      assert.strictEqual(story.model.comparisonRevealed, true);
    }),
);

it.effect(
  "pricing: a signed-in Pro viewer sees the Current Plan chip and CTA",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
      scene.expectMount(WatchComparison());
      scene.loaded("user", {
        user_id: "user-1",
        email: "ada@heygaia.io",
      });
      scene.loaded("subscription", {
        is_subscribed: true,
        plan_type: "pro",
        current_plan: { name: "Pro" },
        subscription: { status: "active" },
      });

      // PricingCardHeader's chip: success flat, md, with the caller's text-xs.
      scene
        .expect(
          Locator.attr(
            "class",
            "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 rounded-full bg-success/20 text-success-700 dark:text-success text-xs",
          ),
        )
        .toHaveCount(1);

      const cta = scene.expect(
        HtmlLocator.role("button", { name: "Current Plan" }),
      );
      cta.toBeDisabled();
      cta.toHaveStyle({ backgroundColor: "#00bbff", color: "#000000" });
      // Enterprise is a link to the prefilled contact form, never disabled.
      scene
        .expect(HtmlLocator.role("link", { name: "Talk to the team" }))
        .toHaveAttribute("href", /^\/contact\?/);
      scene.expect(Locator.text("Subscribe", { exact: true })).toHaveCount(0);
    }),
);

it.effect("pricing: a viewer subscribed to another plan gets Switch Plan", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
    scene.expectMount(WatchComparison());
    scene.loaded("user", { user_id: "user-1", email: null });
    scene.loaded("subscription", {
      is_subscribed: true,
      plan_type: "free",
      current_plan: { name: "Enterprise" },
      subscription: { status: "active" },
    });

    const cta = scene.expect(
      HtmlLocator.role("button", { name: "Switch Plan" }),
    );
    cta.toBeDisabled(false);
    scene.expect(Locator.text("Current Plan", { exact: true })).toHaveCount(0);
  }),
);

it.effect(
  "pricing: a signed-in viewer waits for the status instead of checking out",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
      scene.expectMount(WatchComparison());
      scene.loaded("user", { user_id: "user-1", email: null });
      scene.keepPending("subscription");

      const cta = scene.expect(
        HtmlLocator.role("button", { name: "Checking your plan..." }),
      );
      cta.toBeDisabled();
      scene
        .expect(Locator.text("Current Plan", { exact: true }))
        .toHaveCount(0);
    }),
);

// ---------------------------------------------------------------------------
// Checkout
// ---------------------------------------------------------------------------

const SIGNED_IN = { user_id: "user-1", email: "ada@heygaia.io" };
const FREE_PLAN = {
  is_subscribed: false,
  plan_type: "free",
  current_plan: null,
  subscription: null,
};

const subscribeButton = () => HtmlLocator.role("button", { name: "Subscribe" });

it.effect(
  "pricing: a signed-in Subscribe mints the checkout the overlay opens",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
      scene.expectMount(WatchComparison());
      scene.loaded("user", SIGNED_IN);
      scene.loaded("subscription", FREE_PLAN);
      scene.expect(subscribeButton()).toBeDisabled(false);

      scene.click(subscribeButton());

      scene.expectExact(StartProCheckout);
      assert.deepStrictEqual(scene.pending[0]?.command.args, {
        billingCycle: "monthly",
      });

      // getButtonText's "creating" copy, and the lock isCtaDisabled applies.
      scene
        .expect(
          HtmlLocator.role("button", { name: "Creating subscription..." }),
        )
        .toBeDisabled();

      scene.resolve(StartProCheckout, PricingMessage.StartedCheckout());
      scene
        .expect(HtmlLocator.role("button", { name: "Checkout open" }))
        .toBeDisabled();
    }),
);

it.effect("pricing: Yearly carries the yearly billing cycle to checkout", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
    scene.expectMount(WatchComparison());
    scene.loaded("user", SIGNED_IN);
    scene.loaded("subscription", FREE_PLAN);

    scene.click(HtmlLocator.role("tab", { name: /Yearly/ }));
    scene.click(subscribeButton());

    scene.expectExact(StartProCheckout);
    assert.deepStrictEqual(scene.pending[0]?.command.args, {
      billingCycle: "yearly",
    });
    scene.resolve(StartProCheckout, PricingMessage.StartedCheckout());
  }),
);

it.effect("pricing: backing out of the overlay hands the plans back", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
    scene.expectMount(WatchComparison());
    scene.loaded("user", SIGNED_IN);
    scene.loaded("subscription", FREE_PLAN);

    scene.click(subscribeButton());
    scene.expectExact(StartProCheckout);
    scene.resolve(StartProCheckout, PricingMessage.StartedCheckout());
    // A close before pay was pressed is just a close.
    scene.fireCustomEvent(CHECKOUT_EVENT, {
      detail: { event_type: "checkout.closed" },
    });

    scene.expect(subscribeButton()).toBeDisabled(false);
    scene
      .expect(Locator.text("Confirming your payment…", { exact: true }))
      .toHaveCount(0);
  }),
);

it.effect(
  "pricing: a close after the pay button goes to Confirming, then settles",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
      scene.expectMount(WatchComparison());
      scene.loaded("user", SIGNED_IN);
      scene.loaded("subscription", FREE_PLAN);

      scene.click(subscribeButton());
      scene.resolve(StartProCheckout, PricingMessage.StartedCheckout());
      scene.fireCustomEvent(CHECKOUT_EVENT, {
        detail: { event_type: "checkout.pay_button_clicked" },
      });
      scene.fireCustomEvent(CHECKOUT_EVENT, {
        detail: { event_type: "checkout.closed" },
      });

      // CheckoutConfirming replaces the button while the webhook lands.
      scene
        .expect(Locator.text("Confirming your payment…", { exact: true }))
        .toExist();
      scene.expect(subscribeButton()).toHaveCount(0);
      scene.expectExact(ConfirmCheckout);
      assert.deepStrictEqual(scene.pending[0]?.command.args, {
        dismissed: true,
      });

      scene.resolve(ConfirmCheckout, PricingMessage.CheckoutConfirmed());
      scene.expect(subscribeButton()).toBeDisabled(false);
    }),
);

it.effect("pricing: a redirect confirms the charge with the long budget", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
    scene.expectMount(WatchComparison());
    scene.loaded("user", SIGNED_IN);
    scene.loaded("subscription", FREE_PLAN);

    scene.click(subscribeButton());
    scene.resolve(StartProCheckout, PricingMessage.StartedCheckout());
    scene.fireCustomEvent(CHECKOUT_EVENT, {
      detail: { event_type: "checkout.redirect" },
    });

    scene.expectExact(ConfirmCheckout);
    assert.deepStrictEqual(scene.pending[0]?.command.args, {
      dismissed: false,
    });

    // Past the budget with nothing landed: React hands the plans back.
    scene.resolve(ConfirmCheckout, PricingMessage.CheckoutUnconfirmed());
    scene.expect(subscribeButton()).toBeDisabled(false);
  }),
);

it.effect("pricing: an overlay error paints React's inline message", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
    scene.expectMount(WatchComparison());
    scene.loaded("user", SIGNED_IN);
    scene.loaded("subscription", FREE_PLAN);

    scene.click(subscribeButton());
    scene.resolve(StartProCheckout, PricingMessage.StartedCheckout());
    scene.fireCustomEvent(CHECKOUT_EVENT, {
      detail: { event_type: "checkout.link_expired" },
    });

    scene
      .expect(Locator.text("That checkout link expired. Please try again."))
      .toExist();
    scene.expect(subscribeButton()).toBeDisabled(false);
  }),
);

it.effect("pricing: a failed session start shows its message and unlocks", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(PricingPageNoDeps, props);
    scene.expectMount(WatchComparison());
    scene.loaded("user", SIGNED_IN);
    scene.loaded("subscription", FREE_PLAN);

    scene.click(subscribeButton());
    scene.resolve(
      StartProCheckout,
      PricingMessage.CheckoutFailed({
        message: "Payments are not configured",
      }),
    );

    scene.expect(Locator.text("Payments are not configured")).toExist();
    scene.expect(subscribeButton()).toBeDisabled(false);
  }),
);

it.effect("pricing: Switch Plan explains itself instead of checking out", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(PricingPageNoDeps, props);
    story.loaded("user", SIGNED_IN);
    story.loaded("subscription", {
      is_subscribed: true,
      plan_type: "free",
      current_plan: { name: "Enterprise" },
      subscription: { status: "active" },
    });

    story.send(
      PricingMessage.PressedSubscribe({
        billingCycle: "monthly",
        viewerState: "subscribedElsewhere",
      }),
    );

    story.expectExact(NotifyToast);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      kind: "info",
      message:
        "Please cancel your current subscription before subscribing to a different plan",
    });
    assert.strictEqual(story.model.checkoutPhase, "idle");
    story.resolve(NotifyToast, Component.noop);
  }),
);
