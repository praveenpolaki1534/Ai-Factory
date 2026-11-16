/**
 * Read-only Monaco editor (lazy chunk). One editor instance; one model per open file so switching
 * tabs keeps scroll position and selection. The API has no file write endpoint: agents change files
 * through tasks, so the editor never accepts input.
 */
import type * as Monaco from "monaco-editor";
import { useEffect, useRef } from "react";

import { configureMonaco, IDE_FONT, IDE_THEME } from "@/features/files/monaco";

export interface CodeEditorProps {
  /** Identifies the file version (ref + path); a new key gets its own model. */
  modelKey: string;
  path: string;
  content: string;
  language: string;
  /** 1-based line to reveal and highlight, e.g. from a search result. */
  line: number | null;
}

export default function CodeEditor({ modelKey, path, content, language, line }: CodeEditorProps) {
  const host = useRef<HTMLDivElement>(null);
  const editor = useRef<Monaco.editor.IStandaloneCodeEditor | null>(null);
  const models = useRef(new Map<string, Monaco.editor.ITextModel>());
  const viewStates = useRef(new Map<string, Monaco.editor.ICodeEditorViewState | null>());
  const currentKey = useRef<string | null>(null);
  const decorations = useRef<Monaco.editor.IEditorDecorationsCollection | null>(null);

  useEffect(() => {
    const monaco = configureMonaco();
    if (!host.current) return undefined;
    const instance = monaco.editor.create(host.current, {
      readOnly: true,
      domReadOnly: true,
      readOnlyMessage: { value: "Read-only. Agents change files through their tasks." },
      theme: IDE_THEME,
      fontFamily: IDE_FONT,
      fontSize: 13,
      lineHeight: 20,
      fontLigatures: true,
      automaticLayout: true,
      minimap: { enabled: true, renderCharacters: false },
      scrollBeyondLastLine: false,
      renderWhitespace: "selection",
      smoothScrolling: true,
      stickyScroll: { enabled: true },
      ariaLabel: "Code viewer",
    });
    editor.current = instance;
    decorations.current = instance.createDecorationsCollection();
    const ownedModels = models.current;
    const ownedViewStates = viewStates.current;
    return () => {
      instance.dispose();
      for (const model of ownedModels.values()) model.dispose();
      ownedModels.clear();
      ownedViewStates.clear();
      editor.current = null;
      // The next editor (React mounts twice in development) starts with no file attached.
      currentKey.current = null;
    };
  }, []);

  // Switch or refresh the model for the open file.
  useEffect(() => {
    const instance = editor.current;
    if (!instance) return;
    const monaco = configureMonaco();
    let model = models.current.get(modelKey);
    if (!model) {
      const uri = monaco.Uri.from({ scheme: "aifp", path: `/${path}`, query: modelKey });
      model = monaco.editor.createModel(content, language, uri);
      models.current.set(modelKey, model);
    } else {
      if (model.getValue() !== content) model.setValue(content);
      if (model.getLanguageId() !== language) monaco.editor.setModelLanguage(model, language);
    }
    // Attach when the file changed, and also when this editor is not showing its model (a new
    // editor instance): the key alone does not say what the editor displays.
    if (currentKey.current !== modelKey || instance.getModel() !== model) {
      if (currentKey.current && currentKey.current !== modelKey) {
        viewStates.current.set(currentKey.current, instance.saveViewState());
      }
      instance.setModel(model);
      const state = viewStates.current.get(modelKey);
      if (state) instance.restoreViewState(state);
      currentKey.current = modelKey;
    }
  }, [modelKey, path, content, language]);

  // Reveal a line requested by search or navigation.
  useEffect(() => {
    const instance = editor.current;
    if (!instance || line === null) return;
    const monaco = configureMonaco();
    instance.revealLineInCenter(line);
    instance.setPosition({ lineNumber: line, column: 1 });
    decorations.current?.set([
      {
        range: new monaco.Range(line, 1, line, 1),
        options: {
          isWholeLine: true,
          className: "aifp-line-highlight",
          linesDecorationsClassName: "aifp-line-mark",
        },
      },
    ]);
  }, [modelKey, line]);

  return (
    <div className="relative h-full min-h-64 w-full">
      <style>
        {
          ".aifp-line-highlight{background:#1e4a8a55}.aifp-line-mark{background:#60a5fa;width:3px!important;margin-left:3px}"
        }
      </style>
      <div ref={host} className="absolute inset-0" />
    </div>
  );
}
