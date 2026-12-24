import { Box, Button, Chip, Paragraph, Text } from "@card-kit";
import { devicesApi } from "@card-kit/app";
import { CheckmarkCircle02Icon, ComputerIcon } from "@icons";
import { useState } from "react";
import type { DeviceApprovalCard as DeviceApproval } from "../api/generated";
import { BRIDGE_UP_COMMAND } from "./pairing-code";
import { surfaceVariants } from "./surface";

interface DeviceApprovalCardProps {
  device_approval_required: DeviceApproval;
}

export function DeviceApprovalCard({
  device_approval_required,
}: Readonly<DeviceApprovalCardProps>) {
  const { code, message } = device_approval_required;
  const [isApproving, setIsApproving] = useState(false);
  const [approvedName, setApprovedName] = useState<string | null>(null);

  const approve = async () => {
    if (isApproving) return;
    setIsApproving(true);
    try {
      // `code` is the canonical dashed code the backend stored, so it goes to
      // the approve endpoint as-is — no page navigation, the user confirms here.
      const result = await devicesApi.approve(code);
      setApprovedName(result.name);
    } catch {
      // The typed api client already surfaced the error toast.
    } finally {
      setIsApproving(false);
    }
  };

  if (approvedName) {
    return (
      <Box
        className={surfaceVariants({
          className: "w-fit max-w-md text-ink-strong",
        })}
      >
        <Box className="flex items-start gap-3">
          <CheckmarkCircle02Icon
            width={22}
            height={22}
            className="shrink-0 text-success"
          />
          <Box className="flex min-w-0 flex-col gap-1">
            <Text className="text-sm font-medium">Device linked</Text>
            <Paragraph className="text-xs font-light text-ink-muted">
              &ldquo;{approvedName}&rdquo; is connected to your account. Run{" "}
              <Text className="font-mono text-ink-body">
                {BRIDGE_UP_COMMAND}
              </Text>{" "}
              on it to bring it online.
            </Paragraph>
          </Box>
        </Box>
      </Box>
    );
  }

  return (
    <Box
      className={surfaceVariants({
        className: "w-full max-w-sm text-ink-strong",
      })}
    >
      <Box className="flex flex-col gap-3">
        <Box className="flex items-start gap-3">
          <Box className="shrink-0 pt-0.5">
            <ComputerIcon width={22} height={22} className="text-accent" />
          </Box>
          <Box className="flex min-w-0 flex-1 flex-col gap-1">
            <Text className="text-sm font-medium">Approve this device</Text>
            <Paragraph className="text-xs font-light text-ink-muted">
              {message}
            </Paragraph>
          </Box>
        </Box>

        <Box
          className={surfaceVariants({
            tone: "inset",
            size: "sm",
            className: "flex items-center justify-between gap-3",
          })}
        >
          <Chip variant="soft" color="accent" className="font-mono">
            {code}
          </Chip>
          <Button
            size="sm"
            isPending={isApproving}
            onPress={approve}
            variant="primary"
          >
            Approve
          </Button>
        </Box>
      </Box>
    </Box>
  );
}
