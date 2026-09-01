"use client";

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "react-query";
import { fetchLibrary, addToLibrary, removeFromLibrary, updateLibraryStatus } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { LIBRARY_STATUS_LABELS, type LibraryEntry, type LibraryStatus } from "@/types/types";
import { BookOpen, Check } from "lucide-react";
import { localize, useUiLocale } from "@/stores/ui-locale";

const STATUS_LABELS_EN: Record<LibraryStatus, string> = { reading: "Reading", completed: "Completed", on_hold: "On hold", dropped: "Dropped", plan_to_read: "Plan to read" };

export function AddToLibraryButton({ titleId }: { titleId: number }) {
  const { isAuthenticated } = useAuth();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [showMenu, setShowMenu] = useState(false);
  const queryClient = useQueryClient();

  const { data: library } = useQuery(
    "library",
    () => fetchLibrary(),
    { enabled: isAuthenticated },
  );

  const existing = library?.find((e) => e.title_id === titleId);

  const addMutation = useMutation(
    (status: LibraryStatus) => addToLibrary({ title_id: titleId, status }),
    { onSuccess: (entry) => { queryClient.setQueryData<LibraryEntry[]>("library", (items) => items ? [...items.filter((item) => item.id !== entry.id), entry] : [entry]); setShowMenu(false); } },
  );

  const updateMutation = useMutation(
    (status: LibraryStatus) => updateLibraryStatus(existing!.id, status),
    { onSuccess: (entry) => { queryClient.setQueryData<LibraryEntry[]>("library", (items) => (items ?? []).map((item) => item.id === entry.id ? entry : item)); setShowMenu(false); } },
  );

  const removeMutation = useMutation(
    () => removeFromLibrary(existing!.id),
    { onSuccess: () => { queryClient.setQueryData<LibraryEntry[]>("library", (items) => (items ?? []).filter((item) => item.id !== existing!.id)); setShowMenu(false); } },
  );

  if (!isAuthenticated) {
    return null;
  }

  if (existing) {
    return (
      <div className="relative">
        <button
          className="btn btn-secondary"
          onClick={() => setShowMenu(!showMenu)}
          disabled={removeMutation.isLoading || updateMutation.isLoading}
        >
          <Check className="w-4 h-4 inline mr-1" />
          {l("В библиотеке", "In library")} ({locale === "en" ? STATUS_LABELS_EN[existing.status as LibraryStatus] : LIBRARY_STATUS_LABELS[existing.status] ?? existing.status})
        </button>
        {showMenu && (
          <div className="absolute top-full left-0 mt-1 bg-card border border-border rounded-md shadow-lg z-50 min-w-[180px]">
            {(Object.keys(LIBRARY_STATUS_LABELS) as LibraryStatus[]).map((status) => (
              <button key={status} className="block w-full text-left px-3 py-2 text-sm hover:bg-muted transition-colors" onClick={() => updateMutation.mutate(status)} disabled={updateMutation.isLoading}>
                {locale === "en" ? STATUS_LABELS_EN[status] : LIBRARY_STATUS_LABELS[status]}
              </button>
            ))}
            <button className="block w-full text-left px-3 py-2 text-sm text-red-500 hover:bg-muted transition-colors" onClick={() => removeMutation.mutate()} disabled={removeMutation.isLoading}>
              {l("Удалить из библиотеки", "Remove from library")}
            </button>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="relative">
      <button
        className="btn btn-secondary"
        onClick={() => setShowMenu(!showMenu)}
      >
        <BookOpen className="w-4 h-4 inline mr-1" />
        {l("В библиотеку", "Add to library")}
      </button>
      {showMenu && (
        <div className="absolute top-full left-0 mt-1 bg-card border border-border rounded-md shadow-lg z-50 min-w-[160px]">
          {(Object.keys(LIBRARY_STATUS_LABELS) as LibraryStatus[]).map((status) => (
            <button
              key={status}
              className="block w-full text-left px-3 py-2 text-sm hover:bg-muted transition-colors"
              onClick={() => addMutation.mutate(status)}
              disabled={addMutation.isLoading}
            >
              {locale === "en" ? STATUS_LABELS_EN[status] : LIBRARY_STATUS_LABELS[status]}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
