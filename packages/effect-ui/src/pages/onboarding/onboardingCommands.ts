import { Command, Component, Mount } from "@effect/ui";
import { Effect, Queue, Schema, Stream } from "effect";
import { Api, ApiError } from "../../services/Api";
import { browserTimezone } from "./onboardingCopy";
import { OnboardingMessage } from "./onboardingModel";
import { OnboardingUser, SubmitOnboardingResponse } from "./onboardingQueries";

/** React's one-second-ish intro beat, split into the scene's own durations. */
export class WaitSceneOne extends Command.Service<WaitSceneOne>()(
  "Onboarding/WaitSceneOne",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sleep("2 seconds").pipe(
      Effect.as(OnboardingMessage.AdvancedIntroScene({ scene: "2" })),
    ),
  );
}

export class WaitSceneTwo extends Command.Service<WaitSceneTwo>()(
  "Onboarding/WaitSceneTwo",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sleep("1550 millis").pipe(
      Effect.as(OnboardingMessage.AdvancedIntroScene({ scene: "3" })),
    ),
  );
}

export class WaitSceneThree extends Command.Service<WaitSceneThree>()(
  "Onboarding/WaitSceneThree",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sleep("80 millis").pipe(
      Effect.as(OnboardingMessage.HandedIntroOff()),
    ),
  );
}

export class WaitIntroExit extends Command.Service<WaitIntroExit>()(
  "Onboarding/WaitIntroExit",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sleep("900 millis").pipe(
      Effect.as(OnboardingMessage.FinishedIntro()),
    ),
  );
}

/** The PATCH body React sends; an empty other need is omitted. */
export const preferencesBody = (args: {
  readonly profession: string;
  readonly needs: readonly string[];
  readonly otherNeed: string;
}): string =>
  JSON.stringify({
    profession: args.profession,
    needs: args.needs,
    ...(args.otherNeed === "" ? {} : { other_need: args.otherNeed }),
  });

/** The final `POST /onboarding` body React sends. */
export const submitBody = (args: {
  readonly profession: string;
  readonly needs: readonly string[];
  readonly otherNeed: string;
  readonly timezone: string;
}): string =>
  JSON.stringify({
    profession: args.profession,
    needs: args.needs,
    ...(args.otherNeed === "" ? {} : { other_need: args.otherNeed }),
    timezone: args.timezone,
  });

export class SaveOnboardingPreferences extends Command.Service<SaveOnboardingPreferences>()(
  "Onboarding/SavePreferences",
  {
    args: {
      profession: Schema.String,
      needs: Schema.Array(Schema.String),
      otherNeed: Schema.String,
    },
    success: OnboardingMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({
        profession,
        needs,
        otherNeed,
      }: {
        readonly profession: string;
        readonly needs: readonly string[];
        readonly otherNeed: string;
      }) =>
        api
          .request(
            "/onboarding/preferences",
            {
              method: "PATCH",
              body: preferencesBody({ profession, needs, otherNeed }),
            },
            Schema.Struct({ success: Schema.Boolean }),
          )
          .pipe(
            Effect.match({
              onSuccess: () => OnboardingMessage.SucceededSavePreferences(),
              onFailure: (error) =>
                OnboardingMessage.FailedSavePreferences({
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

export class SubmitOnboarding extends Command.Service<SubmitOnboarding>()(
  "Onboarding/SubmitOnboarding",
  {
    args: {
      profession: Schema.String,
      needs: Schema.Array(Schema.String),
      otherNeed: Schema.String,
      timezone: Schema.String,
    },
    success: OnboardingMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({
        profession,
        needs,
        otherNeed,
        timezone,
      }: {
        readonly profession: string;
        readonly needs: readonly string[];
        readonly otherNeed: string;
        readonly timezone: string;
      }) =>
        api
          .request(
            "/onboarding",
            {
              method: "POST",
              body: submitBody({ profession, needs, otherNeed, timezone }),
            },
            SubmitOnboardingResponse,
          )
          .pipe(
            Effect.flatMap((response) => {
              if (!response.success) {
                return Effect.fail(
                  new ApiError({
                    status: 200,
                    message: "Failed to complete onboarding",
                  }),
                );
              }
              // React invalidates `GET /user/me` and lets the onboarding guard
              // land on the seeded conversation; read the processed user the
              // same way, then take its redirect.
              return api
                .request("/user/me", { method: "GET" }, OnboardingUser)
                .pipe(
                  Effect.match({
                    onSuccess: (user) => ({
                      conversationId:
                        user.onboarding?.getting_started_conversation_id ??
                        null,
                    }),
                    onFailure: () => ({ conversationId: null }),
                  }),
                );
            }),
            Effect.map(({ conversationId }) => {
              if (typeof window !== "undefined") {
                window.location.replace(
                  conversationId === null ? "/c" : `/c/${conversationId}`,
                );
              }
              return OnboardingMessage.SucceededSubmitOnboarding({
                conversationId,
              });
            }),
            Effect.match({
              onSuccess: (message) => message,
              onFailure: (error) =>
                OnboardingMessage.FailedSubmitOnboarding({
                  message: error.message,
                }),
            }),
          );
    }),
  );
}

export class DevSkipOnboarding extends Command.Service<DevSkipOnboarding>()(
  "Onboarding/DevSkip",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request(
            "/onboarding",
            {
              method: "POST",
              body: JSON.stringify({
                profession: "engineering",
                needs: ["inbox", "engineering_prs"],
                timezone: browserTimezone(),
              }),
            },
            Schema.Struct({ success: Schema.Boolean }),
          )
          .pipe(
            Effect.flatMap((response) =>
              response.success
                ? Effect.sync(() => {
                    if (typeof window !== "undefined") {
                      window.location.assign("/c");
                    }
                    return OnboardingMessage.SucceededDevSkip();
                  })
                : Effect.fail(
                    new ApiError({
                      status: 200,
                      message: "Dev skip failed",
                    }),
                  ),
            ),
            Effect.match({
              onSuccess: (message) => message,
              onFailure: (error) =>
                OnboardingMessage.FailedDevSkip({ message: error.message }),
            }),
          );
    }),
  );
}

export class HandOffToReactOnboarding extends Command.Service<HandOffToReactOnboarding>()(
  "Onboarding/HandOffToReact",
  { success: OnboardingMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.sync(() => {
      if (typeof window !== "undefined") {
        window.location.replace("/onboarding");
      }
      return OnboardingMessage.HandedOffToReact();
    }),
  );
}

export const MeasureComposer = Mount.makeStream(
  "Onboarding/MeasureComposer",
  {},
  (node: HTMLElement) =>
    Stream.callback<{ readonly height: number }>((queue) => {
      const emit = () =>
        Queue.offerUnsafe(queue, {
          height: node.getBoundingClientRect().height,
        });

      return Effect.gen(function* () {
        yield* Effect.acquireRelease(
          Effect.sync(() => {
            if (typeof ResizeObserver === "undefined") return null;
            const observer = new ResizeObserver(() => emit());
            observer.observe(node);
            return observer;
          }),
          (observer) => Effect.sync(() => observer?.disconnect()),
        );
        emit();
        yield* Effect.never;
      });
    }),
);

/** The intro's per-character and per-word reveal, as the React variants run it. */
export const AnimateIntroScene = Mount.make(
  "Onboarding/AnimateIntroScene",
  { args: { kind: Schema.Literals(["char", "word"]) } },
  (node: HTMLElement, { kind }) =>
    Effect.sync(() => {
      if (
        typeof window === "undefined" ||
        typeof node.animate !== "function" ||
        window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ) {
        return Component.noop;
      }
      const items = Array.from(
        node.querySelectorAll<HTMLElement>("[data-intro-item]"),
      );
      items.forEach((item, index) => {
        const isChar = kind === "char";
        const delay = isChar
          ? Number(item.dataset.introIndex ?? index) * 25
          : index * 100;
        item.animate(
          [
            {
              opacity: 0,
              transform: `translateY(${isChar ? 16 : 8}px)`,
              filter: `blur(${isChar ? 9 : 8}px)`,
            },
            { opacity: 1, transform: "translateY(0px)", filter: "blur(0px)" },
          ],
          {
            duration: isChar ? 900 : 600,
            delay,
            easing: isChar
              ? "cubic-bezier(0.22,1,0.36,1)"
              : "cubic-bezier(0.16,1,0.3,1)",
            fill: "both",
          },
        );
      });
      return Component.noop;
    }),
);
