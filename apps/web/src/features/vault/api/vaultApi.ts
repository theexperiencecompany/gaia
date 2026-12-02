import type {
  CreateVaultItemRequest,
  UpdateVaultItemRequest,
} from "@shared/api/generated";

import { api } from "@/lib/api/typed";

/** The vault's routes. None returns a value: items come back as what they are and where they are used. */
export const vaultApi = {
  listItems: () => api.get("/api/v1/vault/items", { silent: true }),

  createItem: (body: CreateVaultItemRequest) =>
    api.post("/api/v1/vault/items", {
      body,
      successMessage: "Saved to your vault",
      errorMessage: "Could not save this item",
    }),

  updateItem: (itemId: string, body: UpdateVaultItemRequest) =>
    api.patch("/api/v1/vault/items/{item_id}", {
      path: { item_id: itemId },
      body,
      successMessage: "Vault item updated",
      errorMessage: "Could not update this item",
    }),

  deleteItem: (itemId: string) =>
    api.delete("/api/v1/vault/items/{item_id}", {
      path: { item_id: itemId },
      successMessage: "Deleted from your vault",
      errorMessage: "Could not delete this item",
    }),

  revokeGrant: (grantId: number) =>
    api.delete("/api/v1/vault/grants/{grant_id}", {
      path: { grant_id: grantId },
      successMessage: "GAIA will ask before using it there again",
      errorMessage: "Could not revoke this",
    }),

  getRequest: (requestId: string) =>
    api.get("/api/v1/vault/requests/{request_id}", {
      path: { request_id: requestId },
      silent: true,
    }),

  openLink: (code: string) =>
    api.get("/api/v1/vault/links/{code}", { path: { code }, silent: true }),

  submitRequest: (
    requestId: string,
    values: Record<string, string>,
    addHosts: boolean,
  ) =>
    api.post("/api/v1/vault/requests/{request_id}", {
      path: { request_id: requestId },
      body: { values, add_hosts: addHosts },
      silent: true,
    }),
};
