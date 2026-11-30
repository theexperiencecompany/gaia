import { HtmlLocator, HtmlScene } from "@effect/ui/html/testing";
import { Locator, Story } from "@effect/ui/testing";
import { assert, it } from "@effect/vitest";
import { Effect } from "effect";
import {
  LOGIN_COPY,
  MIN_PASSWORD_LENGTH,
  PASSWORD_TOO_SHORT,
  SIGNUP_COPY,
} from "../src/pages/auth/authContent";
import {
  DesktopLoginMessage,
  DesktopLoginPageNoDeps,
} from "../src/pages/auth/DesktopLoginPage";
import {
  CopyResetCommand,
  LocalLogin,
  LoginMessage,
  LoginPageNoDeps,
  requestLocalLogin,
  WatchResetEscape,
} from "../src/pages/auth/LoginPage";
import { RedirectLoaderNoDeps } from "../src/pages/auth/RedirectLoader";
import {
  LocalSignup,
  requestLocalSignup,
  SignupMessage,
  SignupPageNoDeps,
} from "../src/pages/auth/SignupPage";
import { ConnectPageNoDeps } from "../src/pages/connect/ConnectPage";
import {
  ProfileMessage,
  ProfilePageNoDeps,
} from "../src/pages/profile/ProfilePage";
import { ApiError, type ApiShape } from "../src/services/Api";

/**
 * The public auth, profile and connect pages. The auth forms talk to
 * `POST /auth/login` and `POST /auth/signup` through `LocalLogin` and
 * `LocalSignup`; their stories read the issued Command's args and resolve it
 * with the message the API would produce, and their request functions run
 * against a fake `ApiShape` to pin the path, body and redirect. The profile
 * page is the one page with a query, so its three trees (pending, failed,
 * loaded) each get a test.
 */

const LOGIN_PROPS = { timeOfDay: "day" as const };
const SIGNUP_PROPS = {
  invite: null,
  mode: "member" as const,
  timeOfDay: "day" as const,
};

interface Recorded {
  readonly path: string;
  readonly init: RequestInit;
}

/** An `ApiShape` that records each request and answers through `handler`. */
const fakeApi = (
  handler: (
    path: string,
    init: RequestInit,
  ) => Effect.Effect<unknown, ApiError>,
): { readonly api: ApiShape; readonly requests: Recorded[] } => {
  const requests: Recorded[] = [];
  return {
    requests,
    api: {
      request: <A>(
        path: string,
        init: RequestInit,
      ): Effect.Effect<A, ApiError> =>
        Effect.suspend(() => {
          requests.push({ path, init });
          return handler(path, init).pipe(Effect.map((value) => value as A));
        }),
    },
  };
};

/** Replaces `window.location.assign` for the effect under test. */
const withRedirects = <A, E>(effect: Effect.Effect<A, E>) =>
  Effect.acquireUseRelease(
    Effect.sync(() => {
      const urls: string[] = [];
      const previous = Object.getOwnPropertyDescriptor(globalThis, "window");
      Object.defineProperty(globalThis, "window", {
        configurable: true,
        value: { location: { assign: (url: string) => urls.push(url) } },
      });
      return { previous, urls };
    }),
    (stub) => effect.pipe(Effect.map((value) => ({ urls: stub.urls, value }))),
    ({ previous }) =>
      Effect.sync(() => {
        if (previous === undefined) {
          Reflect.deleteProperty(globalThis, "window");
        } else {
          Object.defineProperty(globalThis, "window", previous);
        }
      }),
  );

const sessionUser = {
  user: { email: "ada@heygaia.io", user_id: "user-1" },
};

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
    // The optimizer's 128x37 box, so the card and the rows under it land on
    // React's pixels rather than the source file's slightly different ratio.
    scene
      .expect(Locator.attr("src", "/images/logos/text_w_logo_white.webp"))
      .toHaveAttribute("style", "width:120px;height:calc(120px * 37 / 128)");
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

it.effect("login: submitting posts the trimmed address and the password", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(LoginPageNoDeps, LOGIN_PROPS);

    story.send(LoginMessage.UpdatedEmail({ value: "  ada@heygaia.io " }));
    story.send(LoginMessage.UpdatedPassword({ value: "correct-horse" }));
    story.send(LoginMessage.PressedSubmit());

    story.expectExact(LocalLogin);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      email: "ada@heygaia.io",
      password: "correct-horse",
    });
    assert.isTrue(story.model.submitting);

    story.resolve(
      LocalLogin,
      LoginMessage.FailedLogin({ message: LOGIN_COPY.invalidCredentials }),
    );
    assert.isFalse(story.model.submitting);
    assert.strictEqual(story.model.error, LOGIN_COPY.invalidCredentials);
  }),
);

it.effect("login: a submit while one is in flight sends nothing", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(LoginPageNoDeps, LOGIN_PROPS);
    story.given({
      copied: false,
      email: "ada@heygaia.io",
      error: "",
      password: "correct-horse",
      resetHelpOpen: false,
      revealed: false,
      submitting: true,
    });

    story.send(LoginMessage.PressedSubmit());

    assert.lengthOf(story.pending, 0);
  }),
);

it.effect("login: an empty trimmed address never reaches the API", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(LoginPageNoDeps, LOGIN_PROPS);

    story.send(LoginMessage.UpdatedEmail({ value: "   " }));
    story.send(LoginMessage.UpdatedPassword({ value: "correct-horse" }));
    story.send(LoginMessage.PressedSubmit());

    assert.isFalse(story.model.submitting);
    story.expectNone();
  }),
);

it.effect("login: the request body, the session response and /c", () =>
  Effect.gen(function* () {
    const fake = fakeApi(() => Effect.succeed(sessionUser));

    const { urls, value } = yield* withRedirects(
      requestLocalLogin(fake.api, {
        email: "ada@heygaia.io",
        password: "correct-horse",
      }),
    );

    assert.deepStrictEqual(value, { _tag: "SucceededLogin" });
    assert.deepStrictEqual(urls, ["/c"]);

    const request = fake.requests[0];
    if (request === undefined) throw new Error("expected a login request");
    assert.strictEqual(request.path, "/auth/login");
    assert.strictEqual(request.init.method, "POST");
    assert.deepStrictEqual(JSON.parse(String(request.init.body)), {
      email: "ada@heygaia.io",
      password: "correct-horse",
    });
  }),
);

it.effect(
  "login: a 401 paints React's rejection copy, other failures the generic copy",
  () =>
    Effect.gen(function* () {
      const rejected = fakeApi(() =>
        Effect.fail(new ApiError({ status: 401, message: "unauthorized" })),
      );
      const unavailable = fakeApi(() =>
        Effect.fail(new ApiError({ status: 503, message: "offline" })),
      );

      const first = yield* requestLocalLogin(rejected.api, {
        email: "ada@heygaia.io",
        password: "wrong",
      });
      const second = yield* requestLocalLogin(unavailable.api, {
        email: "ada@heygaia.io",
        password: "wrong",
      });

      assert.deepStrictEqual(first, {
        _tag: "FailedLogin",
        message: LOGIN_COPY.invalidCredentials,
      });
      assert.deepStrictEqual(second, {
        _tag: "FailedLogin",
        message: LOGIN_COPY.genericError,
      });
    }),
);

it.effect("login: the reset modal opens, copies and closes", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LoginPageNoDeps, LOGIN_PROPS);

    scene.expect(HtmlLocator.role("dialog")).toHaveCount(0);
    scene.click(HtmlLocator.role("button", { name: "Forgot password?" }));

    scene.expect(Locator.tag("header")).toHaveText(LOGIN_COPY.resetTitle);
    scene.expect(Locator.text(LOGIN_COPY.resetCommand)).toExist();
    scene.expect(Locator.text(LOGIN_COPY.resetFootnote)).toExist();
    scene.expectMount(WatchResetEscape());
    scene
      .expect(HtmlLocator.role("button", { name: "Copy to clipboard" }))
      .toExist();

    scene.click(HtmlLocator.role("button", { name: "Copy to clipboard" }));
    scene.expectExact(CopyResetCommand);
    scene.resolve(CopyResetCommand, LoginMessage.CopiedReset());
    scene.expect(HtmlLocator.role("button", { name: "Copied" })).toExist();

    scene.click(HtmlLocator.role("button", { name: "Close" }));
    scene.expect(HtmlLocator.role("dialog")).toHaveCount(0);
  }),
);

it.effect("login: the submitting form disables its fields and button", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(LoginPageNoDeps, LOGIN_PROPS);
    scene.given(
      {
        copied: false,
        email: "ada@heygaia.io",
        error: "",
        password: "correct-horse",
        resetHelpOpen: false,
        revealed: false,
        submitting: true,
      },
      {},
    );

    scene
      .expect(HtmlLocator.placeholder("you@example.com"))
      .toHaveAttribute("disabled");
    scene.expect(Locator.attr("type", "password")).toHaveAttribute("disabled");
    scene
      .expect(Locator.attr("data-loading", "true"))
      .toHaveAttribute("disabled");
    scene.expect(Locator.attr("aria-label", "Loading")).toExist();
    scene.expect(Locator.text(LOGIN_COPY.submit)).toExist();
  }),
);

it.effect(
  "signup: the member form keeps its three fields and description",
  () =>
    Effect.gen(function* () {
      const scene = yield* HtmlScene.make(SignupPageNoDeps, SIGNUP_PROPS);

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
      ...SIGNUP_PROPS,
      mode: "closed",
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
    const story = yield* Story.make(SignupPageNoDeps, SIGNUP_PROPS);

    story.send(SignupMessage.UpdatedEmail({ value: "ada@heygaia.io" }));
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
    story.expectExact(LocalSignup);
    story.resolve(LocalSignup, SignupMessage.SucceededSignup());
  }),
);

it.effect("signup: submitting posts the trimmed form and the invite", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SignupPageNoDeps, {
      ...SIGNUP_PROPS,
      invite: "invite-token",
    });

    story.send(SignupMessage.UpdatedName({ value: "  Ada Lovelace  " }));
    story.send(SignupMessage.UpdatedEmail({ value: " ada@heygaia.io " }));
    story.send(SignupMessage.UpdatedPassword({ value: "correct-horse" }));
    story.send(SignupMessage.PressedSubmit());

    story.expectExact(LocalSignup);
    assert.deepStrictEqual(story.pending[0]?.command.args, {
      email: "ada@heygaia.io",
      invite: "invite-token",
      name: "  Ada Lovelace  ",
      password: "correct-horse",
      redirectTo: "/c",
    });
    assert.isTrue(story.model.submitting);

    story.resolve(LocalSignup, SignupMessage.SucceededSignup());
  }),
);

it.effect("signup: the first account is sent to /setup", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SignupPageNoDeps, {
      ...SIGNUP_PROPS,
      mode: "first_account",
    });

    story.send(SignupMessage.UpdatedEmail({ value: "ada@heygaia.io" }));
    story.send(SignupMessage.UpdatedPassword({ value: "correct-horse" }));
    story.send(SignupMessage.PressedSubmit());

    story.expectExact(LocalSignup);
    const args = story.pending[0]?.command.args;
    if (args === undefined) throw new Error("expected a pending LocalSignup");
    assert.strictEqual(
      (args as { readonly redirectTo: string }).redirectTo,
      "/setup",
    );

    story.resolve(LocalSignup, SignupMessage.SucceededSignup());
  }),
);

it.effect("signup: a submit while one is in flight sends nothing", () =>
  Effect.gen(function* () {
    const story = yield* Story.make(SignupPageNoDeps, SIGNUP_PROPS);
    story.given({
      email: "ada@heygaia.io",
      error: "",
      name: "",
      password: "correct-horse",
      registrationClosed: false,
      revealed: false,
      submitting: true,
    });

    story.send(SignupMessage.PressedSubmit());

    assert.lengthOf(story.pending, 0);
  }),
);

it.effect("signup: Enter from the password field submits the form", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SignupPageNoDeps, SIGNUP_PROPS);

    scene.type(HtmlLocator.placeholder("Optional"), "Ada Lovelace");
    scene.type(HtmlLocator.placeholder("you@example.com"), "ada@heygaia.io");
    scene.type(Locator.attr("type", "password"), "correct-horse");
    scene.submit(Locator.attr("type", "password"));

    scene.expectExact(LocalSignup);
    scene.resolve(LocalSignup, SignupMessage.SucceededSignup());
  }),
);

it.effect(
  "signup: the request body drops an empty name and a null invite",
  () =>
    Effect.gen(function* () {
      const fake = fakeApi(() => Effect.succeed(sessionUser));

      const { urls } = yield* withRedirects(
        requestLocalSignup(fake.api, {
          email: "ada@heygaia.io",
          invite: null,
          name: "   ",
          password: "correct-horse",
          redirectTo: "/c",
        }),
      );

      assert.deepStrictEqual(urls, ["/c"]);
      const request = fake.requests[0];
      if (request === undefined) throw new Error("expected a signup request");
      assert.strictEqual(request.path, "/auth/signup");
      assert.strictEqual(request.init.method, "POST");
      assert.deepStrictEqual(JSON.parse(String(request.init.body)), {
        email: "ada@heygaia.io",
        password: "correct-horse",
      });
    }),
);

it.effect("signup: the first account's success goes to /setup", () =>
  Effect.gen(function* () {
    const fake = fakeApi(() => Effect.succeed(sessionUser));

    const { urls } = yield* withRedirects(
      requestLocalSignup(fake.api, {
        email: "ada@heygaia.io",
        invite: null,
        name: "Ada Lovelace",
        password: "correct-horse",
        redirectTo: "/setup",
      }),
    );

    assert.deepStrictEqual(urls, ["/setup"]);
  }),
);

it.effect(
  "signup: closed registration and a spent invite keep their messages",
  () =>
    Effect.gen(function* () {
      const closed = fakeApi(() =>
        Effect.fail(
          new ApiError({
            status: 403,
            message: JSON.stringify({
              code: "registration_closed",
              message: "Signing up here needs an invite",
            }),
          }),
        ),
      );
      const invite = fakeApi(() =>
        Effect.fail(
          new ApiError({
            status: 403,
            message: JSON.stringify({
              code: "invite_invalid",
              message: "Invite is invalid",
            }),
          }),
        ),
      );
      const other = fakeApi(() =>
        Effect.fail(
          new ApiError({
            status: 422,
            message: JSON.stringify({ message: "Password is too long" }),
          }),
        ),
      );

      const args = {
        email: "ada@heygaia.io",
        invite: null,
        name: "Ada Lovelace",
        password: "correct-horse",
        redirectTo: "/c" as const,
      };

      assert.deepStrictEqual(yield* requestLocalSignup(closed.api, args), {
        _tag: "ClosedRegistration",
      });
      assert.deepStrictEqual(yield* requestLocalSignup(invite.api, args), {
        _tag: "InvalidInvite",
      });
      assert.deepStrictEqual(yield* requestLocalSignup(other.api, args), {
        _tag: "FailedSignup",
        message: "Password is too long",
      });
    }),
);

it.effect("signup: closed registration repaints the notice in place", () =>
  Effect.gen(function* () {
    const scene = yield* HtmlScene.make(SignupPageNoDeps, SIGNUP_PROPS);

    scene.type(HtmlLocator.placeholder("you@example.com"), "ada@heygaia.io");
    scene.type(Locator.attr("type", "password"), "correct-horse");
    scene.click(HtmlLocator.role("button", { name: "Create account" }));
    scene.resolve(LocalSignup, SignupMessage.ClosedRegistration());

    scene
      .expect(HtmlLocator.role("heading", { name: "Create your account" }))
      .toExist();
    scene.expect(Locator.text(SIGNUP_COPY.closedNotice)).toExist();
    scene.expect(Locator.tag("form")).toHaveCount(0);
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
