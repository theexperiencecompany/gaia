import { useEffect, useRef } from "react";
import { PaymentStep } from "@/features/billing/PaymentStep";
import { Wardrobe } from "@/features/mascot/wardrobe/Wardrobe";
import { MainButton } from "@/ui/MainButton";
import { examplesFor } from "../example-notifications";
import type { Layout } from "../gaia-places";
import { useAsking } from "../hooks/useAsking";
import type { Dressing } from "../hooks/useDressing";
import type { useOnboardingFlow } from "../hooks/useOnboardingFlow";
import type { OnboardingPorts } from "../onboarding-ports";
import { pitchFor } from "../pitch";
import { REACTIONS } from "../reactions";
import { useStage } from "../stage";
import { WORDS } from "../words";
import { CustomiseStep } from "./CustomiseStep";
import { InboxStep } from "./InboxStep";
import { Paywall } from "./Paywall";
import { JobStep, NeedsStep, SourceStep } from "./QuestionSteps";
import { ReachStep } from "./ReachStep";
import { StepFrame } from "./StepFrame";
import { WaitingStep } from "./WaitingStep";

interface StepProps {
  flow: ReturnType<typeof useOnboardingFlow>;
  ports: OnboardingPorts;
  dressing: Dressing;
  layout: Layout;
}

/** Saving the answers and knowing the plan, both behind them on a normal connection. */
function PlanStep({
  flow: { state, answersSave, isSelling },
  ports,
  layout: { titleTop, scale },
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
  if (isSelling && ports.planStore)
    return (
      <Paywall
        pitch={pitchFor(state.selectedNeeds)}
        titleTop={titleTop}
        scale={scale}
        store={ports.planStore}
        planCheck={planCheck}
      />
    );
  if (ports.plan.state === "none")
    return (
      <PaymentStep
        titleTop={titleTop}
        firstName={ports.firstName}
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
function ChatStep({ flow: { submission }, layout: { titleTop } }: StepProps) {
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
export function CurrentStep(props: StepProps) {
  const { flow, ports, dressing, layout } = props;
  const { titleTop } = layout;
  const { react } = useStage();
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
    case "customise":
      return dressing.draft ? (
        <Wardrobe
          mascot={dressing.draft}
          onChange={dressing.change}
          react={react}
          nameTop={titleTop}
          sheetTop={layout.sheetTop}
          onClose={dressing.close}
          onDone={() => {
            react(REACTIONS.keptAsIs);
            dressing.done();
            flow.pass("customise");
          }}
        />
      ) : (
        <CustomiseStep
          titleTop={titleTop}
          scale={layout.scale}
          onCustomise={dressing.open}
          onKeep={() => {
            react(REACTIONS.keptAsIs);
            dressing.keep();
            flow.pass("customise");
          }}
        />
      );
    case "plan":
      return <PlanStep {...props} />;
    case "reach":
      return (
        <ReachStep
          titleTop={titleTop}
          reach={ports.reach}
          name={dressing.own.name}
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
