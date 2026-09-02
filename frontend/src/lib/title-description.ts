const OFFICIAL_SOURCE_LABEL = /\b(official|original|webtoon|translation|publisher|licensed)\b|официаль|оригинал|перевод/i;
const MARKDOWN_LINK = /\[([^\]]+)]\((https?:\/\/[^\s)]+)\)/gi;

/**
 * MangaDex descriptions often end in a catalogue of official reading sources.
 * MangaLibre does not display those external-source references, while keeping
 * the original description intact in the local catalogue.
 */
export function descriptionForDisplay(value: string): string {
  return value
    .split(/\r?\n/)
    .map((line) => {
      if (/^\s*-{3,}\s*$/.test(line)) return "";
      const onlyOfficialLink = /^\s*(?:[-*•]\s*)?\[([^\]]+)]\(https?:\/\/[^\s)]+\)\s*$/i.exec(line);
      if (onlyOfficialLink && OFFICIAL_SOURCE_LABEL.test(onlyOfficialLink[1])) return "";
      return line.replace(MARKDOWN_LINK, (_match, label: string) => (
        OFFICIAL_SOURCE_LABEL.test(label) ? "" : label
      ));
    })
    .map((line) => line
      .replace(/\s+(?:[-–—•|])\s+(?=(?:[-–—•|])?\s*$)/g, "")
      .replace(/[ \t]+$/g, "")
      .trim())
    .filter(Boolean)
    .join("\n\n")
    .trim();
}
