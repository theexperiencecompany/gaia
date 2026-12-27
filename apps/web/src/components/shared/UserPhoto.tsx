"use client";

import Image from "next/image";

import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { cn } from "@/lib/utils";

/** The signed-in user's photo, or the stand-in while they have none. */
export function UserPhoto({ className }: { className?: string }) {
  const user = useCurrentUser();
  return (
    <Avatar className={cn("bg-void", className)}>
      <AvatarImage src={user?.picture ?? undefined} alt="You" />
      <AvatarFallback>
        <Image
          src="/images/avatars/person.webp"
          width={40}
          height={40}
          alt="You"
        />
      </AvatarFallback>
    </Avatar>
  );
}
