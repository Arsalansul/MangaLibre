"use client";

import { useQuery } from "react-query";
import { fetchBugReportConfig } from "@/lib/api";
import type { BugReportConfig } from "@/types/types";

/**
 * Whether the bug form exists on this deploy, and the limit it enforces.
 *
 * One query key for every caller, so the floating button and the reader ask
 * once between them and a reader who leaves the reader page does not pay for
 * the answer twice.
 *
 * `retry: false` because a failed ask is itself the answer: a deploy with no
 * Telegram bot should show no entry point at all rather than one that opens a
 * form and then fails on send. `undefined` until it is known, so nothing
 * renders in the meantime.
 */
export function useBugReportConfig(enabled = true): BugReportConfig | undefined {
  const { data } = useQuery(["bug-report-config"], fetchBugReportConfig, {
    enabled,
    staleTime: Infinity,
    retry: false,
  });
  return data;
}
