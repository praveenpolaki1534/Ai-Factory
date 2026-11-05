/**
 * Monaco, bundled locally (never from a CDN: the browser only talks to its own origin, 09 SC-05).
 * Imported only by `CodeEditor`, which is lazy-loaded, so all of this lands in its own chunk.
 */
import * as monaco from "monaco-editor";
import CssWorker from "monaco-editor/language/css/css.worker?worker";
import EditorWorker from "monaco-editor/editor/editor.worker?worker";
import HtmlWorker from "monaco-editor/language/html/html.worker?worker";
import JsonWorker from "monaco-editor/language/json/json.worker?worker";
import TsWorker from "monaco-editor/language/typescript/ts.worker?worker";

export const IDE_THEME = "aifp-ide";
export const IDE_FONT =
  '"JetBrains Mono Variable", "JetBrains Mono", ui-monospace, "Cascadia Code", monospace';

let configured = false;

export function configureMonaco(): typeof monaco {
  if (configured) return monaco;
  configured = true;
  self.MonacoEnvironment = {
    getWorker(_workerId: string, label: string) {
      switch (label) {
        case "json":
          return new JsonWorker();
        case "css":
        case "scss":
        case "less":
          return new CssWorker();
        case "html":
        case "handlebars":
        case "razor":
          return new HtmlWorker();
        case "typescript":
        case "javascript":
          return new TsWorker();
        default:
          return new EditorWorker();
      }
    },
  };
  // Generated projects are viewed without their node_modules: semantic errors would be noise.
  monaco.typescript.typescriptDefaults.setDiagnosticsOptions({ noSemanticValidation: true });
  monaco.typescript.javascriptDefaults.setDiagnosticsOptions({ noSemanticValidation: true });

  // Colours from the --ide-* tokens in index.css.
  monaco.editor.defineTheme(IDE_THEME, {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "comment", foreground: "7d8fad", fontStyle: "italic" },
      { token: "keyword", foreground: "7fb0ff" },
      { token: "string", foreground: "8fd6aa" },
      { token: "number", foreground: "f5b971" },
      { token: "type", foreground: "c4a7ff" },
      { token: "delimiter", foreground: "9fb0cc" },
    ],
    colors: {
      "editor.background": "#0b1a30",
      "editor.foreground": "#d7e2f3",
      "editorGutter.background": "#0b1a30",
      "editorLineNumber.foreground": "#4d6185",
      "editorLineNumber.activeForeground": "#b9c6da",
      "editor.lineHighlightBackground": "#0f2340",
      "editor.lineHighlightBorder": "#0f2340",
      "editor.selectionBackground": "#1e4a8a",
      "editor.inactiveSelectionBackground": "#173a6b",
      "editorCursor.foreground": "#60a5fa",
      "editorIndentGuide.background1": "#16294a",
      "editorIndentGuide.activeBackground1": "#2a4670",
      "editorWidget.background": "#0f2340",
      "editorWidget.border": "#1d3659",
      "minimap.background": "#0b1a30",
      "scrollbarSlider.background": "#1d365999",
      "scrollbarSlider.hoverBackground": "#2a4670cc",
      "editorOverviewRuler.border": "#0b1a30",
    },
  });
  void document.fonts.ready.then(() => {
    monaco.editor.remeasureFonts();
  });
  return monaco;
}
