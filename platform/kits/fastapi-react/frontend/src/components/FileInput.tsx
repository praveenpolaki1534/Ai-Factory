import clsx from 'clsx';
import { File as FileIcon, FileImage, FileSpreadsheet, FileText, Paperclip, UploadCloud, X } from 'lucide-react';
import {
  forwardRef,
  useEffect,
  useId,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type FocusEventHandler,
  type ReactNode,
} from 'react';

import type { ControlSize } from './Button';
import { Progress } from './Feedback';

/** "2.4 MB", "820 KB". */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 10 || Number.isInteger(value) ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

const KIND_NAMES: Record<string, string> = {
  'image/*': 'Images',
  'video/*': 'Videos',
  'image/webp': 'WebP',
  'image/jpeg': 'JPEG',
  'audio/*': 'Audio',
  'application/pdf': 'PDF',
  'text/csv': 'CSV',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'XLSX',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'DOCX',
};

/** "PNG, JPG or PDF": the accepted types in words, from an `accept` attribute. */
export function describeAccept(accept: string | undefined): string {
  if (!accept) return '';
  const names = accept
    .split(',')
    .map((token) => token.trim())
    .filter(Boolean)
    .map((token) => KIND_NAMES[token] ?? (token.startsWith('.') ? token.slice(1).toUpperCase() : (token.split('/')[1] ?? token).toUpperCase()));
  const unique = [...new Set(names)];
  return unique.length <= 1 ? (unique[0] ?? '') : `${unique.slice(0, -1).join(', ')} or ${unique[unique.length - 1]}`;
}

/** Whether `file` matches an `accept` attribute (".pdf", "image/*", "image/png"). */
export function accepts(file: File, accept: string | undefined): boolean {
  if (!accept) return true;
  const name = file.name.toLowerCase();
  const type = (file.type || '').toLowerCase();
  return accept
    .split(',')
    .map((token) => token.trim().toLowerCase())
    .filter(Boolean)
    .some((token) => (token.startsWith('.') ? name.endsWith(token) : token.endsWith('/*') ? type.startsWith(token.slice(0, -1)) : type === token));
}

export interface FileRejection {
  file: File;
  reason: string;
}

function check(files: File[], { accept, maxSize, maxFiles }: { accept?: string; maxSize?: number; maxFiles?: number }) {
  const accepted: File[] = [];
  const rejected: FileRejection[] = [];
  for (const file of files) {
    if (!accepts(file, accept)) rejected.push({ file, reason: `${file.name} is not ${describeAccept(accept) ? `a ${describeAccept(accept)} file` : 'an accepted type'}.` });
    else if (maxSize !== undefined && file.size > maxSize) rejected.push({ file, reason: `${file.name} is larger than ${formatBytes(maxSize)}.` });
    else if (maxFiles !== undefined && accepted.length >= maxFiles) rejected.push({ file, reason: `Only ${maxFiles} file${maxFiles === 1 ? '' : 's'} can be added.` });
    else accepted.push(file);
  }
  return { accepted, rejected };
}

/** Puts `files` in a native file input, so a plain form submission sends them (where supported). */
function syncInput(input: HTMLInputElement | null, files: File[]) {
  if (!input || typeof DataTransfer === 'undefined') return;
  try {
    const transfer = new DataTransfer();
    files.forEach((file) => transfer.items.add(file));
    input.files = transfer.files;
  } catch {
    // an older browser: the files still reach onChange
  }
}

function iconFor(file: File) {
  if (file.type.startsWith('image/')) return FileImage;
  if (/sheet|csv|excel/.test(file.type) || /\.(csv|xlsx?)$/i.test(file.name)) return FileSpreadsheet;
  if (/pdf|text|word|document/.test(file.type)) return FileText;
  return FileIcon;
}

/** An object URL for an image file, revoked when it is no longer shown. */
function useThumbnail(file: File): string | null {
  const [url, setUrl] = useState<string | null>(null);
  // Made and revoked by the same effect, so a re-run (StrictMode) never shows a revoked URL.
  useEffect(() => {
    if (!file.type.startsWith('image/') || typeof URL.createObjectURL !== 'function') return undefined;
    const made = URL.createObjectURL(file);
    setUrl(made);
    return () => {
      URL.revokeObjectURL(made);
      setUrl(null);
    };
  }, [file]);
  return url;
}

export function FileChip({ file, progress, onRemove, disabled }: { file: File; progress?: number; onRemove?: () => void; disabled?: boolean }) {
  const thumbnail = useThumbnail(file);
  const Icon = iconFor(file);
  return (
    <li className="file-chip">
      {thumbnail ? <img className="file-thumb" src={thumbnail} alt="" /> : <span className="file-thumb file-thumb-icon"><Icon size={18} aria-hidden /></span>}
      <span className="file-meta">
        <span className="file-name" title={file.name}>
          {file.name}
        </span>
        <span className="file-size">{progress !== undefined && progress < 100 ? `Uploading… ${Math.round(progress)}%` : formatBytes(file.size)}</span>
        {progress !== undefined && progress < 100 ? <Progress value={progress} size="sm" label={`Uploading ${file.name}`} /> : null}
      </span>
      {onRemove && !disabled ? (
        <button type="button" className="icon-button icon-button-sm" aria-label={`Remove ${file.name}`} onClick={onRemove}>
          <X size={16} aria-hidden />
        </button>
      ) : null}
    </li>
  );
}

type AriaProps = {
  'aria-label'?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean | 'true' | 'false';
  'aria-required'?: boolean;
};

export interface FileDropzoneProps extends AriaProps {
  id?: string;
  name?: string;
  /** The accepted types, as the input's accept attribute: "image/*,.pdf". Shown in words. */
  accept?: string;
  multiple?: boolean;
  /** The largest file, in bytes; shown, and larger files are refused with a message. */
  maxSize?: number;
  maxFiles?: number;
  value?: File[];
  defaultValue?: File[];
  onChange?: (files: File[]) => void;
  /** Files refused (wrong type, too large, too many), with the reason. */
  onReject?: (rejections: FileRejection[]) => void;
  /** Upload progress (0-100) of a file, while it uploads. */
  progress?: (file: File) => number | undefined;
  /** What is dropped: "Drop a file" by default ("Drop your CV"). */
  title?: ReactNode;
  disabled?: boolean;
  required?: boolean;
  className?: string;
  onBlur?: FocusEventHandler<HTMLInputElement>;
}

/**
 * A file upload: drop files on the zone or browse (click, Enter or Space). Says what is accepted
 * and how large; lists the chosen files with a thumbnail, size, progress and a remove button;
 * refuses wrong types and sizes with a message. A real file input does the work, so it is
 * keyboard operable and labelled by its Field.
 *
 *   <Field label="Invoice PDF" hint="The signed copy.">
 *     <FileDropzone accept=".pdf" maxSize={5 * MB} value={files} onChange={setFiles} />
 *   </Field>
 */
export const FileDropzone = forwardRef<HTMLInputElement, FileDropzoneProps>(function FileDropzone(props, ref) {
  const {
    id,
    name,
    accept,
    multiple,
    maxSize,
    maxFiles,
    value,
    defaultValue,
    onChange,
    onReject,
    progress,
    title,
    disabled,
    required,
    className,
    onBlur,
    'aria-label': ariaLabel,
    'aria-describedby': ariaDescribedBy,
    'aria-invalid': ariaInvalid,
    'aria-required': ariaRequired,
  } = props;
  const generated = useId();
  const inputId = id ?? generated;
  const hintId = `${inputId}-accepts`;
  const controlled = value !== undefined;
  const [own, setOwn] = useState<File[]>(defaultValue ?? []);
  const files = useMemo(() => (controlled ? (value ?? []) : own), [controlled, value, own]);
  const [dragging, setDragging] = useState(false);
  const [rejected, setRejected] = useState<FileRejection[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const depth = useRef(0);
  useImperativeHandle(ref, () => input.current as HTMLInputElement);

  useEffect(() => syncInput(input.current, files), [files]);

  function set(next: File[]) {
    if (!controlled) setOwn(next);
    onChange?.(next);
  }

  function add(list: FileList | File[] | null) {
    if (!list || disabled) return;
    const incoming = [...list];
    const room = multiple ? (maxFiles !== undefined ? Math.max(0, maxFiles - files.length) : undefined) : 1;
    const { accepted, rejected: refused } = check(incoming, { accept, maxSize, maxFiles: room });
    setRejected(refused);
    if (refused.length) onReject?.(refused);
    if (accepted.length) set(multiple ? [...files, ...accepted] : accepted.slice(0, 1));
    else syncInput(input.current, files);
  }

  function onDrag(event: DragEvent, kind: 'enter' | 'over' | 'leave' | 'drop') {
    if (disabled || !event.dataTransfer?.types?.includes('Files')) return;
    event.preventDefault();
    if (kind === 'enter') depth.current += 1;
    if (kind === 'leave') depth.current = Math.max(0, depth.current - 1);
    if (kind === 'drop') {
      depth.current = 0;
      add(event.dataTransfer.files);
    }
    setDragging(depth.current > 0 && kind !== 'drop');
  }

  const accepted = describeAccept(accept);
  const limits = [accepted, maxSize !== undefined ? `up to ${formatBytes(maxSize)}${multiple ? ' each' : ''}` : '', maxFiles !== undefined && multiple ? `${maxFiles} files at most` : '']
    .filter(Boolean)
    .join(' · ');
  const invalid = Boolean(ariaInvalid === true || ariaInvalid === 'true' || rejected.length);

  return (
    <div className={clsx('file-field', className)}>
      <div
        className={clsx('dropzone', dragging && 'dropzone-active', invalid && 'dropzone-invalid', disabled && 'dropzone-disabled')}
        onDragEnter={(event) => onDrag(event, 'enter')}
        onDragOver={(event) => onDrag(event, 'over')}
        onDragLeave={(event) => onDrag(event, 'leave')}
        onDrop={(event) => onDrag(event, 'drop')}
      >
        <input
          ref={input}
          id={inputId}
          type="file"
          className="file-native"
          name={name}
          accept={accept}
          multiple={multiple}
          disabled={disabled}
          required={required && files.length === 0}
          aria-label={ariaLabel}
          aria-describedby={clsx(limits && hintId, ariaDescribedBy) || undefined}
          aria-invalid={invalid || undefined}
          aria-required={required || ariaRequired || undefined}
          onChange={(event) => add(event.target.files)}
          onBlur={onBlur}
        />
        <label htmlFor={inputId} className="dropzone-body">
          <span className="dropzone-icon">
            <UploadCloud size={22} aria-hidden />
          </span>
          <span className="dropzone-title">
            {dragging ? (
              <strong>Drop to add</strong>
            ) : (
              <>
                <strong>{title ?? (multiple ? 'Drop files' : files.length ? 'Drop another file' : 'Drop a file')}</strong> or <span className="dropzone-browse">browse</span>
              </>
            )}
          </span>
          {limits ? (
            <span className="dropzone-hint" id={hintId}>
              {limits}
            </span>
          ) : null}
        </label>
      </div>
      {files.length ? (
        <ul className="file-list" aria-label="Chosen files">
          {files.map((file, index) => (
            <FileChip
              key={`${file.name}-${file.size}-${index}`}
              file={file}
              progress={progress?.(file)}
              disabled={disabled}
              onRemove={() => {
                set(files.filter((_, i) => i !== index));
                input.current?.focus();
              }}
            />
          ))}
        </ul>
      ) : null}
      {rejected.length ? (
        <ul className="file-errors" role="alert">
          {rejected.map((rejection, index) => (
            <li key={index}>{rejection.reason}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
});

export interface FileInputProps extends AriaProps {
  id?: string;
  name?: string;
  accept?: string;
  maxSize?: number;
  value?: File | null;
  defaultValue?: File | null;
  onChange?: (file: File | null) => void;
  onReject?: (rejection: FileRejection) => void;
  placeholder?: string;
  disabled?: boolean;
  required?: boolean;
  controlSize?: ControlSize;
  className?: string;
}

/**
 * One file in a control the size of an Input: the chosen file's name, a "Browse" button and a
 * clear button. For a form row; FileDropzone where uploading is the main task.
 */
export const FileInput = forwardRef<HTMLInputElement, FileInputProps>(function FileInput(props, ref) {
  const {
    id,
    name,
    accept,
    maxSize,
    value,
    defaultValue,
    onChange,
    onReject,
    placeholder = 'No file chosen',
    disabled,
    required,
    controlSize = 'md',
    className,
    'aria-label': ariaLabel,
    'aria-describedby': ariaDescribedBy,
    'aria-invalid': ariaInvalid,
    'aria-required': ariaRequired,
  } = props;
  const generated = useId();
  const inputId = id ?? generated;
  const controlled = value !== undefined;
  const [own, setOwn] = useState<File | null>(defaultValue ?? null);
  const file = controlled ? (value ?? null) : own;
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  useImperativeHandle(ref, () => input.current as HTMLInputElement);

  useEffect(() => syncInput(input.current, file ? [file] : []), [file]);

  function set(next: File | null) {
    if (!controlled) setOwn(next);
    onChange?.(next);
  }

  function choose(list: FileList | null) {
    const picked = list?.[0];
    if (!picked) return;
    const { accepted, rejected } = check([picked], { accept, maxSize });
    if (rejected.length) {
      setError(rejected[0].reason);
      onReject?.(rejected[0]);
      syncInput(input.current, file ? [file] : []);
      return;
    }
    setError(null);
    set(accepted[0]);
  }

  const Icon = file ? iconFor(file) : Paperclip;
  const errorId = `${inputId}-file-error`;
  return (
    <span className={clsx('file-input-wrap', className)}>
      <span className={clsx('input', 'file-input', controlSize !== 'md' && `input-${controlSize}`, (error || ariaInvalid === true || ariaInvalid === 'true') && 'file-input-invalid', disabled && 'file-input-disabled')}>
        <Icon className="file-input-icon" size={16} aria-hidden />
        <span className={clsx('file-input-name', !file && 'select-placeholder')} title={file?.name}>
          {file ? file.name : placeholder}
        </span>
        {file ? <span className="file-input-size">{formatBytes(file.size)}</span> : null}
        {file && !disabled ? (
          <button type="button" className="icon-button icon-button-sm" aria-label={`Remove ${file.name}`} onClick={() => set(null)}>
            <X size={14} aria-hidden />
          </button>
        ) : null}
        <label htmlFor={inputId} className={clsx('btn', 'btn-secondary', 'btn-sm', 'file-input-browse')} aria-hidden>
          Browse
        </label>
        <input
          ref={input}
          id={inputId}
          type="file"
          className="file-native"
          name={name}
          accept={accept}
          disabled={disabled}
          required={required && !file}
          aria-label={ariaLabel}
          aria-describedby={clsx(error && errorId, ariaDescribedBy) || undefined}
          aria-invalid={Boolean(error) || ariaInvalid || undefined}
          aria-required={required || ariaRequired || undefined}
          onChange={(event) => choose(event.target.files)}
        />
      </span>
      {error ? (
        <span className="file-input-error" id={errorId} role="alert">
          {error}
        </span>
      ) : null}
    </span>
  );
});
