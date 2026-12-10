import type { DocumentSummary } from "./types";

export const GRADE_LABELS = ["Wrong", "Partly right", "Correct"] as const;

const YOUTUBE_HOSTS = ["youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"];

export function typeLabel(doc: DocumentSummary): "PDF" | "YouTube" | "Web" | "Text" {
  if (doc.content_type === "application/pdf") return "PDF";
  try {
    const url = new URL(doc.filename ?? "");
    if (url.protocol === "http:" || url.protocol === "https:") {
      return YOUTUBE_HOSTS.includes(url.hostname) ? "YouTube" : "Web";
    }
  } catch {
    // not a link
  }
  return doc.content_type === "text/html" ? "Web" : "Text";
}

export function percent(share: number): string {
  return `${Math.round(share * 100)}%`;
}

export function plural(count: number, word: string): string {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

export function inDays(isoTime: string, now = Date.now()): string {
  const days = Math.ceil((new Date(isoTime).getTime() - now) / 86_400_000);
  return days <= 1 ? "within a day" : `in ${days} days`;
}

/** Days left until a "YYYY-MM-DD" deadline, by local calendar dates. */
export function deadlineText(deadline: string | null, today = new Date()): string | null {
  if (!deadline) return null;
  const [year, month, day] = deadline.split("-").map(Number);
  const days = Math.round((Date.UTC(year, month - 1, day) - Date.UTC(today.getFullYear(), today.getMonth(), today.getDate())) / 86_400_000);
  return days < 0 ? "Deadline passed" : days === 0 ? "Deadline today" : `${plural(days, "day")} left`;
}

// Light formatting for answers: paragraphs, "-" and "1." lists, **bold**.
// The result is plain data that React renders as text, so no HTML from the model is ever used.
export type Inline = { text: string; bold: boolean };
export type Block =
  | { kind: "p"; parts: Inline[] }
  | { kind: "ul" | "ol"; start: number; items: Inline[][] };

function inline(line: string): Inline[] {
  return line
    .split(/\*\*(.+?)\*\*/g)
    .map((text, index) => ({ text, bold: index % 2 === 1 }))
    .filter((part) => part.text);
}

export function parseAnswer(text: string): Block[] {
  const blocks: Block[] = [];
  let list: Extract<Block, { kind: "ul" | "ol" }> | null = null;
  for (const line of text.split("\n")) {
    const item = line.match(/^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$/);
    if (!item) {
      list = null;
      if (line.trim()) blocks.push({ kind: "p", parts: inline(line) });
      continue;
    }
    const kind = item[1] ? "ol" : "ul";
    if (!list || list.kind !== kind) {
      list = { kind, start: item[1] ? Number(item[1]) : 1, items: [] };
      blocks.push(list);
    }
    list.items.push(inline(item[2]));
  }
  return blocks;
}
