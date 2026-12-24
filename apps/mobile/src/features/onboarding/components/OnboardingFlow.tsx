import {
  ANSWERS_SAVE_FAILED_MESSAGE,
  ANSWERS_SAVED_LINE,
  FINISH_CTA_LABEL,
  FINISH_FAILED_MESSAGE,
  FINISH_RETRY_LABEL,
  FINISHING_MESSAGE,
  PLAN_CHECK_FAILED_MESSAGE,
  REACH_LINE,
  REACH_NO_LABEL,
  REACH_YES_LABEL,
  STILL_CHECKING_PLAN_MESSAGE,
  STILL_FINISHING_MESSAGE,
  STILL_SAVING_MESSAGE,
} from "@gaia/shared/onboarding/copy";
import {
  NEEDS_MAX_SELECTION,
  questions,
} from "@gaia/shared/onboarding/questions";
import { getMessages } from "@gaia/shared/onboarding/state/messages";
import {
  questionRevealKey,
  usePaceStore,
} from "@gaia/shared/onboarding/state/paceStore";
import { useEffect, useState } from "react";
import { BackHandler, View } from "react-native";
import { Gesture, GestureDetector } from "react-native-gesture-handler";
import { PaymentStep } from "@/features/billing/PaymentStep";
import { haptics } from "@/ui/haptics";
import { themedStyles } from "@/ui/theme";
import { useOnboardingFlow } from "../hooks/useOnboardingFlow";
import { useReach } from "../hooks/useReach";
import type { OnboardingPorts } from "../onboarding-ports";
import { ownWordsPromptAt } from "../own-words-prompt";
import { useCue } from "../rehearsal";
import { AnswerBubble, type Takeoff } from "./AnswerBubble";
import { type Asking, ClosingTurn, useAsking } from "./ClosingTurn";
import { Conversation } from "./Conversation";
import { OnboardingHeader } from "./OnboardingHeader";
import { OnboardingIntro } from "./OnboardingIntro";
import { QuestionAnswers } from "./QuestionAnswers";
import { QuietLinks } from "./QuietLinks";
import { Turn } from "./Turn";

/** iPad reads better in a column than across the glass. */
const MAX_WIDTH = 560;
const EDGE_WIDTH = 28;
const SWIPE_DISTANCE = 60;
/** Continue with its line of words above it. */
const CONTINUE_HEIGHT = 84;

type Flow = ReturnType<typeof useOnboardingFlow>;
type Messages = ReturnType<typeof getMessages>;

interface SaidProps {
  messages: Messages;
  /** The last of them is the question they are answering. */
  isAsking: boolean;
  /** Where the newest answer was tapped. */
  takeoff: (Takeoff & { fieldName: string }) | null;
}

/**
 * Everything said in the questions, in one list: a question stays the same view when it becomes
 * history, so moving on draws only what is new.
 */
function Said({ messages, isAsking, takeoff }: SaidProps) {
  return messages.map((message, index) => {
    const isHistory = !isAsking || index < messages.length - 1;
    // After the questions the thread reads as one, so the view may start anywhere in it.
    const canStart = !isAsking || !isHistory;
    if (message.type === "user")
      return (
        <AnswerBubble
          key={message.id}
          text={message.content}
          canStart={canStart}
          from={
            takeoff && takeoff.fieldName === message.questionFieldName
              ? takeoff
              : undefined
          }
        />
      );
    return (
      <Turn
        key={message.id}
        lines={message.lines}
        revealKey={questionRevealKey(message.id)}
        isHistory={isHistory}
        canStart={canStart}
      />
    );
  });
}

interface ClosingProps {
  flow: Flow;
  ports: OnboardingPorts;
  planCheck: Asking;
}

/** Everything after the last answer: saving it, the plan, and into the chat. */
function Closing({ flow, ports, planCheck }: ClosingProps) {
  const { stage, answersSave, submission } = flow;
  const [saves, setSaves] = useState(0);
  const [finishes, setFinishes] = useState(0);
  const finish = () => {
    setFinishes(finishes + 1);
    submission.submit();
  };
  const reach = useReach(stage === "chat", ports.reach, finish);
  const retry = FINISH_RETRY_LABEL;

  if (stage === "questions")
    return (
      <ClosingTurn
        revealKey={`save-${saves}`}
        lines={
          answersSave.status === "error" ? [ANSWERS_SAVE_FAILED_MESSAGE] : null
        }
        waitingLine={STILL_SAVING_MESSAGE}
        action={{
          label: retry,
          testID: "onboarding-save-retry",
          onPress: () => {
            setSaves(saves + 1);
            answersSave.retry();
          },
        }}
      />
    );

  if (stage === "payment" && ports.plan.state === "none")
    return (
      <PaymentStep
        firstName={ports.firstName}
        planCheck={planCheck}
        onSignOut={ports.onSignOut}
        onContactSupport={ports.onContactSupport}
      />
    );

  if (stage === "payment")
    return (
      <ClosingTurn
        revealKey={`plan-${planCheck.attempt}`}
        lines={
          ports.plan.state === "failed" && !planCheck.isWaiting
            ? [PLAN_CHECK_FAILED_MESSAGE]
            : null
        }
        waitingLine={STILL_CHECKING_PLAN_MESSAGE}
        action={{
          label: retry,
          testID: "onboarding-check-plan",
          onPress: planCheck.ask,
        }}
      />
    );

  if (submission.status === "error")
    return (
      <ClosingTurn
        revealKey={`finish-failed-${finishes}`}
        lines={[FINISH_FAILED_MESSAGE]}
        action={{ label: retry, testID: "onboarding-finish", onPress: finish }}
      />
    );
  if (submission.status === "idle" && reach.canAsk === null)
    return <ClosingTurn revealKey="finish" lines={null} />;
  if (submission.status === "idle" && reach.canAsk)
    return (
      <ClosingTurn
        revealKey="reach"
        lines={[ANSWERS_SAVED_LINE, REACH_LINE]}
        action={
          reach.isAsking
            ? undefined
            : {
                label: REACH_YES_LABEL,
                testID: "onboarding-reach-yes",
                onPress: reach.accept,
              }
        }
      >
        {reach.isAsking ? null : (
          <QuietLinks
            links={[{ label: REACH_NO_LABEL, onPress: reach.decline }]}
          />
        )}
      </ClosingTurn>
    );
  if (submission.status === "idle")
    return (
      <ClosingTurn
        revealKey="finish"
        lines={[ANSWERS_SAVED_LINE]}
        action={{
          label: FINISH_CTA_LABEL,
          testID: "onboarding-finish",
          onPress: finish,
        }}
      />
    );
  return (
    <ClosingTurn
      revealKey={`finishing-${finishes}`}
      lines={[FINISHING_MESSAGE]}
      waitingLine={STILL_FINISHING_MESSAGE}
      isStillWorking
    />
  );
}

/** Whole steps behind them, and how far into this one they are. */
function progressOf(
  { state, stage, submission }: Flow,
  plan: OnboardingPorts["plan"],
): number {
  const { questionIndex, selectedNeeds, otherNeed } = state;
  if (stage === "chat") {
    if (submission.status === "success") return questions.length + 2;
    return questions.length + 1 + (submission.status === "pending" ? 0.7 : 0.3);
  }
  if (stage === "payment")
    return questions.length + (plan.state === "none" ? 0.5 : 0.3);
  if (questionIndex >= questions.length) return questions.length;
  const picks = selectedNeeds.length + (otherNeed.trim() ? 1 : 0);
  const share = questionIndex === 1 ? picks / (NEEDS_MAX_SELECTION + 1) : 0;
  return questionIndex + share;
}

/** The whole of onboarding: one conversation with GAIA, from hello to the first chat. */
export function OnboardingFlow({ ports }: { ports: OnboardingPorts }) {
  const styles = useStyles();
  const flow = useOnboardingFlow(ports);
  const { state, stage, dispatch, answersSave, submission } = flow;
  const planCheck = useAsking(ports.plan.check);
  const [takeoff, setTakeoff] = useState<SaidProps["takeoff"]>(null);
  const [isIntroLeaving, setIsIntroLeaving] = useState(false);

  const hasFailed =
    answersSave.status === "error" || submission.status === "error";
  useEffect(() => {
    if (hasFailed) haptics.error();
  }, [hasFailed]);

  const isAsking =
    stage === "questions" && state.questionIndex < questions.length;
  const canGoBack = isAsking && state.questionIndex > 0;
  const goBack = () => {
    setTakeoff(null);
    dispatch({ type: "back" });
  };
  useEffect(() => {
    if (!canGoBack) return;
    const subscription = BackHandler.addEventListener(
      "hardwareBackPress",
      () => {
        setTakeoff(null);
        dispatch({ type: "back" });
        return true;
      },
    );
    return () => subscription.remove();
  }, [canGoBack, dispatch]);
  useCue("back", goBack);
  const swipeBack = Gesture.Pan()
    .enabled(canGoBack)
    .hitSlop({ left: 0, width: EDGE_WIDTH })
    .activeOffsetX(12)
    .runOnJS(true)
    .onEnd(({ translationX }) => {
      if (translationX > SWIPE_DISTANCE) goBack();
    });

  if (!flow.isReady) return <View style={styles.root} />;

  const messages = getMessages({ ...state, firstName: ports.firstName });
  const asked = questions[state.questionIndex];
  const stepKey = isAsking ? `q-${state.questionIndex}` : "closing";

  return (
    <GestureDetector gesture={swipeBack}>
      <View testID="onboarding-screen" style={styles.root}>
        {flow.needsIntro && !isIntroLeaving ? null : (
          <View style={styles.column}>
            <Conversation
              stepKey={stepKey}
              prompt={ownWordsPromptAt(state.questionIndex)}
              reservedFooter={
                isAsking && state.questionIndex === 1 ? CONTINUE_HEIGHT : 0
              }
              onTap={() => {
                if (asked)
                  usePaceStore.getState().markDone(questionRevealKey(asked.id));
              }}
            >
              <Said messages={messages} isAsking={isAsking} takeoff={takeoff} />
              {isAsking ? (
                <QuestionAnswers
                  state={state}
                  dispatch={dispatch}
                  onTakeoff={(from) =>
                    setTakeoff(
                      from && asked
                        ? { ...from, fieldName: asked.fieldName }
                        : null,
                    )
                  }
                />
              ) : (
                <Closing flow={flow} ports={ports} planCheck={planCheck} />
              )}
            </Conversation>
            <OnboardingHeader
              email={ports.user.email}
              progress={progressOf(flow, ports.plan)}
              onBack={canGoBack ? goBack : undefined}
              onContactSupport={ports.onContactSupport}
              onSignOut={ports.onSignOut}
            />
          </View>
        )}
        {flow.needsIntro ? (
          <OnboardingIntro
            isLeaving={isIntroLeaving}
            onLeave={() => setIsIntroLeaving(true)}
            onGone={flow.finishIntro}
          />
        ) : null}
      </View>
    </GestureDetector>
  );
}

const useStyles = themedStyles((colors) => ({
  root: { flex: 1, backgroundColor: colors.bg },
  column: {
    flex: 1,
    width: "100%",
    maxWidth: MAX_WIDTH,
    alignSelf: "center",
  },
}));
