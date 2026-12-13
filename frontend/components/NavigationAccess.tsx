"use client";

import { createContext, useContext } from "react";
import type { NavigationAccess } from "@/lib/navigation-contract.mjs";

export const NavigationContext = createContext<NavigationAccess>({
  isAdmin: false,
  isTechnical: false,
  canViewCockpit: false,
});

export function useNavigationAccess() {
  return useContext(NavigationContext);
}
