import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  ContactMessage,
  ContactPageNoDeps,
  MountTurnstile,
  SubmitContactRequest,
  SubmitSignedInContactRequest,
} from "../src/pages/marketing/ContactPage";
import {
  CONTACT_EMAIL_LINKS,
  CONTACT_FORM_MESSAGES,
  CONTACT_SOCIAL_LINKS,
  TOAST_MESSAGES,
} from "../src/pages/marketing/contactContent";
import {
  resetTurnstile,
  turnstileToken,
} from "../src/pages/marketing/turnstile";

/**
 * `/contact`'s resting tree is what the pixel gate compares, so the first
 * tests pin the route's landmarks, every sidebar link and the form fields'
 * attributes. The rest drive the visitor form the way the page does: the
 * email field's inline error, the submit hook's validation messages, and the
 * public request's success and failure.
 *
 * The no-key branch is the gate's environment: `NEXT_PUBLIC_TURNSTILE_SITE_KEY`
 * is unset, so React paints the same alert and disables the submit.
 */

const props = {
  turnstileSiteKey: "",
  initialType: "",
  initialTitle: "",
  initialDescription: "",
};

const initialModel = {
  email: "",
  name: "",
  type: "",
  title: "",
  description: "",
  emailTouched: false,
  submitting: false,
  notice: "",
  noticeKind: "none" as const,
};

const EMAIL = HtmlLocator.placeholder("Where we should reply");
const TITLE = HtmlLocator.placeholder("Brief description of your request");
const DESCRIPTION = HtmlLocator.placeholder(
  "Please provide detailed information about your request...",
);

// A visitor's session read answers 401 in the app; here it stays unsettled,
// which paints the same empty-user record and keeps the visitor form.
it.effect("resting render: the hero, sidebar and form landmarks", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ContactPageNoDeps, props);
    scene.keepPending("user");

    scene
      .expect(
        Locator.attr(
          "class",
          "flex min-h-screen w-full flex-col items-center justify-center bg-linear-to-b from-zinc-900 to-black px-4 py-16 sm:px-6 lg:px-8",
        ),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "Contact us", level: 1 }))
      .toHaveAttribute(
        "class",
        "font-serif text-4xl sm:text-6xl lg:text-8xl font-light tracking-tight text-balance",
      );
    scene
      .expect(
        Locator.text(
          "Get in touch with our team for support, feature requests, or general inquiries.",
        ),
      )
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "mt-16 grid w-full max-w-5xl gap-10 md:grid-cols-[250px_1fr]",
        ),
      )
      .toExist();
    scene
      .expect(Locator.attr("class", "border-zinc-800 md:border-r md:pr-10"))
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Send us a message",
          level: 2,
        }),
      )
      .toHaveAttribute("id", "inquiries-heading");
    scene
      .expect(Locator.tag("form"))
      .toHaveAttribute("aria-labelledby", "inquiries-heading");
  }),
);

it.effect("resting render: every sidebar link keeps its href and target", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ContactPageNoDeps, props);
    scene.keepPending("user");

    scene.expect(Locator.text("Get in Touch")).toExist();
    scene.expect(Locator.text("Socials")).toExist();

    for (const link of CONTACT_EMAIL_LINKS) {
      const anchor = scene.expect(
        HtmlLocator.role("link", { name: link.label }),
      );
      anchor.toHaveAttribute("href", link.href);
      if (link.external === true) {
        anchor.toHaveAttribute("target", "_blank");
        anchor.toHaveAttribute("rel", "noopener noreferrer");
      } else {
        anchor.toHaveAttribute("target", false);
      }
    }

    for (const link of CONTACT_SOCIAL_LINKS) {
      scene
        .expect(HtmlLocator.role("link", { name: link.ariaLabel }))
        .toHaveAttribute("href", link.href);
    }

    // The glyphs are decorative: React passes aria-hidden on the email icons
    // and the brand marks set it themselves.
    scene
      .expect(
        Locator.attr(
          "class",
          "text-muted-foreground inline-flex items-center gap-2 text-foreground-500 hover:underline",
        ),
      )
      .toHaveCount(CONTACT_EMAIL_LINKS.length);
  }),
);

it.effect("resting render: the form's fields are empty and labelled", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ContactPageNoDeps, props);
    scene.keepPending("user");

    scene.expect(EMAIL).toHaveValue("");
    scene.expect(EMAIL).toHaveAttribute("type", "email");
    scene.expect(EMAIL).toHaveAttribute("autocomplete", "email");
    scene.expect(EMAIL).toHaveAttribute("required");
    scene.expect(EMAIL).toHaveAccessibleName("Email");

    scene
      .expect(HtmlLocator.placeholder("Optional"))
      .toHaveAttribute("maxlength", "100");
    scene.expect(TITLE).toHaveAttribute("maxlength", "200");
    scene.expect(TITLE).toHaveAttribute("required");
    scene.expect(TITLE).toHaveAccessibleName("Title");

    scene.expect(DESCRIPTION).toHaveAttribute("rows", "4");
    scene.expect(DESCRIPTION).toHaveAttribute("maxlength", "2000");
    scene.expect(DESCRIPTION).toHaveAccessibleName("Description");

    const type = scene.expect(
      HtmlLocator.role("combobox", { name: "Request Type" }),
    );
    type.toHaveValue("");
    scene.expect(Locator.text("Select a request type")).toExist();

    // React's resting state without a Turnstile key: the alert replaces the
    // widget and the submit is disabled.
    scene
      .expect(HtmlLocator.role("alert"))
      .toHaveText(CONTACT_FORM_MESSAGES.NOT_CONFIGURED);
    scene.expect(HtmlLocator.role("button", { name: "Submit" })).toBeDisabled();
    scene.expect(Locator.attr("id", "cf-turnstile")).toHaveCount(0);
  }),
);

it.effect(
  "with a Turnstile key the widget mount stays and the submit is enabled",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(ContactPageNoDeps, {
        ...props,
        turnstileSiteKey: "1x00000000000000000000AA",
      });
      scene.keepPending("user");

      // The React `Turnstile` renders this container even before the
      // challenge paints; its zero-height box keeps the form's gap.
      scene.expect(Locator.attr("id", "cf-turnstile")).toExist();
      // The widget is the real one, mounted into that box.
      scene.expectMount(
        MountTurnstile({ siteKey: "1x00000000000000000000AA" }),
      );
      scene
        .expect(Locator.text(CONTACT_FORM_MESSAGES.NOT_CONFIGURED))
        .toHaveCount(0);
      scene
        .expect(HtmlLocator.role("button", { name: "Submit" }))
        .toBeDisabled(false);
    }),
);

it.effect("the route's presets fill the type, title and description", () =>
  Effect.gen(function* () {
    const title = "Printer jams on duplex";
    const description =
      "The office printer jams every time I print double-sided.";
    const scene = yield* HtmlScene.make(ContactPageNoDeps, {
      ...props,
      initialType: "support",
      initialTitle: title,
      initialDescription: description,
    });
    scene.keepPending("user");

    scene
      .expect(HtmlLocator.role("combobox", { name: "Request Type" }))
      .toHaveValue("support");
    scene.expect(Locator.text("Support Request")).toExist();
    scene.expect(TITLE).toHaveValue(title);
    scene.expect(DESCRIPTION).toHaveValue(description);
  }),
);

it.effect("an unknown ?type= preset does not select a request type", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ContactPageNoDeps, {
      ...props,
      initialType: "nope",
    });
    story.keepPending("user");

    assert.strictEqual(story.model.type, "");
  }),
);

it.effect("the email field paints its inline error once edited", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ContactPageNoDeps, props);
    scene.keepPending("user");

    scene.type(EMAIL, "not-an-email");
    scene.expect(Locator.text(CONTACT_FORM_MESSAGES.INVALID_EMAIL)).toExist();
    scene.expect(EMAIL).toHaveAttribute("aria-invalid", "true");
    scene.expect(Locator.attr("data-has-helper", "true")).toExist();

    scene.type(EMAIL, "ada@heygaia.io");
    scene.expect(EMAIL).toHaveAttribute("aria-invalid", false);
    scene
      .expect(Locator.text(CONTACT_FORM_MESSAGES.INVALID_EMAIL))
      .toHaveCount(0);
  }),
);

it.effect("the submit hook rejects a short title and a short description", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ContactPageNoDeps, props);
    story.keepPending("user");

    story
      .send(ContactMessage.UpdatedEmail({ value: "ada@heygaia.io" }))
      .send(ContactMessage.UpdatedType({ value: "support" }))
      .send(ContactMessage.UpdatedTitle({ value: "Hi" }))
      .send(
        ContactMessage.UpdatedDescription({
          value: "The printer jams every time I print double-sided.",
        }),
      )
      .send(ContactMessage.PressedSubmit());

    assert.strictEqual(story.model.notice, TOAST_MESSAGES.TITLE_TOO_SHORT);
    assert.strictEqual(story.model.noticeKind, "error");
    assert.isFalse(story.model.submitting);
    story.expectNone();

    story
      .send(
        ContactMessage.UpdatedTitle({
          value: "Printer jams on duplex",
        }),
      )
      .send(ContactMessage.UpdatedDescription({ value: "It jams." }))
      .send(ContactMessage.PressedSubmit());

    assert.strictEqual(
      story.model.notice,
      TOAST_MESSAGES.DESCRIPTION_TOO_SHORT,
    );
    story.expectNone();
  }),
);

it.effect("an incomplete form raises the hook's missing-fields message", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ContactPageNoDeps, props);
    story.keepPending("user");

    story.send(ContactMessage.UpdatedEmail({ value: "ada@heygaia.io" }));
    story.send(ContactMessage.PressedSubmit());

    assert.strictEqual(story.model.notice, TOAST_MESSAGES.VALIDATION_ERROR);
    story.expectNone();
  }),
);

it.effect("submitting issues the public request and clears on success", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ContactPageNoDeps, props);
    story.keepPending("user");
    const title = "Printer jams on duplex";
    const description =
      "The office printer jams every time I print double-sided.";

    story
      .send(ContactMessage.UpdatedEmail({ value: " ada@heygaia.io " }))
      .send(ContactMessage.UpdatedName({ value: "Ada" }))
      .send(ContactMessage.UpdatedType({ value: "feature" }))
      .send(ContactMessage.UpdatedTitle({ value: ` ${title} ` }))
      .send(ContactMessage.UpdatedDescription({ value: description }))
      .send(ContactMessage.PressedSubmit());

    story.expectExact(SubmitContactRequest);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      type: "feature",
      title,
      description,
      email: "ada@heygaia.io",
      name: "Ada",
    });
    assert.isTrue(story.model.submitting);
    assert.strictEqual(story.model.notice, "");

    story.resolve(
      SubmitContactRequest,
      ContactMessage.SucceededRequest({
        message: `${TOAST_MESSAGES.SUCCESS} Ticket ID: SUP-42`,
      }),
    );

    assert.deepStrictEqual(story.model, {
      ...initialModel,
      notice: `${TOAST_MESSAGES.SUCCESS} Ticket ID: SUP-42`,
      noticeKind: "success",
    });
  }),
);

it.effect("the form's submit button sends the filled request", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ContactPageNoDeps, {
      ...props,
      turnstileSiteKey: "1x00000000000000000000AA",
    });
    scene.keepPending("user");
    scene.expectMount(MountTurnstile({ siteKey: "1x00000000000000000000AA" }));
    const title = "Printer jams on duplex";
    const description =
      "The office printer jams every time I print double-sided.";

    scene.type(EMAIL, "ada@heygaia.io");
    scene.type(TITLE, title);
    scene.type(DESCRIPTION, description);
    scene.change(
      HtmlLocator.role("combobox", { name: "Request Type" }),
      "support",
    );
    scene.click(HtmlLocator.role("button", { name: "Submit" }));

    scene.expectExact(SubmitContactRequest);
    assert.deepStrictEqual(scene.pending[0]?.command.args, {
      type: "support",
      title,
      description,
      email: "ada@heygaia.io",
      name: "",
    });

    // React's `isSubmitting` swaps the label and disables the button.
    scene
      .expect(HtmlLocator.role("button", { name: "Submitting..." }))
      .toBeDisabled();
    scene.expect(HtmlLocator.role("status")).toHaveCount(0);

    scene.resolve(
      SubmitContactRequest,
      ContactMessage.SucceededRequest({
        message: TOAST_MESSAGES.SUCCESS,
      }),
    );
    scene.expect(HtmlLocator.role("status")).toHaveText(TOAST_MESSAGES.SUCCESS);
    scene.expect(EMAIL).toHaveValue("");
  }),
);

it.effect(
  "a failed submission keeps the fields and shows the API's message",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(ContactPageNoDeps, props);
      story.keepPending("user");
      const message =
        "We could not verify that you are human. Reload the page and try again.";

      story
        .send(ContactMessage.UpdatedEmail({ value: "ada@heygaia.io" }))
        .send(ContactMessage.UpdatedType({ value: "support" }))
        .send(ContactMessage.UpdatedTitle({ value: "Printer jams on duplex" }))
        .send(
          ContactMessage.UpdatedDescription({
            value: "The office printer jams every time I print double-sided.",
          }),
        )
        .send(ContactMessage.PressedSubmit());

      story.expectExact(SubmitContactRequest);
      story.resolve(
        SubmitContactRequest,
        ContactMessage.FailedRequest({ message }),
      );

      assert.isFalse(story.model.submitting);
      assert.strictEqual(story.model.notice, message);
      assert.strictEqual(story.model.noticeKind, "error");
      assert.strictEqual(story.model.email, "ada@heygaia.io");
      assert.strictEqual(story.model.title, "Printer jams on duplex");
    }),
);

it.effect(
  "a landed request restores the route's presets, as resetForm does",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(ContactPageNoDeps, {
        ...props,
        initialType: "support",
        initialTitle: "Printer jams on duplex",
        initialDescription:
          "The office printer jams every time I print double-sided.",
      });
      story.keepPending("user");

      story
        .send(ContactMessage.UpdatedEmail({ value: "ada@heygaia.io" }))
        .send(ContactMessage.UpdatedName({ value: "Ada" }))
        .send(ContactMessage.UpdatedTitle({ value: "Changed title" }))
        .send(ContactMessage.PressedSubmit());

      story.expectExact(SubmitContactRequest);
      assert.deepStrictEqual(story.pending[0]?.command.args, {
        type: "support",
        title: "Changed title",
        description: "The office printer jams every time I print double-sided.",
        email: "ada@heygaia.io",
        name: "Ada",
      });

      story.resolve(
        SubmitContactRequest,
        ContactMessage.SucceededRequest({ message: TOAST_MESSAGES.SUCCESS }),
      );

      assert.strictEqual(story.model.email, "");
      assert.strictEqual(story.model.name, "");
      assert.strictEqual(story.model.title, "Printer jams on duplex");
      assert.strictEqual(story.model.type, "support");
    }),
);

it.effect(
  "a signed-in sender gets the session form without Email, Name or Turnstile",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(ContactPageNoDeps, props);
      scene.loaded("user", {
        user_id: "user-1",
        email: "ada@heygaia.io",
      });

      scene.expect(EMAIL).toHaveCount(0);
      scene.expect(HtmlLocator.placeholder("Optional")).toHaveCount(0);
      scene.expect(Locator.text("Email", { exact: true })).toHaveCount(0);
      scene.expect(Locator.attr("id", "cf-turnstile")).toHaveCount(0);
      scene.expect(HtmlLocator.role("alert")).toHaveCount(0);

      // No bot check to satisfy: the submit is enabled without a site key.
      scene
        .expect(HtmlLocator.role("button", { name: "Submit" }))
        .toBeDisabled(false);
      scene.expect(TITLE).toExist();
      scene.expect(DESCRIPTION).toExist();
    }),
);

it.effect("the signed-in form submits through the session route", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ContactPageNoDeps, props);
    scene.loaded("user", { user_id: "user-1", email: "ada@heygaia.io" });
    const title = "Printer jams on duplex";
    const description =
      "The office printer jams every time I print double-sided.";

    scene.change(
      HtmlLocator.role("combobox", { name: "Request Type" }),
      "support",
    );
    scene.type(TITLE, title);
    scene.type(DESCRIPTION, description);
    scene.click(HtmlLocator.role("button", { name: "Submit" }));

    scene.expectExact(SubmitSignedInContactRequest);
    assert.deepStrictEqual(scene.pending[0]?.command.args, {
      type: "support",
      title,
      description,
    });
    scene
      .expect(HtmlLocator.role("button", { name: "Submitting..." }))
      .toBeDisabled();

    scene.resolve(
      SubmitSignedInContactRequest,
      ContactMessage.SucceededRequest({ message: TOAST_MESSAGES.SUCCESS }),
    );
    scene.expect(HtmlLocator.role("status")).toHaveText(TOAST_MESSAGES.SUCCESS);
    scene.expect(TITLE).toHaveValue("");
  }),
);

it.effect(
  "a signed-in sender skips the email check the visitor form enforces",
  () =>
    Effect.gen(function* () {
      const story = yield* Story.make(ContactPageNoDeps, props);
      story.loaded("user", { user_id: "user-1", email: "ada@heygaia.io" });

      story
        .send(ContactMessage.UpdatedType({ value: "feature" }))
        .send(ContactMessage.UpdatedTitle({ value: "Printer jams on duplex" }))
        .send(
          ContactMessage.UpdatedDescription({
            value: "The office printer jams every time I print double-sided.",
          }),
        )
        .send(ContactMessage.PressedSubmit());

      story.expectExact(SubmitSignedInContactRequest);
      assert.strictEqual(story.model.submitting, true);
      assert.strictEqual(story.model.emailTouched, false);

      story.resolve(
        SubmitSignedInContactRequest,
        ContactMessage.SucceededRequest({ message: TOAST_MESSAGES.SUCCESS }),
      );
      assert.strictEqual(story.model.notice, TOAST_MESSAGES.SUCCESS);
      assert.strictEqual(story.model.noticeKind, "success");
    }),
);

// ---------------------------------------------------------------------------
// Turnstile
// ---------------------------------------------------------------------------

interface StubApi {
  readonly getResponse: () => string | undefined;
  readonly reset: () => void;
  readonly render: () => string;
}

/** Points the page's Turnstile adapter at a stub, or at nothing. */
const useTurnstile = (stub: StubApi | undefined): void => {
  Object.assign(globalThis, { turnstile: stub });
};

it("the token is read when the form submits", async () => {
  const resets: string[] = [];
  useTurnstile({
    getResponse: () => "tok-1",
    reset: () => resets.push("reset"),
    render: () => "widget-1",
  });

  assert.strictEqual(await turnstileToken(), "tok-1");

  // Tokens are single-use: the widget is cleared for the next submit.
  resetTurnstile();
  assert.deepStrictEqual(resets, ["reset"]);
  useTurnstile(undefined);
});

it("waits out a challenge that is still solving", async () => {
  let reads = 0;
  useTurnstile({
    getResponse: () => (reads++ < 2 ? undefined : "tok-late"),
    reset: () => undefined,
    render: () => "widget-1",
  });

  assert.strictEqual(await turnstileToken(2_000), "tok-late");
  assert.isAtLeast(reads, 3);
  useTurnstile(undefined);
});

it("no widget means no token instead of a request without proof", async () => {
  useTurnstile(undefined);

  let refused = false;
  try {
    await turnstileToken();
  } catch {
    refused = true;
  }
  assert.isTrue(refused);
});
