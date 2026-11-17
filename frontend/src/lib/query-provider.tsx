"use client";

import { QueryClient, QueryClientProvider } from "react-query";
import { useEffect, useState, type ReactNode } from "react";

export function QueryProvider({ children }: { children: ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 60_000,
            retry: 1,
          },
        },
      }),
  );

  useEffect(() => {
    const clearPrivateData = () => {
      queryClient.removeQueries("library");
      queryClient.removeQueries("library-state");
    };
    window.addEventListener("auth:logout", clearPrivateData);
    return () => window.removeEventListener("auth:logout", clearPrivateData);
  }, [queryClient]);

  return (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
}
