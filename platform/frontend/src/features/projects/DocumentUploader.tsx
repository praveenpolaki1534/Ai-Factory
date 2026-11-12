import { Upload } from "lucide-react";
import { type ChangeEvent, type DragEvent, useId, useState } from "react";

import { cn } from "@/lib/utils";

const ACCEPTED_HINT =
  "PDF, DOCX, XLSX, ZIP, images (PNG, JPEG, GIF, WebP), Markdown, text, CSV, JSON, YAML and source files";

/** File picker + drop zone. Type and safety checks happen on the server (09 SC-24/SC-25). */
export function DropZone({
  onFiles,
  disabled,
}: {
  onFiles: (files: File[]) => void;
  disabled?: boolean;
}) {
  const id = useId();
  const [over, setOver] = useState(false);
  const pick = (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (files.length) onFiles(files);
  };
  const drop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    setOver(false);
    if (disabled) return;
    const files = Array.from(event.dataTransfer.files);
    if (files.length) onFiles(files);
  };
  return (
    <label
      htmlFor={id}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => {
        setOver(false);
      }}
      onDrop={drop}
      className={cn(
        "relative flex cursor-pointer flex-col items-center gap-2 rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm transition-colors focus-within:ring-2 focus-within:ring-ring",
        over && "border-ring bg-muted",
        disabled && "cursor-not-allowed opacity-50",
      )}
    >
      <Upload aria-hidden="true" className="size-5 text-muted-foreground" />
      <span className="font-medium">Drop files here or choose files</span>
      <span className="text-muted-foreground">{ACCEPTED_HINT}. Up to 20 files per upload.</span>
      <input id={id} type="file" multiple className="sr-only" disabled={disabled} onChange={pick} />
    </label>
  );
}
