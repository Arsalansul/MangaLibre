"use client";

import { useEffect } from "react";
import { useAuth } from "@/lib/auth";

// The session lives in localStorage and the store starts every page load empty,
// so something has to hand it over. That used to be the header, which the
// reader does not render: a signed-in reader who reloaded a chapter was shown
// the sign-in dialog the moment they tried to comment. Mounted from the root
// layout, this covers every route instead of the ones that happen to have a
// header on them.
export function AuthBoot() {
  const { isAuthenticated, user, loadFromStorage, setUser } = useAuth();

  useEffect(() => {
    loadFromStorage();
  }, [loadFromStorage]);

  // The token alone says who is signed in but not who they are; the rest of the
  // account follows once, and only when something still lacks it.
  useEffect(() => {
    if (!isAuthenticated || user) return;
    import("@/lib/api").then(({ fetchMe }) => fetchMe().then(setUser).catch(() => undefined));
  }, [isAuthenticated, setUser, user]);

  return null;
}
