import { formatDate } from "@gaia/shared/utils";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Alert, Pressable } from "react-native";
import { toast } from "sonner-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Field } from "@/components/card-kit/field";
import { Avatar } from "@/components/card-kit/media";
import { FormSheet } from "@/components/card-kit/sheet";
import { Logout02Icon } from "@/components/icons";
import { confirmSignOut } from "@/features/auth/confirm-sign-out";
import { DeleteAccountGroup } from "@/features/settings/components/DeleteAccountGroup";
import { SettingsGroup } from "@/features/settings/components/SettingsGroup";
import { SettingsRow } from "@/features/settings/components/SettingsRow";
import { SettingsScreen } from "@/features/settings/components/SettingsScreen";
import { pickProfilePhoto } from "@/features/settings/pick-profile-photo";
import {
  accountQuery,
  linkedPhonesQuery,
  profileApi,
} from "@/features/settings/settings-api";
import { useSessionStore } from "@/lib/session";

/** The phones signed in with a QR code, each of which can be signed out from here. */
function LinkedPhones() {
  const cache = useQueryClient();
  const { data: phones = [] } = useQuery(linkedPhonesQuery);
  const { mutate: unlink } = useMutation({
    mutationFn: profileApi.unlinkPhone,
    onSettled: () =>
      cache.invalidateQueries({ queryKey: linkedPhonesQuery.queryKey }),
    onError: () => toast.error("Couldn't sign that phone out"),
  });
  if (phones.length === 0) return null;
  const confirmUnlink = (id: string, name: string) =>
    Alert.alert(`Sign out ${name}?`, "GAIA signs out there right away.", [
      { text: "Cancel", style: "cancel" },
      { text: "Sign out", style: "destructive", onPress: () => unlink(id) },
    ]);
  return (
    <SettingsGroup footer="Phones signed in to your account. Tap one to sign it out.">
      {phones.map(({ id, name, linked_at }) => (
        <SettingsRow
          key={id}
          label={name}
          detail={`Linked ${formatDate(linked_at, "long")}`}
          onPress={() => confirmUnlink(id, name)}
        />
      ))}
    </SettingsGroup>
  );
}

export default function AccountRoute() {
  const user = useSessionStore((state) => state.session?.user);
  const setUser = useSessionStore((state) => state.setUser);
  const { data: account } = useQuery(accountQuery);
  const cache = useQueryClient();
  const refreshAccount = () =>
    cache.invalidateQueries({ queryKey: accountQuery.queryKey });
  const [name, setName] = useState<string | null>(null);
  const { mutate: saveName } = useMutation({
    mutationFn: profileApi.updateName,
    onSuccess: refreshAccount,
    onError: () => toast.error("Couldn't change your name"),
  });
  const { mutate: savePhoto, isPending: isSavingPhoto } = useMutation({
    mutationFn: profileApi.updatePicture,
    onSuccess: refreshAccount,
    onError: () => toast.error("Couldn't change your photo"),
  });
  if (!user) return null;

  const changePhoto = async () => {
    const photo = await pickProfilePhoto();
    if (photo)
      savePhoto(photo, {
        onSuccess: ({ picture }) => setUser({ ...user, picture }),
      });
  };

  const save = () => {
    const next = name?.trim();
    setName(null);
    if (next && next !== user.name)
      saveName(next, { onSuccess: () => setUser({ ...user, name: next }) });
  };

  return (
    <SettingsScreen title="Account">
      <Pressable
        accessibilityRole="button"
        accessibilityLabel="Change your photo"
        disabled={isSavingPhoto}
        onPress={() => void changePhoto()}
        className="items-center gap-2 self-center active:opacity-70"
      >
        <Avatar
          key={user.picture}
          src={user.picture}
          name={user.name}
          className="size-24 text-4xl"
        />
        <Text className="text-sm font-medium text-accent">
          {isSavingPhoto ? "Saving…" : "Change photo"}
        </Text>
      </Pressable>
      <SettingsGroup>
        <SettingsRow
          label="Name"
          trailing={<Text className="text-ink-muted">{user.name}</Text>}
          pushes
          onPress={() => setName(user.name)}
        />
        <SettingsRow
          label="Email"
          trailing={
            <Text className="text-sm text-ink-muted">{user.email}</Text>
          }
        />
        <SettingsRow
          label="Timezone"
          detail="Follows this phone"
          trailing={
            <Text className="text-ink-muted">
              {account?.timezone?.split("/").at(-1)?.replaceAll("_", " ")}
            </Text>
          }
        />
      </SettingsGroup>
      <LinkedPhones />
      <SettingsGroup>
        <SettingsRow
          label="Sign out"
          detail="Sign out of your account on this phone"
          trailing={
            <Button
              variant="danger-soft"
              size="sm"
              aria-label="Sign out"
              onPress={confirmSignOut}
            >
              <Logout02Icon className="size-4" />
              <Text>Sign out</Text>
            </Button>
          }
        />
      </SettingsGroup>
      <DeleteAccountGroup />
      <FormSheet
        title="Name"
        saveLabel="Save"
        isOpen={name !== null}
        onClose={() => setName(null)}
        onSave={save}
      >
        <Field
          label="Name"
          value={name ?? ""}
          onChange={setName}
          onSubmit={save}
        />
      </FormSheet>
    </SettingsScreen>
  );
}
