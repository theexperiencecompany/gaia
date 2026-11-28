import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  MIN_PASSWORD_LENGTH,
  PASSWORD_TOO_SHORT,
  SIGNUP_COPY,
} from "../src/pages/auth/authContent";
import {
  DesktopLoginMessage,
  DesktopLoginPageNoDeps,
} from "../src/pages/auth/DesktopLoginPage";
import { LoginMessage, LoginPageNoDeps } from "../src/pages/auth/LoginPage";
import { RedirectLoaderNoDeps } from "../src/pages/auth/RedirectLoader";
import { SignupMessage, SignupPageNoDeps } from "../src/pages/auth/SignupPage";
import { ConnectPageNoDeps } from "../src/pages/connect/ConnectPage";
import {
  ProfileMessage,
  ProfilePageNoDeps,
} from "../src/pages/profile/ProfilePage";
import { ApiError } from "../src/services/Api";

/**
 * The public auth, profile and connect pages' resting trees, which are what
 * the pixel gate compares. The auth forms are painted, not wired, so the tests
 * drive what local state does own: the reveal toggle, the signup password
 * check, the desktop server-form toggle, and the card's flip. The profile page
 * is the one page with a query, so its three trees (pending, failed, loaded)
 * each get a test.
 */

const LOGIN_PROPS = { timeOfDay: "day" as const };

it.effect("login: the shell, the wallpaper and the form landmarks", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LoginPageNoDeps, LOGIN_PROPS);

    scene
      .expect(
        Locator.attr(
          "class",
          "relative flex min-h-screen w-full items-center justify-center",
        ),
      )
      .toExist();
    scene
      .expect(HtmlLocator.role("heading", { name: "Welcome back", level: 1 }))
      .toHaveAttribute(
        "class",
        "mb-1 text-center text-2xl font-semibold text-white",
      );
    scene
      .expect(Locator.text("Sign in to your self-hosted GAIA instance."))
      .toExist();
    scene
      .expect(Locator.attr("src", "/images/logos/text_w_logo_white.webp"))
      .toHaveAttribute("width", "120");
    scene
      .expect(Locator.attr("src", "/images/wallpapers/swiss.webp"))
      .toExist();
    scene.expect(Locator.attr("src", "/images/wallpapers/swiss.png")).toExist();
    scene
      .expect(Locator.tag("form"))
      .toHaveAttribute("class", "flex flex-col gap-4");
  }),
);

it.effect("login: the fields, the reset action and the signup link", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LoginPageNoDeps, LOGIN_PROPS);

    const email = scene.expect(HtmlLocator.placeholder("you@example.com"));
    email.toHaveValue("");
    email.toHaveAttribute("type", "email");
    email.toHaveAttribute("autocomplete", "email");
    email.toHaveAttribute("required");
    email.toHaveAccessibleName("Email");

    const password = scene.expect(Locator.attr("type", "password"));
    password.toHaveValue("");
    password.toHaveAttribute("autocomplete", "current-password");
    password.toHaveAttribute("required");
    password.toHaveAccessibleName("Password");
    scene.expect(Locator.text("At least 8 characters")).toHaveCount(0);

    scene
      .expect(HtmlLocator.role("button", { name: "Forgot password?" }))
      .toHaveAttribute("type", "button");
    scene
      .expect(HtmlLocator.role("button", { name: "Sign in" }))
      .toHaveAttribute("type", "submit");

    scene
      .expect(HtmlLocator.role("link", { name: "Need an account? Sign up" }))
      .toHaveAttribute("href", "/signup");

    // No request has failed, so no error row paints.
    scene.expect(Locator.attr("role", "alert")).toHaveCount(0);
  }),
);

it.effect("login: the reveal toggle swaps the password field's type", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LoginPageNoDeps, LOGIN_PROPS);

    scene.expect(Locator.attr("type", "password")).toExist();
    scene.click(HtmlLocator.role("button", { name: "Show password" }));

    scene.expect(Locator.attr("type", "password")).toHaveCount(0);
    scene
      .expect(Locator.attr("type", "text"))
      .toHaveAttribute("id", "login-password");
    scene
      .expect(HtmlLocator.role("button", { name: "Hide password" }))
      .toExist();
  }),
);

it.effect("login: typing fills the controlled fields", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(LoginPageNoDeps, LOGIN_PROPS);

    story.send(LoginMessage.UpdatedEmail({ value: "ada@heygaia.io" }));
    story.send(LoginMessage.UpdatedPassword({ value: "secret" }));

    assert.strictEqual(story.model.email, "ada@heygaia.io");
    assert.strictEqual(story.model.password, "secret");
    // `onSubmit` has nothing to do until the auth call is wired.
    story.send(LoginMessage.PressedSubmit());
    assert.isFalse(story.model.revealed);
    story.expectNone();
  }),
);

it.effect(
  "signup: the member form keeps its three fields and description",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(SignupPageNoDeps, {
        mode: "member",
        timeOfDay: "day",
      });

      scene
        .expect(
          HtmlLocator.role("heading", {
            name: "Create your account",
            level: 1,
          }),
        )
        .toExist();
      scene.expect(Locator.text("Join this GAIA instance.")).toExist();
      scene
        .expect(HtmlLocator.placeholder("Optional"))
        .toHaveAccessibleName("Name");
      scene
        .expect(HtmlLocator.placeholder("you@example.com"))
        .toHaveAttribute("autocomplete", "email");
      scene.expect(Locator.text("At least 8 characters")).toExist();
      scene
        .expect(HtmlLocator.role("button", { name: "Create account" }))
        .toHaveAttribute("type", "submit");
    }),
);

it.effect("signup: a closed instance paints the invite notice instead", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SignupPageNoDeps, {
      mode: "closed",
      timeOfDay: "day",
    });

    scene
      .expect(
        HtmlLocator.role("heading", { name: "Sign-ups are closed", level: 1 }),
      )
      .toExist();
    scene.expect(Locator.text(SIGNUP_COPY.closedSubtitle)).toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "flex items-center gap-2 rounded-xl bg-amber-400/10 px-3 py-2 text-sm text-amber-400",
        ),
      )
      .toHaveText(SIGNUP_COPY.closedNotice);
    scene
      .expect(HtmlLocator.role("link", { name: "Sign in instead" }))
      .toHaveAttribute("href", "/login");
    scene.expect(Locator.tag("form")).toHaveCount(0);
  }),
);

it.effect("signup: a short password raises React's own message", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SignupPageNoDeps, {
      mode: "member",
      timeOfDay: "day",
    });

    story.send(
      SignupMessage.UpdatedPassword({
        value: "short".slice(0, MIN_PASSWORD_LENGTH - 1),
      }),
    );
    story.send(SignupMessage.PressedSubmit());
    assert.strictEqual(story.model.error, PASSWORD_TOO_SHORT);

    story.send(
      SignupMessage.UpdatedPassword({
        value: "long-enough",
      }),
    );
    story.send(SignupMessage.PressedSubmit());
    assert.strictEqual(story.model.error, "");
    story.expectNone();
  }),
);

it.effect("desktop login: the cloud screen and its two actions", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DesktopLoginPageNoDeps, {
      isSelfHosted: false,
      serverFormReason: null,
    });

    scene
      .expect(
        Locator.attr(
          "class",
          "flex min-h-screen w-full items-center justify-center bg-black",
        ),
      )
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Welcome to GAIA Desktop",
          level: 1,
        }),
      )
      .toExist();
    scene.expect(Locator.text("Sign in to your account to continue")).toExist();
    scene
      .expect(Locator.attr("src", "/images/screenshots/desktop_dock.png"))
      .toHaveAttribute("class", "rounded-2xl");
    scene
      .expect(HtmlLocator.role("button", { name: "Open Login in Browser" }))
      .toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Use my own server" }))
      .toHaveAttribute("type", "button");
    scene
      .expect(
        Locator.text(
          "By signing in, you agree to our Terms of Service and Privacy Policy",
        ),
      )
      .toExist();
    scene.expect(Locator.attr("aria-label", "Loading")).toHaveCount(0);
  }),
);

it.effect("desktop login: a self-hosted server paints the spinner", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DesktopLoginPageNoDeps, {
      isSelfHosted: true,
      serverFormReason: null,
    });

    scene.expect(Locator.attr("aria-label", "Loading")).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Open Login in Browser" }))
      .toHaveCount(0);
    scene
      .expect(HtmlLocator.role("button", { name: "Use my own server" }))
      .toHaveCount(0);
  }),
);

it.effect("desktop login: the server form opens from the toggle", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DesktopLoginPageNoDeps, {
      isSelfHosted: false,
      serverFormReason: null,
    });

    scene
      .expect(HtmlLocator.placeholder("https://gaia.example.com"))
      .toHaveCount(0);
    scene.click(HtmlLocator.role("button", { name: "Use my own server" }));

    const address = scene.expect(
      HtmlLocator.placeholder("https://gaia.example.com"),
    );
    address.toHaveAttribute("autocomplete", "url");
    address.toHaveAttribute("required");
    address.toHaveAccessibleName("Server address");
    scene
      .expect(Locator.text("The address you open GAIA in your browser."))
      .toHaveCount(0);
    scene
      .expect(Locator.text("The address you open GAIA at in your browser."))
      .toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Connect" }))
      .toHaveAttribute("type", "submit");
    scene
      .expect(HtmlLocator.role("button", { name: "Use my own server" }))
      .toHaveCount(0);
  }),
);

it.effect("desktop login: a requested server form starts open", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(DesktopLoginPageNoDeps, {
      isSelfHosted: false,
      serverFormReason: "choose",
    });

    scene.expect(HtmlLocator.placeholder("https://gaia.example.com")).toExist();
    scene
      .expect(HtmlLocator.role("button", { name: "Open Login in Browser" }))
      .toExist();
  }),
);

it.effect("desktop login: the address field is local state", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(DesktopLoginPageNoDeps, {
      isSelfHosted: false,
      serverFormReason: "choose",
    });

    story.send(
      DesktopLoginMessage.UpdatedAddress({ value: "https://gaia.example.com" }),
    );
    assert.strictEqual(story.model.address, "https://gaia.example.com");
    story.send(DesktopLoginMessage.PressedConnect());
    assert.isTrue(story.model.showServerForm);
    assert.strictEqual(story.model.error, "");
    story.expectNone();
  }),
);

it.effect("redirect loader: the spinner and the label", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(RedirectLoaderNoDeps, {
      timeOfDay: "night",
    });

    scene.expect(Locator.text("Redirecting you...")).toExist();
    scene
      .expect(Locator.attr("src", "/images/logos/logo.webp"))
      .toHaveAttribute("alt", "GAIA");
    scene
      .expect(Locator.attr("src", "/images/wallpapers/swiss_night.webp"))
      .toExist();
  }),
);

const PROFILE_CARD = {
  account_number: 42,
  house: "greenvale",
  member_since: "March 2024",
  name: "Ada Lovelace",
  overlay_color: "#00bbff",
  overlay_opacity: 40,
  personality_phrase: "Curious about everything",
  user_bio: "I like engines and mathematics.",
};

it.effect("profile: the pending read paints the skeleton", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ProfilePageNoDeps, {
      cardId: "sample-profile",
    });
    scene.keepPending("card");

    scene
      .expect(HtmlLocator.role("heading", { name: "GAIA Profile", level: 1 }))
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "group relative overflow-hidden bg-content3 dark:bg-content2 pointer-events-none before:opacity-100 before:absolute before:inset-0 before:-translate-x-full before:border-t before:border-content4/30 before:bg-gradient-to-r before:from-transparent before:via-content4 dark:before:via-default-700/10 before:to-transparent after:opacity-100 after:absolute after:inset-0 after:-z-10 after:bg-content3 dark:after:bg-content2 data-[loaded=true]:pointer-events-auto data-[loaded=true]:overflow-visible data-[loaded=true]:!bg-transparent data-[loaded=true]:before:opacity-0 data-[loaded=true]:before:-z-10 data-[loaded=true]:before:animate-none data-[loaded=true]:after:opacity-0 before:animate-shimmer transition-background !duration-300 h-[500px] w-[350px] rounded-2xl",
        ),
      )
      .toExist();
    scene
      .expect(
        Locator.attr(
          "class",
          "flex min-h-screen flex-col items-center justify-center bg-black",
        ),
      )
      .toExist();
  }),
);

it.effect(
  "profile: the loaded card paints every field and the share action",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(ProfilePageNoDeps, {
        cardId: "sample-profile",
      });
      scene.loaded("card", PROFILE_CARD);

      scene
        .expect(
          HtmlLocator.role("heading", {
            name: "Ada Lovelace - GAIA Profile",
            level: 1,
          }),
        )
        .toHaveAttribute("class", "sr-only");
      scene.expect(Locator.text("Ada Lovelace")).toExist();
      scene.expect(Locator.text("Curious about everything")).toExist();
      scene.expect(Locator.text("User #42")).toExist();
      scene.expect(Locator.text("March 2024")).toExist();
      scene.expect(Locator.text("I like engines and mathematics.")).toExist();
      scene
        .expect(
          Locator.attr(
            "style",
            "width:400px;height:600px;background-color:#211799;background-image:url(/images/wallpapers/holo/greenvale.jpg);background-size:cover;background-repeat:no-repeat;background-position:center;border-radius:5% / 3.5%;position:relative;overflow:hidden;display:inline-block;vertical-align:middle;transform:rotateX(0deg) rotateY(0deg);transition:1s",
          ),
        )
        .toExist();
      // The card's own button plus the unnamed share action.
      scene.expect(Locator.tag("button")).toHaveCount(2);
    }),
);

it.effect("profile: a failed read paints React's not-found copy", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ProfilePageNoDeps, {
      cardId: "sample-profile",
    });
    scene.loadFailed(
      "card",
      new ApiError({ status: 404, message: "Not found" }),
    );

    scene.expect(Locator.text("Card not found")).toExist();
    scene.expect(Locator.tag("button")).toHaveCount(0);
  }),
);

it.effect("profile: the card flips on press", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(ProfilePageNoDeps, {
      cardId: "sample-profile",
    });
    story.loaded("card", PROFILE_CARD);

    story.send(ProfileMessage.PressedCard());
    assert.isTrue(story.model.flipped);

    story.send(ProfileMessage.PressedCard());
    assert.isFalse(story.model.flipped);
    story.expectNone();
  }),
);

it.effect("connect: a code paints the form that spends it", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ConnectPageNoDeps, {
      action: "http://localhost:8000/api/v1/integrations/connect-link",
      code: "abc123",
      invalidLinkMessage: "That connect link has expired.",
    });

    scene
      .expect(
        Locator.attr(
          "class",
          "flex min-h-screen items-center justify-center bg-black p-4",
        ),
      )
      .toExist();
    scene
      .expect(
        HtmlLocator.role("heading", {
          name: "Connect your integration",
          level: 1,
        }),
      )
      .toExist();
    scene
      .expect(Locator.tag("form"))
      .toHaveAttribute(
        "action",
        "http://localhost:8000/api/v1/integrations/connect-link",
      );
    scene.expect(Locator.tag("form")).toHaveAttribute("method", "post");
    scene
      .expect(Locator.attr("type", "hidden"))
      .toHaveAttribute("value", "abc123");
    scene
      .expect(HtmlLocator.role("button", { name: "Continue" }))
      .toHaveAttribute("type", "submit");
    scene.expect(Locator.text("That connect link has expired.")).toHaveCount(0);
  }),
);

it.effect("connect: an expired link paints the route's message", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(ConnectPageNoDeps, {
      action: "http://localhost:8000/api/v1/integrations/connect-link",
      code: "",
      invalidLinkMessage: "That connect link has expired.",
    });

    scene.expect(Locator.text("That connect link has expired.")).toExist();
    scene.expect(Locator.tag("form")).toHaveCount(0);
    scene
      .expect(Locator.attr("class", "mx-auto mb-5 h-12 w-12 text-primary"))
      .toExist();
  }),
);
