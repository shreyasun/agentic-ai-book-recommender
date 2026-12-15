"use client";

import React from "react";
import {
  BookOpen,
  Check,
  ExternalLink,
  Star,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import type { BookCardItem } from "@/types/books";

export function getBookLikeKey(
  book: Pick<BookCardItem, "title" | "author">
): string {
  return `${book.title.trim().toLowerCase()}::${(book.author || "")
    .trim()
    .toLowerCase()}`;
}

function getCoverCandidates(book: BookCardItem): string[] {
  const urls: string[] = [];
  if (book.thumbnail?.trim()) {
    urls.push(book.thumbnail.trim());
  }
  const rawIsbn = (book as BookCardItem & { isbn?: string | null }).isbn;
  const cleanIsbn = rawIsbn?.replace(/[^0-9Xx]/g, "").trim();
  if (cleanIsbn) {
    urls.push(
      `https://covers.openlibrary.org/b/isbn/${cleanIsbn}-L.jpg?default=false`
    );
  }
  return Array.from(new Set(urls));
}

function BookCover({
  book,
  savedShelf,
  isDiscovery,
}: {
  book: BookCardItem;
  savedShelf?: string;
  isDiscovery: boolean;
}) {
  const candidates = React.useMemo(
    () => getCoverCandidates(book),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [book.thumbnail, (book as BookCardItem & { isbn?: string | null }).isbn]
  );
  const [candidateIdx, setCandidateIdx] = React.useState(0);

  React.useEffect(() => {
    setCandidateIdx(0);
  }, [candidates]);

  const activeSrc = candidates[candidateIdx] ?? null;

  const handleImageError = () => {
    setCandidateIdx((prev) => prev + 1);
  };

  return (
    <div className="relative aspect-[3/4] bg-stone-100 overflow-hidden">
      {activeSrc ? (
        <img
          src={activeSrc}
          alt={book.title}
          onError={handleImageError}
          className="w-full h-full object-cover group-hover:scale-[1.02] transition-transform duration-300"
        />
      ) : (
        <div className="w-full h-full bg-gradient-to-br from-amber-50 via-stone-100 to-stone-200/90 p-4 flex flex-col justify-between border-b border-stone-200/60">
          <div className="pt-7 flex items-center gap-1.5 text-amber-900/50">
            <BookOpen className="w-4 h-4 shrink-0" />
            <span className="text-[10px] font-semibold uppercase tracking-wider">
              Cover unavailable
            </span>
          </div>

          <div className="my-auto py-3 px-3 rounded-xl bg-white/75 border border-stone-200/80 shadow-2xs">
            <p className="text-xs font-semibold text-stone-800 line-clamp-3 leading-snug">
              {book.title}
            </p>
            {book.author && (
              <p className="text-[11px] text-stone-500 mt-1 line-clamp-1">
                {book.author}
              </p>
            )}
          </div>

          <div className="h-1 w-10 rounded-full bg-amber-900/20 mx-auto" />
        </div>
      )}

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

      {typeof book.rating === "number" && book.rating > 0 ? (
        <span className="absolute top-2.5 right-2.5 inline-flex items-center gap-1 text-[11px] font-semibold bg-amber-50/95 text-amber-900 border border-amber-200/80 backdrop-blur-xs px-2 py-0.5 rounded-md shadow-2xs">
          <Star className="w-3 h-3 fill-amber-500 text-amber-500" />
          {book.rating.toFixed(1)}
        </span>
      ) : null}
    </div>
  );
}

interface BookGridProps {
  books: BookCardItem[];
  likedBooks?: Record<string, string>;
  dislikedBooks?: Record<string, boolean>;
  likeNotice?: string | null;
  onLikeBook?: (book: BookCardItem) => void;
  onDislikeBook?: (book: BookCardItem) => void;
}

export function BookGrid({
  books,
  likedBooks = {},
  dislikedBooks = {},
  likeNotice,
  onLikeBook,
  onDislikeBook,
}: BookGridProps) {
  const visibleBooks = books.filter(
    (book) => !dislikedBooks[getBookLikeKey(book)]
  );

  return (
    <section className="flex-1 min-w-0 bg-stone-100/70 overflow-y-auto px-6 py-5">
      <div className="max-w-6xl mx-auto">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 className="text-lg font-semibold text-stone-900 tracking-tight">
              Recommended Books
            </h2>
            <p className="text-xs text-stone-500">
              Explore your Goodreads matches and new discoveries · Save picks to{" "}
              <span className="font-medium text-stone-700">to-read</span> or
              hide ones you don&apos;t want to see again
            </p>
          </div>
          {visibleBooks.length > 0 && (
            <span className="text-xs font-medium text-stone-600 bg-white border border-stone-200 px-2.5 py-1 rounded-full shrink-0">
              {visibleBooks.length}{" "}
              {visibleBooks.length === 1 ? "pick" : "picks"}
            </span>
          )}
        </div>

        {likeNotice && (
          <div className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs text-emerald-900">
            {likeNotice}
          </div>
        )}

        {visibleBooks.length === 0 ? (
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
            {visibleBooks.map((book, idx) => {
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
                : `https://www.google.com/search?tbm=bks&q=${encodeURIComponent(
                    `${book.title} ${book.author}`
                  )}`;

              const showLikeBtn = Boolean(onLikeBook && !isAlreadyToRead);
              const showDislikeBtn = Boolean(onDislikeBook && !isLiked);

              return (
                <article
                  key={`${book.id ?? book.title}-${idx}`}
                  className="group bg-white border border-stone-200/90 rounded-2xl overflow-hidden shadow-xs hover:shadow-md hover:border-amber-300 transition-all flex flex-col"
                >
                  <BookCover
                    book={book}
                    savedShelf={savedShelf}
                    isDiscovery={isDiscovery}
                  />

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
                        className="inline-flex items-center gap-1 text-stone-800 hover:text-amber-950 transition-colors"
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

                      {showLikeBtn && (
                        <button
                          type="button"
                          disabled={isLiked}
                          onClick={(e) => {
                            e.stopPropagation();
                            onLikeBook?.(book);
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
                          className={`mt-1 w-full inline-flex items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors ${
                            isLiked
                              ? "border-emerald-200 bg-emerald-50 text-emerald-800 cursor-default"
                              : "border-stone-200 bg-stone-50 text-stone-700 hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-800"
                          }`}
                        >
                          {isLiked ? (
                            <>
                              <Check className="w-3.5 h-3.5 shrink-0" />
                              <span>Saved in {savedShelf} memory</span>
                            </>
                          ) : (
                            <>
                              <ThumbsUp className="w-3.5 h-3.5 shrink-0" />
                              <span>
                                {book.shelf
                                  ? `Like (keep in ${book.shelf})`
                                  : "Add to to-read"}
                              </span>
                            </>
                          )}
                        </button>
                      )}

                      {showDislikeBtn && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onDislikeBook?.(book);
                          }}
                          title="Don't recommend this book again"
                          aria-label={`Don't recommend ${book.title} again`}
                          className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg border border-stone-200 bg-stone-50 px-2.5 py-1.5 text-xs font-medium text-stone-600 hover:border-red-300 hover:bg-red-50 hover:text-red-700 transition-colors"
                        >
                          <ThumbsDown className="w-3.5 h-3.5 shrink-0" />
                          <span>Don&apos;t see this again</span>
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