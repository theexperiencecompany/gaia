import { Box, Chip, LinkButton, Paragraph, Text } from "@card-kit";
import { ComputerIcon } from "@icons";
import type { DeviceApprovalCard as DeviceApproval } from "../api/generated";
import { surfaceVariants } from "./surface";

interface DeviceApprovalCardProps {
  device_approval_required: DeviceApproval;
}

/** Leads to the approve page: only there does the person see which device is asking. */
export function DeviceApprovalCard({
  device_approval_required,
}: Readonly<DeviceApprovalCardProps>) {
  const { approve_url, code, message } = device_approval_required;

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
          <LinkButton href={approve_url} size="sm" variant="primary">
            Review device
          </LinkButton>
        </Box>
      </Box>
    </Box>
  );
}
