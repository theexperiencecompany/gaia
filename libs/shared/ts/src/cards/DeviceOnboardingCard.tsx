import {
  Box,
  Button,
  CopyButton,
  ExternalLink,
  Paragraph,
  Text,
  TextEntry,
} from "@card-kit";
import { devicesApi, useThisComputerSetup } from "@card-kit/app";
import {
  BookOpen01Icon,
  CheckmarkCircle02Icon,
  CommandLineIcon,
  ComputerIcon,
} from "@icons";
import { type ReactNode, useState } from "react";
import type { DeviceOnboardingCard as DeviceOnboarding } from "../api/generated";
import { CollapsibleList } from "./CollapsibleList";
import {
  normalizePairingCode,
  PAIRING_CODE_LENGTH,
  toApiPairingCode,
} from "./pairing-code";
import { surfaceVariants } from "./surface";

const PACKAGE_MANAGERS = ["npm", "pnpm", "bun"] as const;
type PackageManager = (typeof PACKAGE_MANAGERS)[number];

interface DeviceOnboardingCardProps {
  device_onboarding_required: DeviceOnboarding;
}

function StepCard({
  index,
  title,
  children,
}: Readonly<{
  index: number;
  title: string;
  children: ReactNode;
}>) {
  return (
    <Box className={surfaceVariants({ tone: "inset", size: "sm" })}>
      <Box className="flex items-center gap-2">
        <Box className="flex size-5 shrink-0 items-center justify-center rounded-full bg-tint text-2xs font-medium text-ink-muted tabular-nums">
          {index}
        </Box>
        <Paragraph className="text-sm font-medium text-ink">{title}</Paragraph>
      </Box>
      <Box className="mt-2 flex flex-col gap-2 pl-7">{children}</Box>
    </Box>
  );
}

function CommandSnippet({ command }: Readonly<{ command: string }>) {
  return (
    <Box className="flex w-full items-center justify-between gap-2 rounded-md bg-card px-3 py-1.5 text-ink">
      <Text className="truncate font-mono text-xs">{command}</Text>
      <CopyButton textToCopy={command} variant="ghost" />
    </Box>
  );
}

/** The install → pair → approve flow for connecting any other machine via CLI. */
function CliOnboardingSteps({ data }: Readonly<{ data: DeviceOnboarding }>) {
  const { install_commands, docs_url, pair_command, up_command } = data;
  const [packageManager, setPackageManager] = useState<PackageManager>("npm");
  const [code, setCode] = useState("");
  const [isApproving, setIsApproving] = useState(false);
  const [approvedName, setApprovedName] = useState<string | null>(null);

  const digits = normalizePairingCode(code);
  const canApprove = digits.length === PAIRING_CODE_LENGTH;

  // Approve right here in the card — no round trip through the model, no jump to
  // Settings. Pasting the code into the chat still works as the fallback path.
  const approve = async () => {
    if (!canApprove || isApproving) return;
    setIsApproving(true);
    try {
      const result = await devicesApi.approve(toApiPairingCode(digits));
      setApprovedName(result.name);
    } catch {
      // The typed api client already surfaced the error toast.
    } finally {
      setIsApproving(false);
    }
  };

  return (
    <>
      <StepCard index={1} title="Install the GAIA CLI">
        <Box className="flex flex-wrap items-center gap-1.5">
          {PACKAGE_MANAGERS.map((pm) => (
            <Button
              key={pm}
              size="sm"
              variant={pm === packageManager ? "primary" : "default-soft"}
              onPress={() => setPackageManager(pm)}
            >
              {pm}
            </Button>
          ))}
        </Box>
        <CommandSnippet command={install_commands[packageManager]} />
        <ExternalLink
          href={docs_url}
          className="flex items-center gap-1 self-start text-xs text-accent"
        >
          <BookOpen01Icon width={14} height={14} />
          Setup guide
        </ExternalLink>
      </StepCard>

      <StepCard index={2} title="Pair this machine">
        <CommandSnippet command={pair_command} />
      </StepCard>

      <StepCard index={3} title="Enter the pairing code">
        {approvedName ? (
          <Box className="flex items-start gap-2">
            <CheckmarkCircle02Icon
              width={16}
              height={16}
              className="mt-0.5 shrink-0 text-success"
            />
            <Paragraph className="text-xs text-ink-muted">
              &ldquo;{approvedName}&rdquo; is linked. Bring it online with:
            </Paragraph>
          </Box>
        ) : (
          <>
            <Paragraph className="text-xs font-light text-ink-muted">
              Paste the code the pairing command printed and approve it here, or
              paste it into the chat and I&apos;ll approve it for you.
            </Paragraph>
            <Box className="flex flex-wrap items-center gap-2">
              <TextEntry
                className="max-w-[12rem]"
                placeholder="e.g. NS2V-YC5S"
                value={code}
                onChange={setCode}
                aria-label="Pairing code"
              />
              <Button
                isPending={isApproving}
                isDisabled={!canApprove}
                onPress={approve}
                variant="primary"
              >
                Approve device
              </Button>
            </Box>
          </>
        )}
        <Paragraph className="text-xs text-ink-faint">
          Once approved, bring the device online with:
        </Paragraph>
        <CommandSnippet command={up_command} />
      </StepCard>
    </>
  );
}

export function DeviceOnboardingCard({
  device_onboarding_required,
}: Readonly<DeviceOnboardingCardProps>) {
  const thisComputer = useThisComputerSetup();

  return (
    <CollapsibleList
      icon={<ComputerIcon width={22} height={22} className="text-ink-body" />}
      count={1}
      label="Connect a device"
      isCollapsible={true}
    >
      <Box
        className={surfaceVariants({
          className: "w-fit max-w-2xl text-ink-strong",
        })}
      >
        <Box className="flex flex-col gap-3">
          <Box className="flex items-start gap-3">
            <Box className="shrink-0 pt-0.5">
              <CommandLineIcon width={22} height={22} className="text-accent" />
            </Box>
            <Box className="flex min-w-0 flex-1 flex-col gap-1">
              <Text className="text-sm font-medium">Connect a device</Text>
              <Paragraph className="text-xs font-light text-ink-muted">
                {device_onboarding_required.message}
              </Paragraph>
            </Box>
          </Box>

          {thisComputer && (
            <>
              {thisComputer}
              <Paragraph className="pt-1 text-xs font-medium text-ink-faint">
                Or connect a different machine
              </Paragraph>
            </>
          )}
          <CliOnboardingSteps data={device_onboarding_required} />
        </Box>
      </Box>
    </CollapsibleList>
  );
}
