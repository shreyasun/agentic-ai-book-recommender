"use client";

import React from "react";
import { Loader2, CheckCircle2, AlertCircle, X } from "lucide-react";
import type { UploadProgressState } from "@/types/books";

interface UploadProgressBadgeProps {
  progress: UploadProgressState | null;
  onDismiss: () => void;
}

export function UploadProgressBadge({
  progress,
  onDismiss,
}: UploadProgressBadgeProps) {
  if (!progress || progress.status === "idle") return null;

  const isActive =
    progress.status === "uploading" || progress.status === "processing";

  return (
    <div
      className={`flex items-center gap-2.5 rounded-full border px-3 py-1.5 text-xs ${
        isActive
          ? "border-yellow-300 bg-yellow-50 text-yellow-950"
          : progress.status === "completed"
          ? "border-emerald-200 bg-emerald-50 text-emerald-800"
          : "border-red-200 bg-red-50 text-red-800"
      }`}
      title={progress.message}
    >
      {isActive && (
        <Loader2 className="w-3.5 h-3.5 animate-spin text-yellow-600 shrink-0" />
      )}
      {progress.status === "completed" && (
        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-700 shrink-0" />
      )}
      {progress.status === "error" && (
        <AlertCircle className="w-3.5 h-3.5 text-red-700 shrink-0" />
      )}

      <div className="flex flex-col min-w-[155px] max-w-[240px]">
        <div className="flex items-center justify-between gap-2 font-medium">
          <span className="truncate">
            {progress.status === "processing"
              ? `Importing ${progress.processed}/${progress.total}`
              : progress.message}
          </span>
          {progress.status === "processing" && (
            <span className="tabular-nums text-yellow-800">
              {progress.percent}%
            </span>
          )}
        </div>

        {progress.status === "processing" && (
          <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-yellow-200">
            <div
              className="h-full rounded-full bg-yellow-500 transition-all duration-300"
              style={{ width: `${progress.percent}%` }}
            />
          </div>
        )}
      </div>

      {!isActive && (
        <button
          type="button"
          onClick={onDismiss}
          className="ml-0.5 rounded-full p-0.5 hover:bg-black/5"
          aria-label="Dismiss upload status"
        >
          <X className="w-3 h-3" />
        </button>
      )}
    </div>
  );
}