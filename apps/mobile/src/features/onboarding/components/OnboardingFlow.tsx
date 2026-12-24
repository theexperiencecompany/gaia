import type { MascotLook } from "@gaia/shared/mascot/options";
import type { MascotActivity } from "@gaia/shared/mascot/state";
import { FIELD_NAMES } from "@gaia/shared/onboarding/questions";
import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { BackHandler, Keyboard, View } from "react-native";
import { Gesture, GestureDetector } from "react-native-gesture-handler";
import {
  useSafeAreaFrame,
  useSafeAreaInsets,
} from "react-native-safe-area-context";
import { createActor } from "@/features/mascot/lib/actor";
import { useFooterSpace } from "@/ui/FloatingFooter";
import { haptics } from "@/ui/haptics";
import type { TextInputRef } from "@/ui/SearchField";
import { themedStyles } from "@/ui/theme";
import { type Layout, layoutOf } from "../gaia-places";
import { useDressing } from "../hooks/useDressing";
import { useOnboardingFlow } from "../hooks/useOnboardingFlow";
import type { OnboardingPorts } from "../onboarding-ports";
import { ownWordsPromptAt } from "../own-words-prompt";
import { dressedForWork } from "../reactions";
import { RehearsalContext, useCue } from "../rehearsal";
import { type Stage, StageContext } from "../stage";
import { progressAt, type Step, stepBefore } from "../steps";
import type { Writing } from "../writing";
import { CurrentStep } from "./CurrentStep";
import { OnboardingGaia } from "./OnboardingGaia";
import { OnboardingHeader } from "./OnboardingHeader";
import { WritingBox } from "./WritingBox";

const EDGE_WIDTH = 28;
const SWIPE_DISTANCE = 60;
/** How far from GAIA a touch has it looking as far as it can. */
const FULL_LOOK = { x: 150, y: 220 };

type Flow = ReturnType<typeof useOnboardingFlow>;

/** What GAIA does on a step while nothing is happening. */
const RESTING: Partial<Record<Step, MascotActivity>> = {
  job: { state: "idle", mood: "curious" },
  source: { state: "idle", mood: "curious" },
  inbox: { state: "email" },
  chat: { state: "thinking" },
};

const clamp = (value: number) => Math.max(-1, Math.min(1, value));

/** The one GAIA's part: it rests in what the step asks of it, and answers what the person does. */
function useGaia(step: Step, isReady: boolean, layout: Layout) {
  const { slowness } = useContext(RehearsalContext);
  const [actor] = useState(() => createActor(slowness));
  useEffect(() => actor.stop, [actor]);
  useEffect(() => {
    if (!isReady) return;
    if (step === "hello")
      actor.react({ mood: "surprised", ms: 420 }, { mood: "happy", ms: 1080 });
    else actor.settleInto(RESTING[step] ?? { state: "idle" });
  }, [actor, step, isReady]);
  const { gaia } = layout;
  const react: Stage["react"] = (reaction, touch) => {
    actor.react(...(Array.isArray(reaction) ? reaction : [reaction]));
    if (touch)
      actor.lookAt({
        x: clamp((touch.pageX - gaia.x) / FULL_LOOK.x),
        y: clamp((touch.pageY - gaia.y) / FULL_LOOK.y),
      });
  };
  return { actor, react };
}

/** The job GAIA is dressed for: only while they talk about work. */
function workOn({ step, state }: Flow): string | null {
  if (step === "job") return state.draftChoice;
  if (step === "needs") return state.responses[FIELD_NAMES.PROFESSION] ?? null;
  return null;
}

interface OnboardingFlowProps {
  ports: OnboardingPorts;
  /** For a preview: the wardrobe is open already. */
  startsDressing?: boolean;
}

/** The whole of onboarding: GAIA in one place, one question at a time under it, to the first chat. */
export function OnboardingFlow({
  ports,
  startsDressing = false,
}: OnboardingFlowProps) {
  const styles = useStyles();
  const { width, height } = useSafeAreaFrame();
  const { top } = useSafeAreaInsets();
  const flow = useOnboardingFlow(ports);
  const { state, step, dispatch, unpass, answersSave, submission } = flow;
  const dressing = useDressing(ports, startsDressing);
  const isDressing = step === "customise" && dressing.draft !== null;
  const isSelling =
    step === "plan" &&
    state.preferencesPersisted &&
    ports.plan.state === "none" &&
    ports.planStore !== undefined;
  const scene = isDressing ? "wardrobe" : isSelling ? "paywall" : step;
  const layout = useMemo(
    () => layoutOf(scene, { width, height, insetTop: top }),
    [scene, width, height, top],
  );
  const { actor, react } = useGaia(step, flow.isReady, layout);
  const { own } = dressing;
  const worn = dressing.draft ?? own;
  const work = workOn(flow);
  const look = useMemo<MascotLook>(
    () => dressedForWork(isDressing ? worn : own, work),
    [isDressing, worn, own, work],
  );

  const input = useRef<TextInputRef>(null);
  const isPutAway = useRef(false);
  const [writing, setWriting] = useState<Writing | null>(null);
  const space = useFooterSpace();
  // The same functions for as long as this is open: the box closes when they change.
  const [box] = useState<Omit<Stage, "react">>(() => ({
    write: (next) => {
      isPutAway.current = false;
      setWriting(next);
    },
    stopWriting: () => setWriting(null),
    bringKeyboard: () => input.current?.focus(),
    putKeyboardAway: () => {
      isPutAway.current = true;
      Keyboard.dismiss();
    },
  }));
  const stage = useMemo<Stage>(() => ({ ...box, react }), [box, react]);

  const hasFailed =
    answersSave.status === "error" || submission.status === "error";
  useEffect(() => {
    if (hasFailed) haptics.error();
  }, [hasFailed]);

  const before = isDressing ? undefined : stepBefore(step);
  const canGoBack = before !== undefined;
  const goBack = () => {
    if (before === "inbox" || before === "customise") unpass(before);
    else if (before) dispatch({ type: "back" });
  };
  useCue("back", goBack);
  useEffect(() => {
    if (!before) return;
    const subscription = BackHandler.addEventListener(
      "hardwareBackPress",
      () => {
        goBack();
        return true;
      },
    );
    return () => subscription.remove();
  });
  const swipeBack = Gesture.Pan()
    .enabled(canGoBack)
    .hitSlop({ left: 0, width: EDGE_WIDTH })
    .activeOffsetX(12)
    .runOnJS(true)
    .onEnd(({ translationX }) => {
      if (translationX > SWIPE_DISTANCE) goBack();
    });

  if (!flow.isReady) return <View style={styles.root} />;
  return (
    <GestureDetector gesture={swipeBack}>
      <View testID="onboarding-screen" style={styles.root}>
        <StageContext.Provider value={stage}>
          <CurrentStep
            key={step}
            flow={flow}
            ports={ports}
            dressing={dressing}
            layout={layout}
          />
        </StageContext.Provider>
        <OnboardingGaia look={look} actor={actor} place={layout.gaia} />
        <OnboardingHeader
          email={ports.user.email}
          progress={progressAt(step)}
          isBare={isDressing}
          onBack={canGoBack ? goBack : undefined}
          onContactSupport={ports.onContactSupport}
          onSignOut={ports.onSignOut}
        />
        <WritingBox
          prompt={ownWordsPromptAt(state.questionIndex)}
          writing={writing}
          inputRef={input}
          space={space}
          onPutAway={box.putKeyboardAway}
          wasPutAway={() => isPutAway.current}
        />
      </View>
    </GestureDetector>
  );
}

const useStyles = themedStyles((colors) => ({
  root: { flex: 1, backgroundColor: colors.bg },
}));
