"use client";

import React, { useState } from "react";
import { Upload, X, FileSpreadsheet, Loader2 } from "lucide-react";

interface GoodreadsUploadModalProps {
  isOpen: boolean;
  isUploading: boolean;
  onClose: () => void;
  onUpload: (file: File) => void;
}

export function GoodreadsUploadModal({
  isOpen,
  isUploading,
  onClose,
  onUpload,
}: GoodreadsUploadModalProps) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);

  if (!isOpen) return null;

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedFile || isUploading) return;
    const file = selectedFile;
    setSelectedFile(null);
    onUpload(file);
  }

  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 bg-stone-950/50 backdrop-blur-[2px] flex items-center justify-center p-4"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md rounded-2xl border border-stone-200 bg-white p-6 shadow-xl"
      >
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
            onClick={onClose}
            className="rounded-lg p-1 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
            aria-label="Close modal"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <label className="flex flex-col items-center justify-center rounded-xl border-2 border-dashed border-stone-300 bg-stone-50 hover:bg-amber-50/50 hover:border-amber-400 p-6 text-center cursor-pointer transition-colors">
            <Upload className="w-6 h-6 text-amber-900 mb-2" />
            <span className="text-xs font-medium text-stone-800">
              {selectedFile ? selectedFile.name : "Choose a Goodreads CSV file"}
            </span>
            <span className="text-[11px] text-stone-500 mt-1">
              Embeds & indexes books into your database
            </span>
            <input
              type="file"
              accept=".csv,text/csv"
              className="hidden"
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
            />
          </label>

          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={onClose}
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
  );
}