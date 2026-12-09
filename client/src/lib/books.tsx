import React from "react";
import type { BookCardItem } from "@/types/books";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000";

const AUTH_TOKEN_STORAGE_KEY = "book_recommender_access_token";

export function getStoredAuthToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredAuthToken(token: string | null): void {
  if (typeof window === "undefined") return;
  try {
    if (token) {
      window.localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
    } else {
      window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage failures in restricted browser contexts
  }
}

export function authFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  const token = getStoredAuthToken();
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  return fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers,
    credentials: "include",
  });
}

export const STARTER_PROMPTS = [
  "Find me a fast-paced thriller that hooks you right away",
  "Recommend something similar to the highest-rated books in my library",
  "Suggest books outside my Goodreads similar to my 5-star reads",
];

export function getGoodreadsUrl(book: BookCardItem): string {
  if (book.goodreads_url && book.goodreads_url.trim()) {
    return book.goodreads_url.trim();
  }
  const query = `${book.title} ${book.author ?? ""}`.trim();
  return `https://www.goodreads.com/search?q=${encodeURIComponent(query)}`;
}

export function extractBooksFromResponse(
  data: Record<string, unknown>,
  replyText: string
): BookCardItem[] {
  const candidates = [
    data.books,
    data.recommendations,
    data.results,
    data.items,
  ];

  for (const list of candidates) {
    if (Array.isArray(list) && list.length > 0) {
      return list
        .filter((item): item is Record<string, unknown> =>
          Boolean(item && typeof item === "object")
        )
        .map((item, index) => ({
          id:
            typeof item.id === "string" || typeof item.id === "number"
              ? String(item.id)
              : `book-${index}`,
          title: String(item.title ?? "Untitled"),
          author: String(item.author ?? "Unknown Author"),
          description:
            typeof item.description === "string" ? item.description : null,
          thumbnail:
            typeof item.thumbnail === "string"
              ? item.thumbnail
              : typeof item.cover_url === "string"
              ? item.cover_url
              : null,
          preview_link:
            typeof item.preview_link === "string" ? item.preview_link : null,
          goodreads_url:
            typeof item.goodreads_url === "string"
              ? item.goodreads_url
              : typeof item.goodreadsUrl === "string"
              ? item.goodreadsUrl
              : null,
          shelf: typeof item.shelf === "string" ? item.shelf : null,
          rating: typeof item.rating === "number" ? item.rating : null,
          source: typeof item.source === "string" ? item.source : "global",
          similarity_score:
            typeof item.similarity_score === "number"
              ? item.similarity_score
              : null,
        }));
    }
  }

  const regex = /\*\*([^*]+)\*\*\s+by\s+([^\n(*]+)/gi;
  const parsed: BookCardItem[] = [];
  const seen = new Set<string>();
  let match: RegExpExecArray | null;

  while ((match = regex.exec(replyText)) !== null) {
    const title = match[1].trim();
    const author = match[2].replace(/\*+/g, "").trim();
    const key = `${title.toLowerCase()}::${author.toLowerCase()}`;
    if (title && !seen.has(key)) {
      seen.add(key);
      parsed.push({
        id: `parsed-${parsed.length}`,
        title,
        author: author || "Unknown Author",
        source: "global",
      });
    }
  }

  return parsed;
}

export function renderFormattedText(text: string) {
  const lines = text.split("\n");

  const renderInline = (line: string) => {
    const parts = line.split(/(\*\*[^*]+\*\*|\*[^*]+\*)/g);
    return parts.map((part, idx) => {
      if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
        return (
          <strong key={idx} className="font-semibold text-stone-950">
            {part.slice(2, -2)}
          </strong>
        );
      }
      if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
        return (
          <em key={idx} className="italic text-stone-700">
            {part.slice(1, -1)}
          </em>
        );
      }
      return <React.Fragment key={idx}>{part}</React.Fragment>;
    });
  };

  return (
    <div className="space-y-1.5">
      {lines.map((rawLine, i) => {
        const line = rawLine.trim();

        if (!line) {
          return <div key={i} className="h-1" />;
        }
        if (line === "---") {
          return <hr key={i} className="border-stone-200 my-2" />;
        }
        if (line.startsWith("### ")) {
          return (
            <h3
              key={i}
              className="text-xs font-semibold uppercase tracking-wide text-amber-900 pt-1"
            >
              {renderInline(line.slice(4))}
            </h3>
          );
        }
        if (/^[-*]\s+/.test(line)) {
          return (
            <div key={i} className="flex gap-2 pl-1">
              <span className="text-amber-800 select-none">•</span>
              <span className="flex-1">{renderInline(line.replace(/^[-*]\s+/, ""))}</span>
            </div>
          );
        }
        if (/^\d+\.\s+/.test(line)) {
          const match = line.match(/^(\d+\.)\s+(.*)$/);
          return (
            <div key={i} className="flex gap-2 pl-1">
              <span className="font-medium text-amber-900 select-none">
                {match?.[1]}
              </span>
              <span className="flex-1">{renderInline(match?.[2] ?? line)}</span>
            </div>
          );
        }

        return <p key={i}>{renderInline(rawLine)}</p>;
      })}
    </div>
  );
}