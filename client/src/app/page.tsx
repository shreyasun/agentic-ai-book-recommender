"use client";

import React, { useState, useEffect } from "react";
import { BookOpen, ExternalLink, User, Upload } from "lucide-react";
import type {
  BookCardItem,
  ChatMessage,
  UploadProgressState,
} from "@/types/books";
import { API_BASE_URL, extractBooksFromResponse } from "@/lib/books";
import { UploadProgressBadge } from "@/components/UploadProgressBadge";
import { GoodreadsUploadModal } from "@/components/GoodreadsUploadModal";
import { LibrarianChat } from "@/components/LibrarianChat";
import { BookGrid } from "@/components/BookGrid";

export default function HomePage() {
    useEffect(() => {
  let cancelled = false;

  async function syncInitialUploadStatus() {
    try {
      const res = await fetch(`${API_BASE_URL}/api/v1/books/upload/status`);
      if (!res.ok || cancelled) return;
      const data: UploadProgressState = await res.json();
      if (!cancelled && data.status !== "idle") {
        setUploadProgress(data);
      }
    } catch {
      // Backend may be starting up or unreachable
    }
  }

  syncInitialUploadStatus();
  return () => {
    cancelled = true;
  };
}, []);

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
  const [sessionId, setSessionId] = useState<string>("");

  useEffect(() => {
    setSessionId(`session_${crypto.randomUUID()}`);
  }, []);

  function handleNewChat() {
    setMessages([]);
    setBooks([]);
    setSessionId(`session_${crypto.randomUUID()}`);
  }

  const [isUploadOpen, setIsUploadOpen] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] =
    useState<UploadProgressState | null>(null);

  useEffect(() => {
    if (uploadProgress?.status !== "processing") return;

    const interval = setInterval(async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/api/v1/books/upload/status`);
        if (!res.ok) return;
        const data: UploadProgressState = await res.json();
        setUploadProgress(data);

        if (data.status === "completed" || data.status === "error") {
          clearInterval(interval);
        }
      } catch {
        // Ignore transient polling errors while background task runs
      }
    }, 1500);

    return () => clearInterval(interval);
  }, [uploadProgress?.status]);

  async function sendPrompt(promptText: string) {
    const trimmed = promptText.trim();
    if (!trimmed || isLoading) return;

    setMessages((prev) => [
      ...prev,
      { id: `user-${Date.now()}`, role: "user", content: trimmed },
    ]);
    setInput("");
    setIsLoading(true);

    try {
      const response = await fetch(`${API_BASE_URL}/api/v1/agent/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: trimmed,
          ...(sessionId ? { session_id: sessionId } : {}),
          session_id: sessionId || `session_${crypto.randomUUID()}`,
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

      setMessages((prev) => [
        ...prev,
        {
          id: `assistant-${Date.now()}`,
          role: "assistant",
          content: replyText,
          books: returnedBooks,
        },
      ]);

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

  async function handleGoodreadsUpload(file: File) {
    if (isUploading) return;

    setIsUploading(true);
    setIsUploadOpen(false);
    setUploadProgress({
      status: "uploading",
      filename: file.name,
      processed: 0,
      total: 0,
      percent: 0,
      message: `Uploading "${file.name}"...`,
    });

    try {
      const formData = new FormData();
      formData.append("file", file);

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

      setUploadProgress({
        status: "processing",
        filename: file.name,
        processed: 0,
        total: typeof data?.total === "number" ? data.total : 0,
        percent: 0,
        message:
          typeof data?.message === "string"
            ? data.message
            : `Importing "${file.name}" in background...`,
      });
    } catch (err) {
      setUploadProgress({
        status: "error",
        filename: file.name,
        processed: 0,
        total: 0,
        percent: 0,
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
          <UploadProgressBadge
            progress={uploadProgress}
            onDismiss={() => setUploadProgress(null)}
          />

          <button
            type="button"
            onClick={() => setIsUploadOpen(true)}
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

      <main className="flex-1 grid grid-cols-1 lg:grid-cols-12 min-h-0">
        <div className="lg:col-span-5 min-w-0 flex flex-col border-r border-stone-200 bg-white">
            <LibrarianChat
            messages={messages}
            input={input}
            isLoading={isLoading}
            onInputChange={setInput}
            onSendPrompt={sendPrompt}
            />
        </div>

        <div className="lg:col-span-7 min-w-0 flex flex-col">
            <BookGrid books={books} />
        </div>
      </main>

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

      <GoodreadsUploadModal
        isOpen={isUploadOpen}
        isUploading={isUploading}
        onClose={() => setIsUploadOpen(false)}
        onUpload={handleGoodreadsUpload}
      />
    </div>
  );
}