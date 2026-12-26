"use client";

import { Switch } from "@heroui/react";
import { LinkButton } from "@/components/shared/LinkButton";
import { LoadError } from "@/components/shared/LoadError";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import { BRIEFINGS_SETTINGS_PATH } from "@/features/settings/constants";
import {
  type EmailTopicSwitch,
  useEmailTopics,
} from "@/features/settings/hooks/useEmailTopics";

const TOPICS: {
  topic: EmailTopicSwitch;
  label: string;
  description: string;
}[] = [
  {
    topic: "updates",
    label: "Results and reminders",
    description: "What you asked GAIA to email you.",
  },
  {
    topic: "tips",
    label: "Tips and check-ins",
    description:
      "Ideas for what to hand over, badges, and a nudge when you've been away.",
  },
  {
    topic: "news",
    label: "News and offers",
    description: "What's new in GAIA, and a deal now and then.",
  },
];

/** What GAIA emails, while email is on. */
export function EmailTopicSettings() {
  const { topics, loadFailed, refetch, toggle } = useEmailTopics();
  if (loadFailed) {
    return (
      <LoadError title="Couldn't load your email choices" onRetry={refetch} />
    );
  }
  if (!topics) return null;
  return (
    <SettingsSection
      title="Emails"
      description="Receipts, support replies and anything your account needs always come."
    >
      <SettingsRow
        label="Briefs"
        description="Choose when they come, and if they come by email."
      >
        <LinkButton href={BRIEFINGS_SETTINGS_PATH} size="sm" variant="text">
          Brief settings
        </LinkButton>
      </SettingsRow>
      {TOPICS.map(({ topic, label, description }) => (
        <SettingsRow key={topic} label={label} description={description}>
          <Switch
            size="sm"
            isSelected={topics[topic]}
            onChange={(enabled) => toggle(topic, enabled)}
            aria-label={`Email me ${label.toLowerCase()}`}
          >
            <Switch.Content>
              <Switch.Control>
                <Switch.Thumb />
              </Switch.Control>
            </Switch.Content>
          </Switch>
        </SettingsRow>
      ))}
    </SettingsSection>
  );
}
