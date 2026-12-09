export interface AuthUser {
  id: string;
  email: string;
  name?: string | null;
  created_at?: string | null;
}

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

export interface UploadProgressState {
  status: "idle" | "uploading" | "processing" | "completed" | "error";
  filename?: string;
  processed: number;
  total: number;
  percent: number;
  message: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  books?: BookCardItem[];
}