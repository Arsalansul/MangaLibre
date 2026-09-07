"use client";

import { ExternalLink, Globe, Heart, Link2, MessageCircle, Send, Users } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { TeamLink, TeamLinkKind } from "@/types/types";
import { localize, useUiLocale, type UiLocale } from "@/stores/ui-locale";

// lucide 0.400 ships no brand marks, and dragging in an icon set for five
// services is not worth it: neutral icons plus the service name carry it.
const ICONS: Record<TeamLinkKind, LucideIcon> = {
  boosty: Heart,
  patreon: Heart,
  telegram: Send,
  discord: MessageCircle,
  vk: Users,
  site: Globe,
  other: Link2,
};

function hostOf(url: string) {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

function defaultLabel(link: TeamLink, locale: UiLocale) {
  switch (link.kind) {
    case "boosty":
      return "Boosty";
    case "patreon":
      return "Patreon";
    case "telegram":
      return "Telegram";
    case "discord":
      return "Discord";
    case "vk":
      return localize(locale, "ВКонтакте", "VK");
    case "site":
      return localize(locale, "Сайт команды", "Team site");
    default:
      return hostOf(link.url);
  }
}

function primaryLabel(link: TeamLink, locale: UiLocale) {
  if (link.label) return link.label;
  const service = link.kind === "patreon" ? "Patreon" : "Boosty";
  return localize(locale, `Поддержать на ${service}`, `Support on ${service}`);
}

interface TeamLinksProps {
  links: TeamLink[];
  classes: { title: string; primary: string; externalMark: string; chips: string; chip: string };
}

export function TeamLinks({ links, classes }: TeamLinksProps) {
  const locale = useUiLocale((state) => state.locale);
  const external = localize(locale, "(внешняя ссылка)", "(external link)");

  // The array order is the position: `PUT /links` stores the list whole, so
  // re-sorting here would silently disagree with what the team arranged.
  const primaryIndex = links.findIndex((link) => link.kind === "boosty" || link.kind === "patreon");
  const primary = primaryIndex >= 0 ? links[primaryIndex] : null;
  const rest = links.filter((_, index) => index !== primaryIndex);

  if (!links.length) return null;

  return (
    <nav aria-label={localize(locale, "Ссылки команды", "Team links")}>
      <p className={classes.title}>{localize(locale, "Поддержать команду", "Support the team")}</p>

      {primary && (
        <a
          href={primary.url}
          target="_blank"
          rel="noopener noreferrer nofollow"
          className={`btn btn-primary ${classes.primary}`}
        >
          <Heart className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{primaryLabel(primary, locale)}</span>
          <ExternalLink className={`h-3 w-3 ${classes.externalMark}`} aria-hidden="true" />
          <span className="sr-only">{external}</span>
        </a>
      )}

      {rest.length > 0 && (
        <div className={classes.chips}>
          {rest.map((link, index) => {
            const Icon = ICONS[link.kind] ?? Link2;
            return (
              <a
                key={`${link.kind}-${link.url}-${index}`}
                href={link.url}
                target="_blank"
                rel="noopener noreferrer nofollow"
                className={classes.chip}
              >
                <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{link.label || defaultLabel(link, locale)}</span>
                <span className="sr-only">{external}</span>
              </a>
            );
          })}
        </div>
      )}
    </nav>
  );
}
