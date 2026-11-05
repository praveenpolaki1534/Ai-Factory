import { create } from "zustand";

import { ApiProblem } from "@/api/http";

export type ToastTone = "ok" | "fail" | "info";

export interface Toast {
  id: number;
  tone: ToastTone;
  title: string;
  detail: string | null;
}

interface ToastStore {
  toasts: Toast[];
  push: (toast: Omit<Toast, "id">) => void;
  dismiss: (id: number) => void;
}

let nextId = 1;

export const useToasts = create<ToastStore>((set) => ({
  toasts: [],
  push: (toast) => {
    const id = nextId++;
    set((s) => ({ toasts: [...s.toasts.slice(-3), { ...toast, id }] }));
    setTimeout(
      () => {
        set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }));
      },
      toast.tone === "fail" ? 9000 : 5000,
    );
  },
  dismiss: (id) => {
    set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }));
  },
}));

export const toast = {
  ok(title: string, detail: string | null = null) {
    useToasts.getState().push({ tone: "ok", title, detail });
  },
  info(title: string, detail: string | null = null) {
    useToasts.getState().push({ tone: "info", title, detail });
  },
  /** Show what the API said; never a vague "something went wrong" when we know more. */
  error(title: string, error: unknown) {
    const detail =
      error instanceof ApiProblem
        ? (error.problem?.detail ?? error.problem?.title ?? error.message)
        : error instanceof Error
          ? error.message
          : null;
    useToasts.getState().push({ tone: "fail", title, detail });
  },
};
