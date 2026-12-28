import {
  PAIRING_CODE_LENGTH,
  toApiPairingCode,
} from "@shared/cards/pairing-code";
import { useQuery } from "@tanstack/react-query";
import { devicesApi } from "../api/devicesApi";

/** The device waiting behind a pairing code, looked up once the whole code is in. */
export const usePendingDevice = (code: string) =>
  useQuery({
    queryKey: ["pending-device", code],
    queryFn: () => devicesApi.lookup(toApiPairingCode(code)),
    enabled: code.length === PAIRING_CODE_LENGTH,
  });
