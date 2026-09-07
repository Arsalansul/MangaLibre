"use client";

import { useEffect, useRef, useState } from "react";
import { localize, useUiLocale } from "@/stores/ui-locale";

interface TeamDescriptionProps {
  text: string;
  className: string;
  openClassName: string;
  toggleClassName: string;
}

export function TeamDescription({ text, className, openClassName, toggleClassName }: TeamDescriptionProps) {
  const locale = useUiLocale((state) => state.locale);
  const ref = useRef<HTMLParagraphElement | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [truncated, setTruncated] = useState(false);

  // The toggle only earns its place when the clamp actually cut something off,
  // which nothing but the laid-out element can tell us.
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const measure = () => setTruncated(node.scrollHeight > node.clientHeight + 1);
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [text]);

  return (
    <>
      <p ref={ref} className={expanded ? `${className} ${openClassName}` : className}>
        {text}
      </p>
      {truncated && !expanded && (
        <button type="button" className={toggleClassName} onClick={() => setExpanded(true)}>
          {localize(locale, "Показать полностью", "Show more")}
        </button>
      )}
    </>
  );
}
