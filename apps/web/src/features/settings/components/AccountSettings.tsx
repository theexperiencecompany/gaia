"use client";

import { Input } from "@heroui/react";
import {
  Camera01Icon,
  Logout02Icon,
  PencilEdit02Icon,
  UserCircle02Icon,
} from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useQueryClient } from "@tanstack/react-query";
import Image from "next/image";
import type React from "react";
import { useRef, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { authApi } from "@/features/auth/api/authApi";
import {
  patchCurrentUser,
  useCurrentUser,
} from "@/features/auth/hooks/useCurrentUser";
import { DeleteAccountRow } from "@/features/settings/components/DeleteAccountRow";
import { PasswordChangeSection } from "@/features/settings/components/PasswordChangeSection";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { SettingsRow } from "@/features/settings/components/ui/SettingsRow";
import { SettingsSection } from "@/features/settings/components/ui/SettingsSection";
import { binaryField } from "@/lib/api/typed";
import { isPrivateBlobUrl } from "@/lib/privateBlob";
import { toast } from "@/lib/toast";
import type { ModalAction } from "./SettingsMenu";

export default function AccountSection({
  setModalAction,
}: Readonly<{
  setModalAction: React.Dispatch<React.SetStateAction<ModalAction | null>>;
}>) {
  const user = useCurrentUser();
  const queryClient = useQueryClient();
  const [isEditing, setIsEditing] = useState(false);
  const [editedName, setEditedName] = useState(user?.name || "");
  const [isLoading, setIsLoading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleSave = async () => {
    try {
      setIsLoading(true);
      toast.loading("Updating name...", { id: "update-name" });

      const response = await authApi.updateName(editedName);

      patchCurrentUser(queryClient, { name: response.name });

      setIsEditing(false);
      toast.success("Name updated!", { id: "update-name" });
    } catch (error) {
      console.error("Profile update error:", error);
      toast.error("Failed to update name", { id: "update-name" });
    } finally {
      setIsLoading(false);
    }
  };

  const handleImageChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;

    try {
      setIsLoading(true);
      toast.loading("Uploading profile picture...", { id: "update-picture" });

      const response = await authApi.updateProfile({
        picture: binaryField(file),
      });

      patchCurrentUser(queryClient, { picture: response.picture });
    } catch (error) {
      console.error("Profile picture update error:", error);
    } finally {
      setIsLoading(false);
      toast.dismiss("update-picture");
    }
  };

  return (
    <SettingsPage>
      <SettingsSection title="Profile">
        {/* Avatar */}
        <SettingsRow label="Photo" stacked>
          <div className="group relative w-fit">
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={isLoading}
              className="relative h-14 w-14 cursor-pointer overflow-hidden rounded-full bg-card transition-shadow duration-200 hover:ring-2 hover:ring-accent hover:ring-offset-2 hover:ring-offset-panel"
            >
              {user?.picture ? (
                <Image
                  width={56}
                  height={56}
                  src={user.picture}
                  unoptimized={isPrivateBlobUrl(user.picture)}
                  alt={user?.name || "Profile"}
                  className="h-full w-full object-cover"
                />
              ) : (
                <div className="flex h-full w-full items-center justify-center">
                  <UserCircle02Icon className="h-8 w-8 text-ink-muted" />
                </div>
              )}
              <div className="absolute inset-0 flex items-center justify-center bg-scrim/50 opacity-0 transition-opacity duration-200 group-hover:opacity-100">
                <Camera01Icon className="h-6 w-6 text-ink-strong" />
              </div>
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              onChange={handleImageChange}
              className="hidden"
            />
          </div>
        </SettingsRow>

        {/* Name */}
        <SettingsRow label="Name" stacked>
          {isEditing ? (
            <div className="space-y-3">
              <Input
                type="text"
                value={editedName}
                onChange={(e) => setEditedName(e.target.value)}
                placeholder="Enter your name"
              />
              <div className="flex items-center space-x-3">
                <GaiaButton
                  onPress={handleSave}
                  isDisabled={isLoading}
                  size="sm"
                  fullWidth
                  variant="primary"
                >
                  {isLoading ? "Saving..." : "Save Changes"}
                </GaiaButton>
                <GaiaButton
                  variant="default-solid"
                  fullWidth
                  size="sm"
                  onPress={() => {
                    setIsEditing(false);
                    setEditedName(user?.name || "");
                  }}
                >
                  Cancel
                </GaiaButton>
              </div>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setIsEditing(true)}
              className={surfaceVariants({
                size: "sm",
                pad: "none",
                className:
                  "group flex w-full items-center justify-between px-3 py-2.5 text-sm text-ink-strong transition-colors duration-200 hover:bg-tint",
              })}
            >
              <span>
                {user?.name || (user?.user_id ? "Add your name" : "Loading...")}
              </span>
              <PencilEdit02Icon className="h-4 w-4 text-ink-muted transition-colors duration-200 group-hover:text-ink-strong" />
            </button>
          )}
        </SettingsRow>

        {/* Email */}
        <SettingsRow label="Email">
          <span className="text-sm text-ink-muted">{user?.email}</span>
        </SettingsRow>
      </SettingsSection>

      {/* Self-host local auth only — renders nothing on hosted instances. */}
      <PasswordChangeSection />

      <SettingsSection title="Account">
        <SettingsRow
          label="Sign out"
          description="Sign out of your account on this device"
        >
          <GaiaButton
            variant="danger-soft"
            size="sm"
            onPress={() => setModalAction("logout")}
          >
            <Logout02Icon className="h-4 w-4" />
            Sign out
          </GaiaButton>
        </SettingsRow>
        <DeleteAccountRow />
      </SettingsSection>
    </SettingsPage>
  );
}
