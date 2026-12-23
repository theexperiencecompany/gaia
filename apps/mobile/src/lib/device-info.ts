import Constants from "expo-constants";
import * as Crypto from "expo-crypto";
import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";
import type { QrDevicePayload } from "@/features/auth/auth-api";

const DEVICE_ID_KEY = "gaia.mobile.device-id.v1";

async function deviceId(): Promise<string> {
  try {
    const stored = await SecureStore.getItemAsync(DEVICE_ID_KEY);
    if (stored) return stored;
    const created = Crypto.randomUUID();
    await SecureStore.setItemAsync(DEVICE_ID_KEY, created);
    return created;
  } catch {
    return Crypto.randomUUID();
  }
}

/** The phone's identity sent with a QR claim so Settings → Link mobile can list it. */
export async function getDeviceInfo(): Promise<QrDevicePayload> {
  const isAndroid = Platform.OS === "android";
  const model = isAndroid
    ? null
    : (Constants.platform?.ios?.model?.trim() ?? null);
  const name = Constants.deviceName?.trim() || model || "Phone";
  const osVersion = String(Platform.Version ?? "").trim() || null;
  return {
    device_id: await deviceId(),
    device_name: name,
    device_model: model,
    platform: isAndroid ? "android" : "ios",
    os_version: osVersion,
  };
}
