"use client";

import React, { useState, useRef, useEffect } from "react";
import {
  Send,
  BookOpen,
  ExternalLink,
  Sparkles,
  User,
  Loader2,
  Library,
  Globe,
  Upload,
  X,
  FileSpreadsheet,
  CheckCircle2,
  AlertCircle,
} from "lucide-react";

export interface BookCardItem {
  id?: string;
  title: string;
  author: string;
  description?: string | null;
  thumbnail?: string | null;
  preview_link?: string | null;
  goodreads_url?: string | null;
  shelf?: string | null;
  rating?: number | null;
  source?: "library" | "global" | string;
  similarity_score?: number | null;
}

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  books?: BookCardItem[];
}

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000";

const STARTER_PROMPTS = [
  "Find me a fast-paced sci-fi thriller that hooks you right away",
  "Recommend something similar to the highest-rated books in my library",
  "What unread books are sitting on my to-read shelf right now?",
];

function getGoodreadsUrl(book: BookCardItem): string {
  if (book.goodreads_url && book.goodreads_url.trim()) {
    return book.goodreads_url.trim();
  }
  const query = `${book.title} ${book.author ?? ""}`.trim();
  return `https://www.goodreads.com/search?q=${encodeURIComponent(query)}`;
}

function extractBooksFromResponse(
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
          id: typeof item.id === "string" ? item.id : `book-${index}`,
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

  // Fallback: extract "**Title** by Author" patterns if backend only returned text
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

function renderFormattedText(text: string) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={i} className="font-semibold text-stone-950">
          {part.slice(2, -2)}
        </strong>
      );
    }
    return <React.Fragment key={i}>{part}</React.Fragment>;
  });
}

export default function HomePage() {
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: "welcome",
      role: "assistant",
      content:
        "Ask for book recommendations, search your Goodreads shelves, or update a book's reading status. Recommended picks will show up in the grid on the right.",
    },
  ]);
  const [books, setBooks] = useState<BookCardItem[]>([]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(null);

  // Upload modal state
  const [isUploadOpen, setIsUploadOpen] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadStatus, setUploadStatus] = useState<{
    type: "success" | "error";
    message: string;
  } | null>(null);

  const chatEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isLoading]);

  async function sendPrompt(promptText: string) {
    const trimmed = promptText.trim();
    if (!trimmed || isLoading) return;

    const userMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      role: "user",
      content: trimmed,
    };

    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    setIsLoading(true);

    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/agent/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: trimmed,
          ...(sessionId ? { session_id: sessionId } : {}),
        }),
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : `Request failed (${response.status})`
        );
      }

      if (typeof data.session_id === "string") {
        setSessionId(data.session_id);
      }

      const replyText =
        typeof data.response === "string"
          ? data.response
          : typeof data.reply === "string"
          ? data.reply
          : typeof data.message === "string"
          ? data.message
          : "Here are the books I found for you.";

      const returnedBooks = extractBooksFromResponse(data, replyText);

      const assistantMsg: ChatMessage = {
        id: `assistant-${Date.now()}`,
        role: "assistant",
        content: replyText,
        books: returnedBooks,
      };

      setMessages((prev) => [...prev, assistantMsg]);

      if (returnedBooks.length > 0) {
        setBooks(returnedBooks);
      }
    } catch (err) {
      const errorText =
        err instanceof Error
          ? err.message
          : "Something went wrong talking to the librarian agent.";
      setMessages((prev) => [
        ...prev,
        {
          id: `error-${Date.now()}`,
          role: "assistant",
          content: `Error: ${errorText}`,
        },
      ]);
    } finally {
      setIsLoading(false);
    }
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    sendPrompt(input);
  }

  async function handleGoodreadsUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedFile || isUploading) return;

    setIsUploading(true);
    setUploadStatus(null);

    try {
      const formData = new FormData();
      formData.append("file", selectedFile);

      // Adjust path if your FastAPI upload route uses a different name
      const response = await fetch(`${API_BASE_URL}/api/v1/books/upload`, {
        method: "POST",
        body: formData,
      });

      const data = await response.json().catch(() => ({}));

      if (!response.ok) {
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : `Upload failed (${response.status})`
        );
      }

      setUploadStatus({
        type: "success",
        message:
          typeof data?.message === "string"
            ? data.message
            : `Uploaded "${selectedFile.name}" and indexed books into the vector DB.`,
      });
      setSelectedFile(null);
    } catch (err) {
      setUploadStatus({
        type: "error",
        message:
          err instanceof Error
            ? err.message
            : "Could not upload Goodreads export.",
      });
    } finally {
      setIsUploading(false);
    }
  }

  return (
    <div className="min-h-screen flex flex-col bg-stone-50 text-stone-900">
      {/* Header */}
      <header className="h-16 px-6 border-b border-stone-200 bg-white flex items-center justify-between shrink-0">
        <div className="flex items-center gap-5">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-lg bg-amber-900 text-amber-50 flex items-center justify-center">
              <BookOpen className="w-5 h-5" />
            </div>
            <span className="font-semibold text-base tracking-tight text-stone-900">
              Agentic AI Book Recommender
            </span>
          </div>

          <span className="h-4 w-px bg-stone-200" aria-hidden="true" />

          <a
            href="https://www.goodreads.com"
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-sm font-medium text-amber-900 hover:text-amber-700 transition-colors"
          >
            <span>goodreads books</span>
            <ExternalLink className="w-3.5 h-3.5" />
          </a>
        </div>

        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => {
              setUploadStatus(null);
              setIsUploadOpen(true);
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-stone-50 hover:bg-amber-50 hover:border-amber-300 px-3 py-1.5 text-xs font-medium text-stone-800 transition-colors"
          >
            <Upload className="w-3.5 h-3.5 text-amber-900" />
            <span>Upload Goodreads</span>
          </button>

          <div
            className="w-9 h-9 rounded-full border border-stone-300 bg-stone-100 flex items-center justify-center text-stone-600"
            title="Reader Profile"
          >
            <User className="w-4 h-4" />
          </div>
        </div>
      </header>

      {/* Main Split Workspace */}
      <main className="flex-1 grid grid-cols-1 lg:grid-cols-12 overflow-hidden">
        {/* Left: Chat UI */}
        <section className="lg:col-span-5 border-b lg:border-b-0 lg:border-r border-stone-200 bg-white flex flex-col h-[calc(100vh-7rem)]">
          <div className="px-5 py-3 border-b border-stone-100 flex items-center justify-between">
            <span className="text-xs font-medium uppercase tracking-wider text-stone-500">
              Librarian Chat
            </span>
            <span className="inline-flex items-center gap-1 text-xs text-amber-800 bg-amber-50 px-2 py-0.5 rounded-full">
              <Sparkles className="w-3 h-3" />
              Agent Ready
            </span>
          </div>

          {/* Message Feed */}
          <div className="flex-1 overflow-y-auto p-5 space-y-4">
            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`flex flex-col ${
                  msg.role === "user" ? "items-end" : "items-start"
                }`}
              >
                <div
                  className={`max-w-[88%] rounded-2xl px-4 py-3 text-sm leading-relaxed whitespace-pre-wrap ${
                    msg.role === "user"
                      ? "bg-amber-900 text-white rounded-br-sm"
                      : "bg-stone-100 text-stone-800 rounded-bl-sm"
                  }`}
                >
                  {msg.role === "user"
                    ? msg.content
                    : renderFormattedText(msg.content)}
                </div>
                {msg.books && msg.books.length > 0 && (
                  <span className="mt-1 text-[11px] text-stone-400">
                    Updated grid with {msg.books.length}{" "}
                    {msg.books.length === 1 ? "book" : "books"}
                  </span>
                )}
              </div>
            ))}

            {isLoading && (
              <div className="flex items-center gap-2 text-sm text-stone-500 bg-stone-100 w-fit px-4 py-2.5 rounded-2xl">
                <Loader2 className="w-4 h-4 animate-spin text-amber-800" />
                Searching shelves & recommendations...
              </div>
            )}

            <div ref={chatEndRef} />
          </div>

          {/* Starter Chips */}
          {messages.length <= 1 && (
            <div className="px-5 pb-3 flex flex-wrap gap-1.5">
              {STARTER_PROMPTS.map((starter) => (
                <button
                  key={starter}
                  type="button"
                  onClick={() => sendPrompt(starter)}
                  className="text-left text-xs px-3 py-1.5 rounded-full border border-stone-200 bg-stone-50 hover:bg-amber-50 hover:border-amber-300 text-stone-700 transition-colors"
                >
                  {starter}
                </button>
              ))}
            </div>
          )}

          {/* Input Form */}
          <form
            onSubmit={handleSubmit}
            className="p-4 border-t border-stone-200 bg-white flex items-center gap-2"
          >
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask for a vibe, genre, or shelf lookup..."
              disabled={isLoading}
              className="flex-1 rounded-xl border border-stone-300 px-3.5 py-2.5 text-sm focus:outline-none focus:border-amber-800 disabled:opacity-50"
            />
            <button
              type="submit"
              disabled={isLoading || !input.trim()}
              className="rounded-xl bg-amber-900 text-white px-4 py-2.5 text-sm font-medium hover:bg-amber-800 disabled:opacity-40 transition-colors flex items-center gap-1.5"
            >
              <Send className="w-4 h-4" />
            </button>
          </form>
        </section>

        {/* Right: Recommended Books Grid View */}
        <section className="lg:col-span-7 flex flex-col h-[calc(100vh-7rem)] overflow-y-auto p-6">
          <div className="flex items-center justify-between mb-5">
            <div>
              <h1 className="text-lg font-semibold text-stone-900">
                Recommended Books
              </h1>
              <p className="text-xs text-stone-500">
                Click any cover to open the book on Goodreads
              </p>
            </div>
            {books.length > 0 && (
              <span className="text-xs font-medium text-stone-600 bg-stone-200/70 px-2.5 py-1 rounded-full">
                {books.length} {books.length === 1 ? "pick" : "picks"}
              </span>
            )}
          </div>

          {books.length === 0 ? (
            <div className="flex-1 border-2 border-dashed border-stone-200 rounded-2xl flex flex-col items-center justify-center text-center p-8 text-stone-500">
              <BookOpen className="w-10 h-10 text-stone-300 mb-3" />
              <p className="text-sm font-medium text-stone-700">
                No books displayed yet
              </p>
              <p className="text-xs text-stone-500 max-w-sm mt-1">
                Start a prompt in the chat on the left to populate book covers,
                authors, and direct Goodreads links here.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-2 sm:grid-cols-3 xl:grid-cols-4 gap-5">
              {books.map((book, idx) => {
                const goodreadsHref = getGoodreadsUrl(book);
                return (
                  <a
                    key={book.id ?? `${book.title}-${idx}`}
                    href={goodreadsHref}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="group flex flex-col rounded-xl border border-stone-200 bg-white p-3 shadow-xs hover:shadow-md hover:border-amber-400 transition-all"
                  >
                    {/* Cover */}
                    <div className="relative aspect-[2/3] w-full overflow-hidden rounded-lg bg-stone-100 mb-3">
                      {book.thumbnail ? (
                        <img
                          src={book.thumbnail}
                          alt={book.title}
                          referrerPolicy="no-referrer"
                          className="h-full w-full object-cover group-hover:scale-[1.03] transition-transform duration-200"
                        />
                      ) : (
                        <div className="h-full w-full flex flex-col items-center justify-center p-3 text-center bg-gradient-to-br from-amber-50 to-stone-200 text-stone-600">
                          <BookOpen className="w-7 h-7 text-amber-800/60 mb-1.5" />
                          <span className="text-xs font-medium line-clamp-3">
                            {book.title}
                          </span>
                        </div>
                      )}

                      {/* Source / Shelf Pill */}
                      {(book.source || book.shelf) && (
                        <span className="absolute top-2 left-2 inline-flex items-center gap-1 rounded-md bg-stone-900/80 px-2 py-0.5 text-[10px] font-medium text-white backdrop-blur-xs">
                          {book.source === "library" ? (
                            <Library className="w-2.5 h-2.5" />
                          ) : (
                            <Globe className="w-2.5 h-2.5" />
                          )}
                          {book.shelf || book.source}
                        </span>
                      )}
                    </div>

                    {/* Title & Author */}
                    <h2 className="text-sm font-semibold text-stone-900 line-clamp-2 group-hover:text-amber-900 transition-colors">
                      {book.title}
                    </h2>
                    <p className="text-xs text-stone-500 line-clamp-1 mt-0.5">
                      {book.author}
                    </p>

                    <div className="mt-auto pt-2.5 flex items-center justify-between text-[11px] text-amber-800 font-medium">
                      <span>View on Goodreads</span>
                      <ExternalLink className="w-3 h-3 opacity-70 group-hover:opacity-100" />
                    </div>
                  </a>
                );
              })}
            </div>
          )}
        </section>
      </main>

      {/* Footer */}
      <footer className="h-12 pl-16 pr-6 border-t border-stone-200 bg-white flex items-center justify-between text-xs text-stone-500 shrink-0">
        <span>Agentic AI Book Recommender</span>
        <a
            href="https://www.goodreads.com"
            target="_blank"
            rel="noopener noreferrer"
            className="hover:text-amber-900 transition-colors"
        >
            Goodreads
        </a>
      </footer>

      {/* Upload Goodreads Modal */}
      {isUploadOpen && (
        <div className="fixed inset-0 z-50 bg-stone-950/50 backdrop-blur-[2px] flex items-center justify-center p-4">
          <div className="w-full max-w-md rounded-2xl border border-stone-200 bg-white p-6 shadow-xl">
            <div className="flex items-start justify-between mb-4">
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-lg bg-amber-50 border border-amber-200 text-amber-900 flex items-center justify-center">
                  <FileSpreadsheet className="w-4 h-4" />
                </div>
                <div>
                  <h2 className="text-base font-semibold text-stone-900">
                    Upload Goodreads to Vector DB
                  </h2>
                  <p className="text-xs text-stone-500">
                    Import your Goodreads library export (.csv)
                  </p>
                </div>
              </div>

              <button
                type="button"
                onClick={() => setIsUploadOpen(false)}
                className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
                aria-label="Close modal"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <form onSubmit={handleGoodreadsUpload} className="space-y-4">
              <label className="flex flex-col items-center justify-center rounded-xl border-2 border-dashed border-stone-300 bg-stone-50 hover:bg-amber-50/50 hover:border-amber-400 p-6 text-center cursor-pointer transition-colors">
                <Upload className="w-6 h-6 text-amber-900 mb-2" />
                <span className="text-xs font-medium text-stone-800">
                  {selectedFile
                    ? selectedFile.name
                    : "Choose a Goodreads CSV file"}
                </span>
                <span className="text-[11px] text-stone-500 mt-1">
                  Embeds & indexes books into your database
                </span>
                <input
                  type="file"
                  accept=".csv,text/csv"
                  className="hidden"
                  onChange={(e) => {
                    const file = e.target.files?.[0] ?? null;
                    setSelectedFile(file);
                    setUploadStatus(null);
                  }}
                />
              </label>

              {uploadStatus && (
                <div
                  className={`flex items-start gap-2 rounded-xl p-3 text-xs ${
                    uploadStatus.type === "success"
                      ? "bg-emerald-50 text-emerald-800 border border-emerald-200"
                      : "bg-red-50 text-red-800 border border-red-200"
                  }`}
                >
                  {uploadStatus.type === "success" ? (
                    <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
                  ) : (
                    <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                  )}
                  <span>{uploadStatus.message}</span>
                </div>
              )}

              <div className="flex items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => setIsUploadOpen(false)}
                  className="rounded-xl border border-stone-300 px-4 py-2 text-xs font-medium text-stone-700 hover:bg-stone-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={!selectedFile || isUploading}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-amber-900 px-4 py-2 text-xs font-medium text-white hover:bg-amber-800 disabled:opacity-40"
                >
                  {isUploading && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  <span>{isUploading ? "Uploading..." : "Upload & Embed"}</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}