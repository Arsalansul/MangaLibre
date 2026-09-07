"use client";

import * as Tooltip from "@radix-ui/react-tooltip";
import { BadgeCheck } from "lucide-react";
import { localize, useUiLocale } from "@/stores/ui-locale";

/**
 * Verification never travels by colour alone: the icon has a shape, an
 * accessible name and a tooltip that says who did the verifying.
 */
export function TeamVerifiedBadge({ className }: { className?: string }) {
  const locale = useUiLocale((state) => state.locale);
  const label = localize(locale, "Проверенная команда", "Verified team");
  const hint = localize(locale, "Команда подтверждена MangaLibre", "Verified by MangaLibre");

  return (
    <Tooltip.Provider delayDuration={200}>
      <Tooltip.Root>
        <Tooltip.Trigger asChild>
          <span className="inline-block align-baseline">
            <BadgeCheck className={className} strokeWidth={1.75} role="img" aria-label={label} />
          </span>
        </Tooltip.Trigger>
        <Tooltip.Portal>
          <Tooltip.Content
            side="top"
            sideOffset={6}
            className="z-50 border border-border bg-card px-3 py-2 text-xs text-foreground"
            style={{ borderRadius: 2 }}
          >
            {hint}
          </Tooltip.Content>
        </Tooltip.Portal>
      </Tooltip.Root>
    </Tooltip.Provider>
  );
}
