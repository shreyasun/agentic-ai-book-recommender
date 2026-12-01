"use client";

import React, { useRef, useEffect } from "react";
import { Send, Sparkles, Loader2 } from "lucide-react";
import type { ChatMessage } from "@/types/books";
import { STARTER_PROMPTS, renderFormattedText } from "@/lib/books";

interface LibrarianChatProps {
  messages: ChatMessage[];
  input: string;
  isLoading: boolean;
  onInputChange: (val: string) => void;
  onSendPrompt: (prompt: string) => void;
}

export function LibrarianChat({
  messages,
  input,
  isLoading,
  onInputChange,
  onSendPrompt,
}: LibrarianChatProps) {
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isLoading]);

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    onSendPrompt(input);
  }

  return (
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

      {messages.length <= 1 && (
        <div className="px-5 pb-3 flex flex-wrap gap-1.5">
          {STARTER_PROMPTS.map((starter) => (
            <button
              key={starter}
              type="button"
              onClick={() => onSendPrompt(starter)}
              className="text-left text-xs px-3 py-1.5 rounded-full border border-stone-200 bg-stone-50 hover:bg-amber-50 hover:border-amber-300 text-stone-700 transition-colors"
            >
              {starter}
            </button>
          ))}
        </div>
      )}

      <form
        onSubmit={handleSubmit}
        className="p-4 border-t border-stone-200 bg-white flex items-center gap-2"
      >
        <input
          type="text"
          value={input}
          onChange={(e) => onInputChange(e.target.value)}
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
  );
}