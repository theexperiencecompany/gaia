import {
  ANSWERS_SAVE_FAILED_MESSAGE,
  ANSWERS_SAVING_LABEL,
  FINISH_RETRY_LABEL,
} from "@gaia/shared/onboarding/copy";
import { questions } from "@gaia/shared/onboarding/questions";
import { getMessages } from "@gaia/shared/onboarding/state/messages";
import {
  questionRevealKey,
  selectPaceDone,
  usePaceStore,
} from "@gaia/shared/onboarding/state/paceStore";
import { type ReactNode, useEffect, useRef } from "react";
import {
  ActivityIndicator,
  BackHandler,
  Keyboard,
  KeyboardAvoidingView,
  Pressable,
  ScrollView,
  StyleSheet,
  View,
} from "react-native";
import { Gesture, GestureDetector } from "react-native-gesture-handler";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { UserBubble } from "@/features/chat/components/chat/UserBubble";
import { haptics } from "@/ui/haptics";
import { colors } from "@/ui/theme";
import { useOnboardingFlow } from "../hooks/useOnboardingFlow";
import type { OnboardingPorts } from "../onboarding-ports";
import { FinishTray, finishTurn, PlanTray, planTurn } from "./ClosingSteps";
import { OnboardingButton } from "./OnboardingButton";
import { OnboardingIntro } from "./OnboardingIntro";
import { OnboardingTopBar } from "./OnboardingTopBar";
import { PacedTurn } from "./PacedTurn";
import { QuestionTray } from "./QuestionTray";
import { Tray } from "./Tray";

/** iPad reads better in a column than across the glass. */
const MAX_WIDTH = 560;
const EDGE_WIDTH = 28;
const SWIPE_DISTANCE = 60;

type Flow = ReturnType<typeof useOnboardingFlow>;

interface Step {
  /** Names GAIA's latest turn, which must have landed before the tray shows. */
  revealKey: string;
  thread: ReactNode;
  tray: ReactNode;
}

function questionStep(flow: Flow, firstName: string | undefined): Step {
  const { state, dispatch, answersSave } = flow;
  const isAnswered = state.questionIndex >= questions.length;
  const hasFailed = isAnswered && answersSave.status === "error";
  const asked = questions[state.questionIndex]?.id;
  const thread = getMessages({ ...state, firstName }).map((message) =>
    message.type === "user" ? (
      <UserBubble
        key={message.id}
        text={message.content}
        withPrev={false}
        withNext={false}
      />
    ) : (
      <PacedTurn
        key={message.id}
        lines={message.lines}
        revealKey={questionRevealKey(message.id)}
        isHistory={message.id !== asked}
      />
    ),
  );
  if (!isAnswered)
    return {
      revealKey: questionRevealKey(asked ?? ""),
      thread,
      tray: <QuestionTray state={state} dispatch={dispatch} />,
    };
  const last = questions[questions.length - 1];
  return {
    revealKey: hasFailed ? "save-failed" : questionRevealKey(last?.id ?? ""),
    thread: (
      <>
        {thread}
        {hasFailed ? (
          <PacedTurn
            lines={[ANSWERS_SAVE_FAILED_MESSAGE]}
            revealKey="save-failed"
          />
        ) : (
          <ActivityIndicator
            accessibilityLabel={ANSWERS_SAVING_LABEL}
            color={colors.text}
            style={styles.saving}
          />
        )}
      </>
    ),
    tray: hasFailed ? (
      <Tray
        footer={
          <OnboardingButton
            testID="onboarding-save-retry"
            label={FINISH_RETRY_LABEL}
            onPress={answersSave.retry}
          />
        }
      />
    ) : null,
  };
}

function planStep({
  plan,
  onSignOut,
  onContactSupport,
}: OnboardingPorts): Step {
  const lines = planTurn(plan);
  const revealKey = `plan-${plan.state}`;
  return {
    revealKey,
    thread: lines ? (
      <PacedTurn key={revealKey} lines={lines} revealKey={revealKey} />
    ) : (
      <ActivityIndicator
        accessibilityLabel="Checking your plan"
        color={colors.text}
        style={styles.saving}
      />
    ),
    tray: lines ? (
      <PlanTray
        plan={plan}
        onSignOut={onSignOut}
        onContactSupport={onContactSupport}
      />
    ) : null,
  };
}

function finishStep({ submission }: Flow): Step {
  // Success only hands over to the chat, so it says what sending said.
  const said = submission.status === "success" ? "pending" : submission.status;
  const revealKey = `finish-${said}`;
  return {
    revealKey,
    thread: (
      <PacedTurn
        key={revealKey}
        lines={finishTurn(submission)}
        revealKey={revealKey}
      />
    ),
    tray: <FinishTray submission={submission} />,
  };
}

function stepOf(flow: Flow, ports: OnboardingPorts): Step {
  if (flow.stage === "payment") return planStep(ports);
  if (flow.stage === "chat") return finishStep(flow);
  return questionStep(flow, ports.firstName);
}

/** The whole of onboarding on one screen: GAIA's side above, the person's below. */
export function OnboardingFlow({ ports }: { ports: OnboardingPorts }) {
  const insets = useSafeAreaInsets();
  const flow = useOnboardingFlow(ports);
  const { state, stage, dispatch, answersSave, submission } = flow;
  const step = stepOf(flow, ports);
  const hasLanded = usePaceStore(selectPaceDone(step.revealKey));
  const scroll = useRef<ScrollView>(null);

  const hasFailed =
    answersSave.status === "error" || submission.status === "error";
  useEffect(() => {
    if (hasFailed) haptics.error();
  }, [hasFailed]);

  const canGoBack =
    stage === "questions" &&
    state.questionIndex > 0 &&
    state.questionIndex < questions.length;
  const goBack = () => {
    Keyboard.dismiss();
    dispatch({ type: "back" });
  };
  useEffect(() => {
    if (!canGoBack) return;
    const subscription = BackHandler.addEventListener(
      "hardwareBackPress",
      () => {
        Keyboard.dismiss();
        dispatch({ type: "back" });
        return true;
      },
    );
    return () => subscription.remove();
  }, [canGoBack, dispatch]);
  const swipeBack = Gesture.Pan()
    .enabled(canGoBack)
    .hitSlop({ left: 0, width: EDGE_WIDTH })
    .activeOffsetX(12)
    .runOnJS(true)
    .onEnd(({ translationX }) => {
      if (translationX > SWIPE_DISTANCE) goBack();
    });

  if (!flow.isReady) return <View style={styles.root} />;
  if (flow.needsIntro) return <OnboardingIntro onDone={flow.finishIntro} />;

  const stepNumber =
    stage === "questions"
      ? Math.min(state.questionIndex + 1, questions.length)
      : questions.length + (stage === "payment" ? 1 : 2);

  return (
    <GestureDetector gesture={swipeBack}>
      <View
        testID="onboarding-screen"
        style={[styles.root, { paddingTop: insets.top }]}
      >
        <KeyboardAvoidingView style={styles.column} behavior="padding">
          <OnboardingTopBar
            user={ports.user}
            step={stepNumber}
            onBack={canGoBack ? goBack : undefined}
            onSignOut={ports.onSignOut}
          />
          <ScrollView
            ref={scroll}
            style={styles.thread}
            contentContainerStyle={styles.threadContent}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
            onContentSizeChange={() => scroll.current?.scrollToEnd()}
            onLayout={() => scroll.current?.scrollToEnd({ animated: false })}
          >
            <Pressable
              accessible={false}
              style={styles.turns}
              onPress={() => {
                Keyboard.dismiss();
                usePaceStore.getState().markDone(step.revealKey);
              }}
            >
              {step.thread}
            </Pressable>
          </ScrollView>
          {hasLanded ? step.tray : null}
        </KeyboardAvoidingView>
      </View>
    </GestureDetector>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  column: {
    flex: 1,
    width: "100%",
    maxWidth: MAX_WIDTH,
    alignSelf: "center",
  },
  thread: { flex: 1 },
  threadContent: { flexGrow: 1 },
  turns: { flexGrow: 1, gap: 12, paddingVertical: 16 },
  saving: { alignSelf: "flex-start", marginLeft: 24 },
});
