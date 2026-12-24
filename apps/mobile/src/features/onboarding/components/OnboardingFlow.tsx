import { DEFAULT_MASCOT, type MascotLook } from "@gaia/shared/mascot/options";
import type { MascotActivity } from "@gaia/shared/mascot/state";
import { FIELD_NAMES } from "@gaia/shared/onboarding/questions";
import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { BackHandler, Keyboard, View } from "react-native";
import { Gesture, GestureDetector } from "react-native-gesture-handler";
import {
  useSafeAreaFrame,
  useSafeAreaInsets,
} from "react-native-safe-area-context";
import { PaymentStep } from "@/features/billing/PaymentStep";
import { createActor } from "@/features/mascot/lib/actor";
import { useFooterSpace } from "@/ui/FloatingFooter";
import { haptics } from "@/ui/haptics";
import { MainButton } from "@/ui/MainButton";
import type { TextInputRef } from "@/ui/SearchField";
import { themedStyles } from "@/ui/theme";
import { examplesFor } from "../example-notifications";
import { type Layout, layoutOf } from "../gaia-places";
import { useAsking } from "../hooks/useAsking";
import { useOnboardingFlow } from "../hooks/useOnboardingFlow";
import type { OnboardingPorts } from "../onboarding-ports";
import { ownWordsPromptAt } from "../own-words-prompt";
import { dressedForWork, REACTIONS } from "../reactions";
import { RehearsalContext, useCue } from "../rehearsal";
import { type Stage, StageContext } from "../stage";
import { progressAt, type Step, stepBefore } from "../steps";
import { WORDS } from "../words";
import type { Writing } from "../writing";
import { InboxStep } from "./InboxStep";
import { OnboardingGaia } from "./OnboardingGaia";
import { OnboardingHeader } from "./OnboardingHeader";
import { JobStep, NeedsStep, SourceStep } from "./QuestionSteps";
import { ReachStep } from "./ReachStep";
import { StepFrame } from "./StepFrame";
import { WaitingStep } from "./WaitingStep";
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

interface StepProps {
  flow: Flow;
  ports: OnboardingPorts;
  titleTop: number;
  react: Stage["react"];
}

/** Saving the answers and knowing the plan, both behind them on a normal connection. */
function PlanStep({
  flow: { state, answersSave },
  ports,
  titleTop,
}: StepProps) {
  const planCheck = useAsking(ports.plan.check);
  if (!state.preferencesPersisted) {
    const hasFailed = answersSave.status === "error";
    return (
      <WaitingStep
        titleTop={titleTop}
        title={hasFailed ? WORDS.saving.failed : WORDS.saving.title}
        line={hasFailed ? WORDS.saving.failedLine : WORDS.saving.line}
        retry={
          hasFailed
            ? {
                label: WORDS.saving.retry,
                testID: "onboarding-save-retry",
                onPress: answersSave.retry,
              }
            : undefined
        }
      />
    );
  }
  if (ports.plan.state === "none")
    return (
      <PaymentStep
        titleTop={titleTop}
        planCheck={planCheck}
        onSignOut={ports.onSignOut}
        onContactSupport={ports.onContactSupport}
      />
    );
  const hasFailed = ports.plan.state === "failed" && !planCheck.isWaiting;
  return (
    <WaitingStep
      titleTop={titleTop}
      title={hasFailed ? WORDS.plan.failed : WORDS.plan.checking}
      line={hasFailed ? WORDS.plan.failedLine : WORDS.plan.checkingLine}
      retry={
        hasFailed
          ? {
              label: WORDS.plan.retry,
              testID: "onboarding-check-plan",
              onPress: planCheck.ask,
            }
          : undefined
      }
    />
  );
}

/** The first chat being set up: once by itself, and again only when they ask. */
function ChatStep({ flow: { submission }, titleTop }: StepProps) {
  const hasAsked = useRef(false);
  const { submit, status } = submission;
  useEffect(() => {
    if (hasAsked.current) return;
    hasAsked.current = true;
    submit();
  }, [submit]);
  const hasFailed = status === "error";
  return (
    <WaitingStep
      titleTop={titleTop}
      title={hasFailed ? WORDS.chat.failed : WORDS.chat.title}
      line={hasFailed ? WORDS.chat.failedLine : WORDS.chat.line}
      slowLine={WORDS.chat.slow}
      retry={
        hasFailed
          ? {
              label: WORDS.chat.retry,
              testID: "onboarding-finish",
              onPress: submit,
            }
          : undefined
      }
    />
  );
}

/** What stands under GAIA on each step. */
function CurrentStep(props: StepProps) {
  const { flow, ports, titleTop, react } = props;
  const { state, dispatch } = flow;
  const question = { titleTop, state, dispatch };
  switch (flow.step) {
    case "hello":
      return (
        <StepFrame
          titleTop={titleTop}
          title={WORDS.hello.title(ports.firstName)}
          line={WORDS.hello.line}
          footer={
            <MainButton
              testID="onboarding-hello"
              label={WORDS.hello.go}
              onPress={() => {
                react(REACTIONS.met);
                flow.meet();
              }}
            />
          }
        />
      );
    case "job":
      return <JobStep {...question} />;
    case "needs":
      return <NeedsStep {...question} />;
    case "source":
      return <SourceStep {...question} />;
    case "inbox":
      return (
        <InboxStep
          titleTop={titleTop}
          inbox={ports.inbox}
          onDone={() => flow.pass("inbox")}
        />
      );
    case "plan":
      return <PlanStep {...props} />;
    case "reach":
      return (
        <ReachStep
          titleTop={titleTop}
          reach={ports.reach}
          name={ports.mascot?.name ?? DEFAULT_MASCOT.name}
          examples={examplesFor(
            state.selectedNeeds,
            state.otherNeed.trim() !== "",
          )}
          onDone={() => flow.pass("reach")}
        />
      );
    case "chat":
      return <ChatStep {...props} />;
  }
}

/** The job GAIA is dressed for: only while they talk about work. */
function workOn({ step, state }: Flow): string | null {
  if (step === "job") return state.draftChoice;
  if (step === "needs") return state.responses[FIELD_NAMES.PROFESSION] ?? null;
  return null;
}

/** The whole of onboarding: GAIA in one place, one question at a time under it, to the first chat. */
export function OnboardingFlow({ ports }: { ports: OnboardingPorts }) {
  const styles = useStyles();
  const { width, height } = useSafeAreaFrame();
  const { top } = useSafeAreaInsets();
  const flow = useOnboardingFlow(ports);
  const { state, step, dispatch, unpass, answersSave, submission } = flow;
  const layout = useMemo(
    () => layoutOf(step, { width, height, insetTop: top }),
    [step, width, height, top],
  );
  const { actor, react } = useGaia(step, flow.isReady, layout);
  const own = ports.mascot ?? DEFAULT_MASCOT;
  const work = workOn(flow);
  const look = useMemo<MascotLook>(
    () => dressedForWork(own, work),
    [own, work],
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

  const before = stepBefore(step);
  const canGoBack = before !== undefined;
  const goBack = () => {
    if (before === "inbox") unpass("inbox");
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
            titleTop={layout.titleTop}
            react={react}
          />
        </StageContext.Provider>
        <OnboardingGaia look={look} actor={actor} place={layout.gaia} />
        <OnboardingHeader
          email={ports.user.email}
          progress={progressAt(step)}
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
