import { MessageBlock } from "./onboardingBubbles";
import { ChipRow } from "./onboardingChips";
import { CtaButton, OwnWordsInput } from "./onboardingControls";
import {
  FIELD_NAMES,
  firstNameOf,
  isListedProfession,
  isRoleNeed,
  NEEDS_MAX_SELECTION,
  needOptionsFor,
  needsHint,
  OTHER_NEED,
  OTHER_NEED_MAX_LENGTH,
  OTHER_NEED_OPTION,
  OTHER_PROFESSION,
  PROFESSION_MAX_LENGTH,
  PROFESSION_OPTIONS,
  QUESTIONS,
  ROLE_PHRASES,
} from "./onboardingCopy";
import {
  canSubmitNeeds,
  isAtNeedsCap,
  type OnboardingH,
  OnboardingMessage,
  type OnboardingModel,
  transcriptOf,
} from "./onboardingModel";

const Replies = (h: OnboardingH, model: OnboardingModel) => {
  const question = QUESTIONS[model.questionIndex];
  if (question === undefined) return null;

  const profession = model.responses[FIELD_NAMES.PROFESSION];
  const draft = model.draftProfession;
  const isOther = draft !== null && !isListedProfession(draft);
  const customText = isOther && draft !== OTHER_PROFESSION ? (draft ?? "") : "";

  if (question.fieldName === FIELD_NAMES.PROFESSION) {
    return h.div().children(
      h.div
        .class("ml-auto flex w-full max-w-xl flex-col items-end gap-3 pt-3")
        .children(
          ChipRow(h, {
            label: "What do you do for work?",
            items: PROFESSION_OPTIONS,
            isSelected: (value) =>
              value === OTHER_PROFESSION ? isOther : value === draft,
            onSelect: (value) =>
              OnboardingMessage.SelectedProfession({ value }),
          }),
          isOther
            ? OwnWordsInput(h, {
                label: "Your job, in your words",
                placeholder: "What do you do?",
                maxLength: PROFESSION_MAX_LENGTH,
                value: customText,
                onChange: (value) =>
                  OnboardingMessage.SelectedProfession({
                    value: value.trim() === "" ? OTHER_PROFESSION : value,
                  }),
                onSubmit: () => OnboardingMessage.SubmittedProfession(),
              })
            : null,
          CtaButton(h, {
            label: "Continue",
            disabled: draft === null,
            onClick: () => OnboardingMessage.SubmittedProfession(),
          }),
        ),
    );
  }

  const selected = new Set(model.selectedNeeds);
  const picksLeft =
    NEEDS_MAX_SELECTION -
    model.selectedNeeds.length -
    (model.otherNeedOpen ? 1 : 0);
  const rolePhrase =
    profession === undefined ? undefined : ROLE_PHRASES[profession];
  const note = (value: string) =>
    rolePhrase !== undefined && isRoleNeed(value)
      ? `Personalised for you, since you're ${rolePhrase}`
      : null;

  return h.div().children(
    h.div
      .class("ml-auto flex w-full max-w-xl flex-col items-end gap-3 pt-3")
      .children(
        ChipRow(h, {
          label: "What do you want off your plate first?",
          items: [...needOptionsFor(profession ?? null), OTHER_NEED_OPTION],
          isSelected: (value) =>
            value === OTHER_NEED ? model.otherNeedOpen : selected.has(value),
          isDisabled: () => isAtNeedsCap(model),
          note,
          onSelect: (value) =>
            value === OTHER_NEED
              ? OnboardingMessage.ToggledOtherNeed()
              : OnboardingMessage.ToggledNeed({ value }),
        }),
        h.p
          .class(
            `w-full text-right text-xs ${
              picksLeft > 0 ? "text-zinc-300" : "text-zinc-500"
            }`,
          )
          .children(needsHint(picksLeft)),
        model.otherNeedOpen
          ? OwnWordsInput(h, {
              label: "Something else, in your words",
              placeholder: "What else should I take over?",
              maxLength: OTHER_NEED_MAX_LENGTH,
              value: model.otherNeed,
              onChange: (value) =>
                OnboardingMessage.ChangedOtherNeed({ value }),
              onSubmit: () => OnboardingMessage.SubmittedNeeds(),
            })
          : null,
        CtaButton(h, {
          label: "Continue",
          disabled: !canSubmitNeeds(model),
          onClick: () => OnboardingMessage.SubmittedNeeds(),
        }),
      ),
  );
};

export const QuestionsStage = (h: OnboardingH, model: OnboardingModel) => {
  const firstName = firstNameOf(model.name, model.email);
  const messages = transcriptOf(model, firstName);
  return h.div().children(
    messages.map((message) => MessageBlock(h, message)),
    Replies(h, model),
  );
};
