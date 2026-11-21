import clsx from 'clsx';
import { Camera, Trash2 } from 'lucide-react';
import { useEffect, useId, useRef, useState, type DragEvent } from 'react';

import { Button } from './Button';
import { Avatar } from './Feedback';
import { accepts, describeAccept, formatBytes } from './FileInput';

/**
 * A photo made small enough to upload: at most `max` pixels on its longer side, as WebP (or
 * JPEG), its proportions kept, nothing cropped. GIFs and files the browser cannot decode are
 * returned as they are.
 */
export async function downscaleImage(file: File, max = 512): Promise<File> {
  if (!file.type.startsWith('image/') || file.type === 'image/gif' || typeof createImageBitmap !== 'function') return file;
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, max / Math.max(bitmap.width, bitmap.height));
    if (scale === 1 && file.size < 512 * 1024) return file;
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.getContext('2d')?.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close?.();
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/webp', 0.9));
    if (!blob || blob.size >= file.size) return file;
    const type = blob.type || 'image/webp';
    const extension = type === 'image/webp' ? 'webp' : type === 'image/png' ? 'png' : 'jpg';
    return new File([blob], file.name.replace(/\.[^.]+$/, '') + `.${extension}`, { type });
  } catch {
    return file;
  }
}

export interface AvatarUploadProps {
  /** The person's name: the initials when there is no picture, and the alt text. */
  name: string;
  /** The current picture's URL. */
  src?: string | null;
  /** Called with the chosen photo, already shrunk to `resize` pixels; the preview shows meanwhile. */
  onUpload: (file: File) => Promise<void> | void;
  /** Shows "Remove" when there is a picture. */
  onRemove?: () => Promise<void> | void;
  accept?: string;
  /** The largest file accepted (after shrinking), in bytes. */
  maxSize?: number;
  /** The longer side a photo is shrunk to before upload (0 to upload it as it is). */
  resize?: number;
  /** The circle's diameter in pixels. */
  size?: number;
  disabled?: boolean;
  className?: string;
}

/**
 * A profile picture: the circle with the photo (or initials), "Upload a photo" / "Change", and
 * "Remove". A photo can be dropped on the circle too. The photo is shown at once, shrunk in the
 * browser (no cropping) and handed to `onUpload`; a failure puts the old picture back and says why.
 */
export function AvatarUpload({
  name,
  src,
  onUpload,
  onRemove,
  accept = 'image/png,image/jpeg,image/webp,image/gif',
  maxSize = 2 * 1024 * 1024,
  resize = 512,
  size = 88,
  disabled,
  className,
}: AvatarUploadProps) {
  const inputId = useId();
  const hintId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [busy, setBusy] = useState<'upload' | 'remove' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  useEffect(() => () => (preview ? URL.revokeObjectURL(preview) : undefined), [preview]);

  async function choose(file: File | undefined) {
    if (!file || disabled) return;
    setError(null);
    if (!accepts(file, accept)) {
      setError(`Choose a ${describeAccept(accept)} image.`);
      return;
    }
    const small = resize ? await downscaleImage(file, resize) : file;
    if (small.size > maxSize) {
      setError(`The photo is larger than ${formatBytes(maxSize)}.`);
      return;
    }
    if (typeof URL.createObjectURL === 'function') setPreview(URL.createObjectURL(small));
    setBusy('upload');
    try {
      await onUpload(small);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : 'The photo could not be uploaded.');
    } finally {
      setPreview(null);
      setBusy(null);
      if (input.current) input.current.value = '';
    }
  }

  async function remove() {
    if (!onRemove) return;
    setError(null);
    setBusy('remove');
    try {
      await onRemove();
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : 'The photo could not be removed.');
    } finally {
      setBusy(null);
    }
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setDragging(false);
    void choose(event.dataTransfer.files?.[0]);
  }

  const shown = preview ?? src ?? null;
  return (
    <div className={clsx('avatar-upload', className)}>
      <label
        htmlFor={inputId}
        className={clsx('avatar-upload-drop', dragging && 'avatar-upload-dragging', busy && 'avatar-upload-busy')}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <Avatar name={name} src={shown} size={size} label={shown ? `Profile picture of ${name}` : undefined} />
        {!disabled ? (
          <span className="avatar-upload-badge" aria-hidden>
            <Camera size={14} />
          </span>
        ) : null}
      </label>
      <div className="avatar-upload-side">
        <div className="avatar-upload-actions">
          <label
            htmlFor={inputId}
            className={clsx('btn', 'btn-secondary', 'btn-sm', (disabled || busy) && 'btn-disabled-label')}
            aria-hidden
          >
            {busy === 'upload' ? 'Uploading…' : src ? 'Change photo' : 'Upload a photo'}
          </label>
          {src && onRemove ? (
            <Button size="sm" variant="ghost" icon={Trash2} loading={busy === 'remove'} disabled={disabled || busy === 'upload'} onClick={remove}>
              Remove
            </Button>
          ) : null}
        </div>
        <p className="avatar-upload-hint" id={hintId}>
          {describeAccept(accept)}, up to {formatBytes(maxSize)}. Large photos are made smaller for you.
        </p>
        {error ? (
          <p className="field-message field-error" role="alert">
            {error}
          </p>
        ) : null}
      </div>
      <input
        ref={input}
        id={inputId}
        type="file"
        className="file-native"
        accept={accept}
        disabled={disabled || busy !== null}
        aria-label={src ? 'Change profile photo' : 'Upload a profile photo'}
        aria-describedby={hintId}
        onChange={(event) => void choose(event.target.files?.[0])}
      />
    </div>
  );
}
