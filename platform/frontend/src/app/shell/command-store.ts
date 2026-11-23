import { useEffect } from "react";
import { create } from "zustand";

interface CommandBarState {
  open: boolean;
  setOpen: (open: boolean) => void;
}

/** Whether the command bar (Ctrl/⌘ K) is open; any control can open it. */
export const useCommandBar = create<CommandBarState>((set) => ({
  open: false,
  setOpen: (open) => {
    set({ open });
  },
}));

/** Opens and closes the command bar on Ctrl K / ⌘ K from anywhere in the signed-in app. */
export function useCommandShortcut() {
  const setOpen = useCommandBar((s) => s.setOpen);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setOpen(!useCommandBar.getState().open);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
    };
  }, [setOpen]);
}
