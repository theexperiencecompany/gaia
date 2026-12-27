import { Spinner } from "@heroui/react";
import { ApiError } from "@shared/api";
import { formatRelativeTime } from "@shared/utils/dateUtils";
import { ConsentDetails } from "@/components/shared/ConsentDetails";
import { FormError } from "@/components/shared/FormError";
import { LoadError } from "@/components/shared/LoadError";
import { HTTP_BAD_REQUEST } from "@/lib/api/errorCodes";
import { PLATFORM_NAMES } from "../constants";
import type { usePendingDevice } from "../hooks/usePendingDevice";

interface PendingDeviceDetailsProps {
  lookup: ReturnType<typeof usePendingDevice>;
  accountEmail: string | null | undefined;
}

/** Which device a pairing code belongs to and which account it would join, or why that is unknown. */
export function PendingDeviceDetails({
  lookup: { data: device, error, isFetching, refetch },
  accountEmail,
}: Readonly<PendingDeviceDetailsProps>) {
  if (error instanceof ApiError && error.status === HTTP_BAD_REQUEST) {
    return (
      <FormError>
        This code is wrong or has expired. Get a new one from your terminal.
      </FormError>
    );
  }
  if (error) {
    return (
      <LoadError
        layout="inline"
        title="Could not load this device"
        onRetry={() => void refetch()}
      />
    );
  }
  if (device && accountEmail) {
    const platform = device.platform ?? "Not given";
    return (
      <ConsentDetails
        details={[
          { label: "Device", value: device.name },
          {
            label: "Platform",
            value: PLATFORM_NAMES.get(platform) ?? platform,
          },
          { label: "Asked", value: formatRelativeTime(device.requested_at) },
          { label: "GAIA account", value: accountEmail },
        ]}
        warning="Only approve a device you are setting up right now. If someone sent you this link or code, don't approve it: their device would be connected to your account."
      />
    );
  }
  return isFetching || device ? <Spinner size="sm" /> : null;
}
