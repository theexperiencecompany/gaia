import { api } from "@/lib/api/typed";

export const mobileConnectApi = {
  // The pairing screen words its own failure.
  createCode: () => api.post("/api/v1/mobile-auth/qr", { silent: true }),

  // Polled while a QR is on screen, so never a user action.
  listPhones: () =>
    api.get("/api/v1/mobile-auth/devices", { silent: true, background: true }),

  unlink: (deviceId: string) =>
    api.delete("/api/v1/mobile-auth/devices/{device_id}", {
      path: { device_id: deviceId },
      successMessage: "Phone unlinked",
      errorMessage: "Could not unlink this phone",
    }),
};
