import { api } from "@/lib/api/typed";

export const devicesApi = {
  // Polled every 15s for presence, so never a user action.
  list: () =>
    api.get("/api/v1/device/list", { silent: true, background: true }),

  approve: (userCode: string) =>
    api.post("/api/v1/device/pair/approve", {
      body: { user_code: userCode },
      errorMessage: "Could not approve this device",
    }),

  revoke: (deviceId: string) =>
    api.delete("/api/v1/device/{device_id}", {
      path: { device_id: deviceId },
      successMessage: "Device revoked",
      errorMessage: "Could not revoke device",
    }),

  capabilities: () => api.get("/api/v1/device/capabilities", { silent: true }),

  grantCapability: (deviceId: string, capability: string) =>
    api.put("/api/v1/device/{device_id}/grants", {
      path: { device_id: deviceId },
      body: { capability },
      successMessage: "Capability granted",
      errorMessage: "Could not grant capability",
    }),

  revokeCapability: (deviceId: string, capability: string) =>
    api.delete("/api/v1/device/{device_id}/grants/{capability}", {
      path: { device_id: deviceId, capability },
      successMessage: "Capability revoked",
      errorMessage: "Could not revoke capability",
    }),
};
