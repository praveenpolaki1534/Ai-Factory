/**
 * xterm.js loaded on demand: this module (and its CSS) is only imported when a terminal opens,
 * so the logs view stays light.
 */
import "@xterm/xterm/css/xterm.css";

import { FitAddon } from "@xterm/addon-fit";
import { Terminal } from "@xterm/xterm";

export interface TerminalHandle {
  write: (data: string) => void;
  onData: (listener: (data: string) => void) => void;
  fit: () => { cols: number; rows: number };
  focus: () => void;
  dispose: () => void;
}

export function createTerminal(element: HTMLElement): TerminalHandle {
  const terminal = new Terminal({
    cursorBlink: true,
    convertEol: false,
    fontFamily: '"JetBrains Mono Variable", "JetBrains Mono", ui-monospace, monospace',
    fontSize: 13,
    scrollback: 5000,
    theme: {
      background: "#0b1a30",
      foreground: "#d7e2f3",
      cursor: "#60a5fa",
      selectionBackground: "#1d3659",
    },
  });
  const fitAddon = new FitAddon();
  terminal.loadAddon(fitAddon);
  terminal.open(element);
  const fit = () => {
    try {
      fitAddon.fit();
    } catch {
      // the element is not laid out yet; keep the current size
    }
    return { cols: terminal.cols, rows: terminal.rows };
  };
  fit();
  const subscriptions: { dispose: () => void }[] = [];
  return {
    write: (data) => {
      terminal.write(data);
    },
    onData: (listener) => {
      subscriptions.push(terminal.onData(listener));
    },
    fit,
    focus: () => {
      terminal.focus();
    },
    dispose: () => {
      for (const s of subscriptions) s.dispose();
      terminal.dispose();
    },
  };
}
