"use client";

import React, { useState, useEffect, useCallback } from "react";
import { BookOpen, ExternalLink, User, Upload, LogOut, Loader2 } from "lucide-react";
import type {
  AuthUser,
  BookCardItem,
  ChatMessage,
  UploadProgressState,
} from "@/types/books";
import {
  authFetch,
  extractBooksFromResponse,
  setStoredAuthToken,
} from "@/lib/books";
import { AuthScreen } from "@/components/AuthScreen";
import { UploadProgressBadge } from "@/components/UploadProgressBadge";
import { GoodreadsUploadModal } from "@/components/GoodreadsUploadModal";
import { LibrarianChat } from "@/components/LibrarianChat";
import { BookGrid, getBookLikeKey } from "@/components/BookGrid";

const WELCOME_MESSAGE: ChatMessage = {
  id: "welcome",
  role: "assistant",
  content:
    "Ask for book recommendations, search your Goodreads shelves, or update a book's reading status. Recommended picks will show up in the grid on the right.",
};

export default function HomePage() {
  const [authUser, setAuthUser] = useState<AuthUser | null>(null);
  const [isCheckingAuth, setIsCheckingAuth] = useState(true);

  const [messages, setMessages] = useState<ChatMessage[]>([WELCOME_MESSAGE]);
  const [books, setBooks] = useState<BookCardItem[]>([]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [sessionId, setSessionId] = useState<string>("");

  const [isUploadOpen, setIsUploadOpen] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] =
    useState<UploadProgressState | null>(null);
  const [likedBooks, setLikedBooks] = useState<Record<string, string>>({});
  const [likeNotice, setLikeNotice] = useState<string | null>(null);

  const syncUploadStatus = useCallback(async () => {
    try {
      const res = await authFetch("/api/v1/books/upload/status");
      if (!res.ok) return;
      const data: UploadProgressState = await res.json();
      if (data.status !== "idle") {
        setUploadProgress(data);
      }
    } catch {
      // Backend may be starting up or unreachable
    }
  }, []);

  useEffect(() => {
    setSessionId(`session_${crypto.randomUUID()}`);
  }, []);

  useEffect(() => {
    let cancelled = false;

    async function checkSession() {
      try {
        const res = await authFetch("/api/v1/auth/me");
        if (!res.ok) {
          if (res.status === 401) {
            setStoredAuthToken(null);
          }
          if (!cancelled) setAuthUser(null);
          return;
        }
        const data = await res.json();
        if (!cancelled && data?.user) {
          setAuthUser(data.user as AuthUser);
        }
      } catch {
        if (!cancelled) setAuthUser(null);
      } finally {
        if (!cancelled) setIsCheckingAuth(false);
      }
    }

    checkSession();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (authUser) {
      syncUploadStatus();
    }
  }, [authUser, syncUploadStatus]);

  async function handleLogout() {
    try {
      await authFetch("/api/v1/auth/logout", { method: "POST" });
    } catch {
      // Clear local session state even if network call fails
    }
    setStoredAuthToken(null);
    setAuthUser(null);
    setMessages([WELCOME_MESSAGE]);
    setBooks([]);
    setUploadProgress(null);
    setLikedBooks({});
    setDislikedBooks({});
    setLikeNotice(null);
    setSessionId(`session_${crypto.randomUUID()}`);
  }

  const [dislikedBooks, setDislikedBooks] = useState<Record<string, boolean>>({});

  async function handleDislikeBook(book: BookCardItem) {
    const key = getBookLikeKey(book);
    if (dislikedBooks[key]) return;

    setDislikedBooks((prev) => ({ ...prev, [key]: true }));
    setLikeNotice(`Won't recommend "${book.title}" again.`);

    try {
      const response = await authFetch("/api/v1/books/dislike", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: book.title,
          author: book.author || "Unknown Author",
          description: book.description ?? null,
          thumbnail: book.thumbnail ?? null,
          preview_link: book.preview_link ?? null,
        }),
      });

      if (response.status === 401) {
        setStoredAuthToken(null);
        setAuthUser(null);
        return;
      }

      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : `Failed to dislike book (${response.status})`
        );
      }

      if (typeof data?.message === "string" && data.message) {
        setLikeNotice(data.message);
      }
    } catch (err) {
      setDislikedBooks((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      setLikeNotice(
        err instanceof Error
          ? `Could not save dislike preference: ${err.message}`
          : "Could not save dislike preference."
      );
    }
  }

  async function handleLikeBook(book: BookCardItem) {
    const key = getBookLikeKey(book);
    if (likedBooks[key]) return;

    const optimisticShelf = book.shelf || "to-read";
    setLikedBooks((prev) => ({ ...prev, [key]: optimisticShelf }));
    setLikeNotice(
      book.shelf
        ? `Adding "${book.title}" (on your '${book.shelf}' shelf) to your AI taste memory...`
        : `Saving "${book.title}" to your 'to-read' library & AI memory in the background...`
    );

    try {
      const response = await authFetch("/api/v1/books/like", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: book.title,
          author: book.author || "Unknown Author",
          description: book.description ?? null,
          thumbnail: book.thumbnail ?? null,
          preview_link: book.preview_link ?? null,
          shelf: book.shelf ?? null,
        }),
      });

      if (response.status === 401) {
        setStoredAuthToken(null);
        setAuthUser(null);
        return;
      }

      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(
          typeof data?.detail === "string"
            ? data.detail
            : `Failed to save book (${response.status})`
        );
      }

      const confirmedShelf =
        typeof data?.shelf === "string" && data.shelf
          ? data.shelf
          : optimisticShelf;
      setLikedBooks((prev) => ({ ...prev, [key]: confirmedShelf }));
      if (typeof data?.message === "string" && data.message) {
        setLikeNotice(data.message);
      }
    } catch (err) {
      setLikedBooks((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      setLikeNotice(
        err instanceof Error
          ? `Could not save book to memory: ${err.message}`
          : "Could not save book to memory."
      );
    }
  }

  useEffect(() => {
    if (!authUser || uploadProgress?.status !== "processing") return;

    const interval = setInterval(async () => {
      try {
        const res = await authFetch("/api/v1/books/upload/status");
        if (res.status === 401) {
          clearInterval(interval);
          setStoredAuthToken(null);
          setAuthUser(null);
          return;
        }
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
  }, [authUser, uploadProgress?.status]);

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
      const response = await authFetch("/api/v1/agent/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          prompt: trimmed,
          session_id: sessionId || `session_${crypto.randomUUID()}`,
        }),
      });

      if (response.status === 401) {
        setStoredAuthToken(null);
        setAuthUser(null);
        return;
      }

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

      const response = await authFetch("/api/v1/books/upload", {
        method: "POST",
        body: formData,
      });

      if (response.status === 401) {
        setStoredAuthToken(null);
        setAuthUser(null);
        return;
      }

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

  if (isCheckingAuth) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-stone-50 text-stone-600 text-sm gap-2">
        <Loader2 className="w-4 h-4 animate-spin text-amber-800" />
        <span>Checking session...</span>
      </div>
    );
  }

  if (!authUser) {
    return (
      <AuthScreen
        onAuthenticated={(user) => {
          setAuthUser(user);
          setMessages([WELCOME_MESSAGE]);
          setBooks([]);
          setSessionId(`session_${crypto.randomUUID()}`);
        }}
      />
    );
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

          <div className="flex items-center gap-2 pl-1">
            <div
              className="hidden sm:inline-flex items-center gap-1.5 rounded-lg bg-stone-100 border border-stone-200 px-2.5 py-1.5 text-xs text-stone-700"
              title={authUser.email}
            >
              <User className="w-3.5 h-3.5 text-amber-900" />
              <span className="max-w-[140px] truncate">
                {authUser.name || authUser.email}
              </span>
            </div>

            <button
              type="button"
              onClick={handleLogout}
              className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white hover:bg-stone-100 px-2.5 py-1.5 text-xs font-medium text-stone-700 transition-colors"
              title="Sign out"
            >
              <LogOut className="w-3.5 h-3.5" />
              <span>Sign out</span>
            </button>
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
            <BookGrid
              books={books}
              likedBooks={likedBooks}
              likeNotice={likeNotice}
              onLikeBook={handleLikeBook}
              dislikedBooks={dislikedBooks}
              onDislikeBook={handleDislikeBook}
            />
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