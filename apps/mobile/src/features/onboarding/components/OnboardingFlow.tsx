import {
  ANSWERS_SAVE_FAILED_MESSAGE,
  ANSWERS_SAVING_LABEL,
  FINISH_RETRY_LABEL,
  PLAN_CHECK_FAILED_MESSAGE,
} from "@gaia/shared/onboarding/copy";
import { questions } from "@gaia/shared/onboarding/questions";
import { getMessages } from "@gaia/shared/onboarding/state/messages";
import { questionRevealKey } from "@gaia/shared/onboarding/state/paceStore";
import { type ReactNode, useEffect } from "react";
import {
  ActivityIndicator,
  BackHandler,
  Keyboard,
  KeyboardAvoidingView,
  StyleSheet,
  View,
} from "react-native";
import { Gesture, GestureDetector } from "react-native-gesture-handler";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { PaymentStep } from "@/features/billing/PaymentStep";
import { UserBubble } from "@/features/chat/components/chat/UserBubble";
import { haptics } from "@/ui/haptics";
import { colors } from "@/ui/theme";
import { useOnboardingFlow } from "../hooks/useOnboardingFlow";
import type { OnboardingPorts } from "../onboarding-ports";
import { FinishTray, finishTurn } from "./FinishTray";
import { OnboardingButton } from "./OnboardingButton";
import { OnboardingIntro } from "./OnboardingIntro";
import { OnboardingTopBar } from "./OnboardingTopBar";
import { PacedTurn } from "./PacedTurn";
import { QuestionTray } from "./QuestionTray";
import { StepBody } from "./StepBody";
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

/** Until the plan is known, neither the plan step nor the chat is right. */
function planCheckStep({ plan }: OnboardingPorts): Step {
  const hasFailed = plan.state === "failed";
  return {
    revealKey: "plan-check-failed",
    thread: hasFailed ? (
      <PacedTurn
        lines={[PLAN_CHECK_FAILED_MESSAGE]}
        revealKey="plan-check-failed"
      />
    ) : (
      <ActivityIndicator
        accessibilityLabel="Checking your plan"
        color={colors.text}
        style={styles.saving}
      />
    ),
    tray: hasFailed ? (
      <Tray
        footer={
          <OnboardingButton
            testID="onboarding-check-plan"
            label={FINISH_RETRY_LABEL}
            isBusy={plan.isChecking}
            onPress={plan.check}
          />
        }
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
  if (flow.stage === "payment") return planCheckStep(ports);
  if (flow.stage === "chat") return finishStep(flow);
  return questionStep(flow, ports.firstName);
}

/** The whole of onboarding on one screen: GAIA's side above, the person's below. */
export function OnboardingFlow({ ports }: { ports: OnboardingPorts }) {
  const insets = useSafeAreaInsets();
  const flow = useOnboardingFlow(ports);
  const { state, stage, dispatch, answersSave, submission } = flow;
  const step = stepOf(flow, ports);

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
          {stage === "payment" && ports.plan.state === "none" ? (
            <PaymentStep
              plan={ports.plan}
              onSignOut={ports.onSignOut}
              onContactSupport={ports.onContactSupport}
            />
          ) : (
            <StepBody revealKey={step.revealKey} tray={step.tray}>
              {step.thread}
            </StepBody>
          )}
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
  saving: { alignSelf: "flex-start", marginLeft: 24 },
});
