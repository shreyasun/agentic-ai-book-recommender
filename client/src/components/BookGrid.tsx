"use client";

import React from "react";
import { BookOpen, Check, ExternalLink, Star, ThumbsUp } from "lucide-react";
import type { BookCardItem } from "@/types/books";

export function getBookLikeKey(book: Pick<BookCardItem, "title" | "author">): string {
  return `${book.title.trim().toLowerCase()}::${(book.author || "").trim().toLowerCase()}`;
}

interface BookGridProps {
  books: BookCardItem[];
  likedBooks?: Record<string, string>;
  likeNotice?: string | null;
  onLikeBook?: (book: BookCardItem) => void;
}

export function BookGrid({
  books,
  likedBooks = {},
  likeNotice,
  onLikeBook,
}: BookGridProps) {
  return (
    <section className="flex-1 min-w-0 bg-stone-100/70 overflow-y-auto px-6 py-5">
      <div className="max-w-6xl mx-auto">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 className="text-lg font-semibold text-stone-900 tracking-tight">
              Recommended Books
            </h2>
            <p className="text-xs text-stone-500">
              Explore your Goodreads matches and new discoveries · Click 👍 to
              save a book to your <span className="font-medium text-stone-700">to-read</span>{" "}
              library &amp; AI memory (existing shelves like{" "}
              <span className="font-medium text-stone-700">read</span> are preserved)
            </p>
          </div>
          {books.length > 0 && (
            <span className="text-xs font-medium text-stone-600 bg-white border border-stone-200 px-2.5 py-1 rounded-full shrink-0">
              {books.length} {books.length === 1 ? "pick" : "picks"}
            </span>
          )}
        </div>

        {likeNotice && (
          <div className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs text-emerald-900">
            {likeNotice}
          </div>
        )}

        {books.length === 0 ? (
          <div className="bg-white border border-dashed border-stone-300 rounded-2xl p-10 text-center">
            <BookOpen className="w-8 h-8 text-stone-400 mx-auto mb-2.5" />
            <p className="text-sm font-medium text-stone-700">
              No book cards to display yet
            </p>
            <p className="text-xs text-stone-500 mt-1">
              Ask the librarian for recommendations or upload your Goodreads CSV
              to get started.
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-5">
            {books.map((book, idx) => {
              const likeKey = getBookLikeKey(book);
              const savedShelf = likedBooks[likeKey];
              const isLiked = Boolean(savedShelf);
              const effectiveShelf = book.shelf || savedShelf || null;
              const normalizedBookShelf = (book.shelf || "")
                .trim()
                .toLowerCase()
                .replace(/^in\s+/, "");
              const isAlreadyToRead = normalizedBookShelf === "to-read";

              const isDiscovery =
                !effectiveShelf &&
                (book.source === "global" ||
                  book.source === "curated_catalog" ||
                  !book.shelf);

              const goodreadsUrl =
                book.goodreads_url ||
                `https://www.goodreads.com/search?q=${encodeURIComponent(
                  `${book.title} ${book.author}`
                )}`;

              const googleBooksUrl = book.preview_link?.includes("books.google.")
                ? book.preview_link
                : null;

              return (
                <article
                  key={`${book.id ?? book.title}-${idx}`}
                  className="group bg-white border border-stone-200/90 rounded-2xl overflow-hidden shadow-xs hover:shadow-md hover:border-amber-300 transition-all flex flex-col"
                >
                  <div className="relative aspect-[3/4] bg-stone-100 overflow-hidden">
                    {book.thumbnail ? (
                      <img
                        src={book.thumbnail}
                        alt={book.title}
                        className="w-full h-full object-cover group-hover:scale-[1.02] transition-transform duration-300"
                      />
                    ) : (
                      <div className="w-full h-full flex items-center justify-center text-stone-400">
                        <BookOpen className="w-8 h-8" />
                      </div>
                    )}

                    {/* Top-left shelf / source badge */}
                    {book.shelf ? (
                      <span className="absolute top-2.5 left-2.5 max-w-[62%] truncate text-[11px] font-medium bg-stone-900/80 text-white backdrop-blur-xs px-2 py-0.5 rounded-md">
                        in {book.shelf}
                      </span>
                    ) : savedShelf ? (
                      <span className="absolute top-2.5 left-2.5 max-w-[68%] truncate text-[11px] font-medium bg-emerald-800/90 text-white backdrop-blur-xs px-2 py-0.5 rounded-md">
                        Saved to {savedShelf}
                      </span>
                    ) : isDiscovery ? (
                      <span className="absolute top-2.5 left-2.5 text-[11px] font-medium bg-amber-900/85 text-amber-50 backdrop-blur-xs px-2 py-0.5 rounded-md">
                        New discovery
                      </span>
                    ) : null}

                    {/* Top-right star rating badge */}
                    {typeof book.rating === "number" && book.rating > 0 ? (
                      <span className="absolute top-2.5 right-2.5 inline-flex items-center gap-1 text-[11px] font-semibold bg-amber-50/95 text-amber-900 border border-amber-200/80 backdrop-blur-xs px-2 py-0.5 rounded-md shadow-2xs">
                        <Star className="w-3 h-3 fill-amber-500 text-amber-500" />
                        {book.rating.toFixed(1)}
                      </span>
                    ) : null}
                  </div>

                  <div className="p-3.5 flex-1 flex flex-col justify-between gap-2.5">
                    <div>
                      <h3 className="text-sm font-semibold text-stone-900 line-clamp-2 leading-snug">
                        {book.title}
                      </h3>
                      <p className="text-xs text-stone-500 mt-0.5 line-clamp-1">
                        {book.author || "Unknown Author"}
                      </p>
                    </div>

                    <div className="mt-3 pt-2.5 border-t border-stone-200/70 flex flex-col gap-1.5 text-xs font-medium">
                      <a
                        href={goodreadsUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={(e) => e.stopPropagation()}
                        className="inline-flex items-center gap-1 text-amber-800 hover:text-amber-950 transition-colors"
                      >
                        <span>View on Goodreads</span>
                        <ExternalLink className="w-3.5 h-3.5" />
                      </a>

                      {googleBooksUrl && (
                        <a
                          href={googleBooksUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          onClick={(e) => e.stopPropagation()}
                          className="inline-flex items-center gap-1 text-stone-600 hover:text-stone-900 transition-colors"
                        >
                          <span>View on Google Books</span>
                          <ExternalLink className="w-3.5 h-3.5" />
                        </a>
                      )}

                      {onLikeBook && !isAlreadyToRead && (
                        <button
                          type="button"
                          disabled={isLiked}
                          onClick={(e) => {
                            e.stopPropagation();
                            onLikeBook(book);
                          }}
                          title={
                            book.shelf
                              ? `Save thumbs-up to your '${book.shelf}' library & AI memory`
                              : "Save this book to your 'to-read' library & AI memory"
                          }
                          aria-label={
                            isLiked
                              ? `Saved ${book.title} to ${savedShelf} memory`
                              : `Thumbs up ${book.title} to save to library memory`
                          }
                          className={`mt-1 inline-flex items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                            isLiked
                              ? "border-emerald-200 bg-emerald-50 text-emerald-800 cursor-default"
                              : "border-stone-200 bg-stone-50 text-stone-700 hover:border-amber-300 hover:bg-amber-50 hover:text-amber-900"
                          }`}
                        >
                          {isLiked ? (
                            <>
                              <Check className="w-3.5 h-3.5" />
                              <span>Saved in {savedShelf} memory</span>
                            </>
                          ) : (
                            <>
                              <ThumbsUp className="w-3.5 h-3.5" />
                              <span>
                                {book.shelf
                                  ? `Like (keep in ${book.shelf})`
                                  : "Add to to-read"}
                              </span>
                            </>
                          )}
                        </button>
                      )}
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}