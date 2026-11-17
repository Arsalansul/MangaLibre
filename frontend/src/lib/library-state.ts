"use client";

import { useMutation, useQuery, useQueryClient } from "react-query";
import { fetchLibraryState, removeLibraryTitle, setLibraryTitleStatus } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { CompactLibraryEntry, LibraryEntry, LibraryStatus } from "@/types/types";

export type LibraryStateMap = Record<number, CompactLibraryEntry>;
export const LIBRARY_STATE_KEY = "library-state";

const toMap = (entries: CompactLibraryEntry[]): LibraryStateMap =>
  Object.fromEntries(entries.map((entry) => [entry.title_id, entry]));

export function useLibraryState() {
  const { isAuthenticated } = useAuth();
  return useQuery<LibraryStateMap>(LIBRARY_STATE_KEY, async () => toMap(await fetchLibraryState()), {
    enabled: isAuthenticated,
    staleTime: 60_000,
  });
}

export function useLibraryEntry(titleId: number) {
  const query = useLibraryState();
  const pending = useQuery<number>([LIBRARY_STATE_KEY, "pending", titleId], () => 0, {
    enabled: false,
    initialData: 0,
  });
  return { ...query, entry: query.data?.[titleId], isPending: (pending.data ?? 0) > 0 };
}

export function useLibraryTitleMutation(titleId: number) {
  const client = useQueryClient();
  const pendingKey = [LIBRARY_STATE_KEY, "pending", titleId];
  const changePending = (delta: number) => client.setQueryData<number>(pendingKey, (count = 0) => Math.max(0, count + delta));
  const restore = (previous?: CompactLibraryEntry) => client.setQueryData<LibraryStateMap>(LIBRARY_STATE_KEY, (state = {}) => {
    const next = { ...state };
    if (previous) next[titleId] = previous;
    else delete next[titleId];
    return next;
  });
  const syncFull = (entry?: CompactLibraryEntry) => client.setQueryData<LibraryEntry[] | undefined>("library", (items) => {
    if (!items) return items;
    if (!entry) return items.filter((item) => item.title_id !== titleId);
    return items.map((item) => item.title_id === titleId ? { ...item, id: entry.id, status: entry.status } : item);
  });
  const settle = () => {
    changePending(-1);
    void client.invalidateQueries(LIBRARY_STATE_KEY);
    if (client.getQueryData("library") !== undefined) void client.invalidateQueries("library");
    void client.invalidateQueries("personal-profile-stats");
  };

  const statusMutation = useMutation<CompactLibraryEntry, unknown, LibraryStatus, { previous?: CompactLibraryEntry }>(
    (status) => setLibraryTitleStatus(titleId, status), {
      onMutate: async (status) => {
        changePending(1);
        await client.cancelQueries(LIBRARY_STATE_KEY);
        const state = client.getQueryData<LibraryStateMap>(LIBRARY_STATE_KEY) ?? {};
        const previous = state[titleId];
        client.setQueryData<LibraryStateMap>(LIBRARY_STATE_KEY, { ...state, [titleId]: { id: previous?.id ?? -titleId, title_id: titleId, status } });
        return { previous };
      },
      onError: (_error, _status, context) => { restore(context?.previous); },
      onSuccess: (entry) => { client.setQueryData<LibraryStateMap>(LIBRARY_STATE_KEY, (state = {}) => ({ ...state, [titleId]: entry })); syncFull(entry); },
      onSettled: settle,
    },
  );
  const removeMutation = useMutation<void, unknown, void, { previous?: CompactLibraryEntry }>(
    () => removeLibraryTitle(titleId), {
      onMutate: async () => {
        changePending(1);
        await client.cancelQueries(LIBRARY_STATE_KEY);
        const state = client.getQueryData<LibraryStateMap>(LIBRARY_STATE_KEY) ?? {};
        const previous = state[titleId];
        const next = { ...state }; delete next[titleId]; client.setQueryData(LIBRARY_STATE_KEY, next);
        return { previous };
      },
      onError: (_error, _variables, context) => { restore(context?.previous); },
      onSuccess: () => { syncFull(); },
      onSettled: settle,
    },
  );
  return { statusMutation, removeMutation };
}
