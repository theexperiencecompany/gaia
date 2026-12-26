import type { AskSentMail } from "@shared/api/generated";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ActionDetails } from "@/features/tasks/components/asks/ActionDetails";
import { MailList } from "@/features/tasks/components/asks/MailList";
import { MessageField } from "@/features/tasks/components/MessageField";
import type { AskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { mailsBy } from "@/features/tasks/model/actionModel";
import { leaveOutLabel } from "@/features/tasks/model/askButtons";
import type { OwnWords } from "@/features/tasks/model/askEdits";
import type {
  AskingTask,
  Rewrite,
} from "@/features/tasks/model/askModel.types";

/** The mails some of which reached nobody, and under each of those where it goes now: the address GAIA found, or a field for yours. */
export function AskMails({
  task,
  isLostOnly,
  own,
  onRewrite,
  onResend,
  onLeaveOut,
}: {
  task: AskingTask;
  isLostOnly: boolean;
  own?: OwnWords;
  onRewrite?: Rewrite;
  /** Unset where your words have a place of their own. */
  onResend?: AskAnswer["resend"];
  onLeaveOut?: () => void;
}) {
  const { mails, actions } = task.ask;
  const { lost } = mailsBy(mails);
  const isWaitingForAddress = actions.length === 0;

  const addressField = (label: string) =>
    onResend && <MessageField label={label} onSend={onResend} />;

  const aboutLost = (mail: AskSentMail) => {
    const again = actions.find(({ id }) => id === mail.again_id);
    if (again)
      return (
        <>
          {isLostOnly && (
            <p className="wrap-anywhere">
              <span className="block text-ink-muted line-through">
                {mail.to}
              </span>
              <span className="block font-medium text-ink">{again.to}</span>
            </p>
          )}
          {/* Several are read and ticked in a list of their own. */}
          {actions.length === 1 && (
            <ActionDetails
              action={again}
              hasHeading={isLostOnly}
              words={own?.of(again.id)}
              onWords={own && ((words) => own.set(again.id, words))}
              onRewrite={onRewrite}
            />
          )}
        </>
      );
    if (!isWaitingForAddress || lost.length > 1) return null;
    return addressField(
      mail.name ? `Another address for ${mail.name}` : "Another address",
    );
  };

  return (
    <>
      <MailList
        mails={mails}
        isLostOnly={isLostOnly}
        aboutLost={aboutLost}
        afterLost={
          isWaitingForAddress &&
          lost.length > 1 &&
          addressField("Say where each of them should go")
        }
      />
      {onLeaveOut && (
        <GaiaButton variant="default-soft" onPress={onLeaveOut}>
          {leaveOutLabel(task)}
        </GaiaButton>
      )}
    </>
  );
}
