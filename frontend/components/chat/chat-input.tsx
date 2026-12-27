'use client';

import { useState, useRef, useCallback, KeyboardEvent } from 'react';
import { useTranslations } from '@/lib/i18n';
import { Textarea } from '@/components/ui/textarea';
import { FileTypeIcon } from '@/components/file-type-icon';
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import {
  Plus,
  StopCircle,
  X,
  ArrowUp,
} from 'lucide-react';
import { GENERAL_UPLOAD_MAX_FILE_SIZE_BYTES } from '@/lib/constants';
import { cn } from '@/lib/utils';
import { AuthenticatedImage } from './authenticated-media';

export interface ChatInputImageReference {
  asset_ref: string;
  url: string;
}

export interface ChatInputFile {
  id: string;
  name: string;
  size: number;
  type: string;
  file: File;
  previewUrl?: string;
  /** Whether this is a document file (for file upload) vs image (for vision) */
  isDocument?: boolean;
  /** Upload progress (0-100), undefined if not uploading */
  uploadProgress?: number;
  /** Whether the file is currently being uploaded */
  isUploading?: boolean;
}

export interface AttachmentConfig {
  max_file_size: number;  // bytes
  max_files: number;
  allowed_extensions: string[];
}

interface ChatInputProps {
  value?: string;
  onChange?: (value: string) => void;
  onSubmit?: (message: string, files?: ChatInputFile[]) => void;
  onStop?: () => void;
  placeholder?: string;
  disabled?: boolean;
  isLoading?: boolean;
  isStreaming?: boolean;
  allowAttachments?: boolean;
  /** Document upload is enabled by agent attachment configuration independently of model modalities. */
  enableFileUpload?: boolean;
  /** Model-effective native input modalities that allow media selection. */
  inputModalities?: string[];
  /** Model-effective MIME restrictions, when known. */
  inputMimeTypes?: Record<string, string[]>;
  /** Document file upload configuration */
  fileUploadConfig?: AttachmentConfig | null;
  acceptedFileTypes?: string;
  maxFiles?: number;
  className?: string;
  minRows?: number;
  maxRows?: number;
  /** Whether files are currently being uploaded */
  isUploading?: boolean;
  /** External files state (for upload progress tracking) */
  files?: ChatInputFile[];
  /** Callback to update files (for upload progress tracking) */
  onFilesChange?: (files: ChatInputFile[]) => void;
  /** Selected generated images to include as reference inputs */
  imageReferences?: ChatInputImageReference[];
  /** Callback to remove a selected reference image */
  onRemoveImageReference?: (assetRef: string) => void;
}

// Document extensions supported by file upload
const DOCUMENT_EXTENSIONS = [
  '.pdf', '.docx', '.doc', '.pptx', '.ppt', '.xlsx', '.xls',
  '.txt', '.md', '.csv', '.json', '.html'
];

// MIME types for document files (used in file input accept attribute)
const DOCUMENT_MIME_TYPES = [
  'application/pdf',
  'application/msword',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.ms-powerpoint',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  'application/vnd.ms-excel',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'text/plain',
  'text/markdown',
  'text/csv',
  'application/json',
  'text/html'
];

// Check if a file is a document (for file upload) vs image (for vision)
function isDocumentFile(file: File): boolean {
  const ext = '.' + file.name.split('.').pop()?.toLowerCase();
  return DOCUMENT_EXTENSIONS.includes(ext);
}

export function ChatInput({
  value: controlledValue,
  onChange: onControlledChange,
  onSubmit,
  onStop,
  placeholder,
  disabled = false,
  isLoading = false,
  isStreaming = false,
  inputModalities,
  inputMimeTypes,
  allowAttachments: allowAttachmentsOverride,
  enableFileUpload: enableFileUploadOverride,
  fileUploadConfig = null,
  acceptedFileTypes = 'image/*,.pdf,.doc,.docx,.txt,.md',
  maxFiles = 5,
  className,
  isUploading = false,
  files: controlledFiles,
  onFilesChange,
  imageReferences = [],
  onRemoveImageReference,
}: ChatInputProps) {
  const t = useTranslations('chat.input');
  const [internalValue, setInternalValue] = useState('');
  const [internalFiles, setInternalFiles] = useState<ChatInputFile[]>([]);
  const [isComposing, setIsComposing] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const dropZoneRef = useRef<HTMLDivElement>(null);

  // Support both controlled and uncontrolled mode
  const value = controlledValue ?? internalValue;
  const onChange = onControlledChange ?? setInternalValue;
  
  // Support both controlled and uncontrolled files
  const files = controlledFiles ?? internalFiles;
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  const setFiles = onFilesChange ?? setInternalFiles;
  const isAcceptedAttachment = useCallback((file: File) => {
    if (isDocumentFile(file)) {
      const extension = '.' + file.name.split('.').pop()?.toLowerCase();
      return Boolean(enableFileUploadOverride && (fileUploadConfig?.allowed_extensions ?? DOCUMENT_EXTENSIONS).includes(extension));
    }
    const modality = file.type.split('/')[0];
    if (allowAttachmentsOverride === false || !['image', 'audio', 'video'].includes(modality)) return false;
    if (!(inputModalities ?? ['image']).includes(modality)) return false;
    const acceptedMimes = inputMimeTypes?.[modality];
    return !acceptedMimes || acceptedMimes.includes(file.type.toLowerCase());
  }, [allowAttachmentsOverride, enableFileUploadOverride, fileUploadConfig, inputModalities, inputMimeTypes]);
  const nativeModalities = new Set(inputModalities ?? ['image']);
  const allowAttachments = allowAttachmentsOverride ?? ['image', 'audio', 'video'].some((modality) => nativeModalities.has(modality));
  const enableFileUpload = enableFileUploadOverride ?? false;
  const attachmentsDisabledDuringRun = disabled || isLoading || isStreaming;

  const documentMaxFileSize = fileUploadConfig?.max_file_size || GENERAL_UPLOAD_MAX_FILE_SIZE_BYTES;
  const validateFileSize = useCallback((file: File) => {
    const maxFileSize = isDocumentFile(file) ? documentMaxFileSize : GENERAL_UPLOAD_MAX_FILE_SIZE_BYTES;
    if (file.size <= maxFileSize) return true;
    const maxFileSizeMb = Math.round(maxFileSize / 1024 / 1024);
    setFileError(t('fileTooLarge', { maxSize: maxFileSizeMb }));
    return false;
  }, [documentMaxFileSize, t]);

  const handleSubmit = useCallback(() => {
    const trimmedValue = value.trim();
    if (!trimmedValue && files.length === 0 && imageReferences.length === 0) return;
    if (disabled || isUploading) return;
    if (attachmentsDisabledDuringRun && (files.length > 0 || imageReferences.length > 0)) {
      setFileError(t('attachmentsDisabledDuringRun'));
      return;
    }

    onSubmit?.(trimmedValue, files.length > 0 ? files : undefined);
    onChange('');

    if (onFilesChange) {
      onFilesChange([]);
    } else {
      setInternalFiles([]);
    }

    files.forEach((file) => {
      if (file.previewUrl) URL.revokeObjectURL(file.previewUrl);
    });
  }, [attachmentsDisabledDuringRun, value, files, imageReferences.length, disabled, isUploading, onSubmit, onChange, onFilesChange, t]);

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Ignore Enter during IME composition (e.g., Chinese input)
    if (e.key === 'Enter' && !e.shiftKey && !isComposing) {
      e.preventDefault();
      // 如果正在运行或流式输出且当前输入为空，按回车若有 onStop 则停止运行
      if ((isLoading || isStreaming) && !value.trim() && files.length === 0 && imageReferences.length === 0) {
        onStop?.();
        return;
      }
      handleSubmit();
    }
  };

  // IME composition handlers
  const handleCompositionStart = () => setIsComposing(true);
  const handleCompositionEnd = () => setIsComposing(false);

  const handleFileSelect = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      if (attachmentsDisabledDuringRun) {
        setFileError(t('attachmentsDisabledDuringRun'));
        return;
      }
      const selectedFiles = Array.from(e.target.files || []);
      if (selectedFiles.length === 0) return;

      const acceptedFiles = selectedFiles.filter((file) => {
        if (isAcceptedAttachment(file)) return true;
        setFileError(t('invalidFileType'));
        return false;
      });
      const remainingSlots = maxFiles - files.length;
      const filesToAdd = acceptedFiles.slice(0, remainingSlots).filter(validateFileSize);
      if (filesToAdd.length === 0) return;
      setFileError(null);

      const newFiles: ChatInputFile[] = filesToAdd.map((file) => ({
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`,
        name: file.name,
        size: file.size,
        type: file.type,
        file,
        previewUrl: file.type.startsWith('image/')
          ? URL.createObjectURL(file)
          : undefined,
        isDocument: isDocumentFile(file),
      }));

      if (onFilesChange) {
        onFilesChange([...files, ...newFiles]);
      } else {
        setInternalFiles((prev) => [...prev, ...newFiles]);
      }

      // Reset input
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
    },
    [attachmentsDisabledDuringRun, files, maxFiles, onFilesChange, t, validateFileSize, isAcceptedAttachment]
  );

  const removeFile = useCallback((fileId: string) => {
    const fileToRemove = files.find((f) => f.id === fileId);
    if (fileToRemove?.previewUrl) {
      URL.revokeObjectURL(fileToRemove.previewUrl);
    }
    
    if (onFilesChange) {
      onFilesChange(files.filter((f) => f.id !== fileId));
    } else {
      setInternalFiles((prev) => prev.filter((f) => f.id !== fileId));
    }
  }, [files, onFilesChange]);

  // Handle paste event for images and files
  const handlePaste = useCallback(
    (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
      if (attachmentsDisabledDuringRun) {
        if (Array.from(e.clipboardData?.items ?? []).some((item) => item.kind === 'file')) {
          setFileError(t('attachmentsDisabledDuringRun'));
        }
        return;
      }
      // Check if any attachment feature is enabled
      if (!allowAttachments && !enableFileUpload) return;

      const items = e.clipboardData?.items;
      if (!items) return;

      const pastedFiles: File[] = [];
      for (let i = 0; i < items.length; i++) {
        const item = items[i];
        if (item.kind !== 'file') continue;
        
        const file = item.getAsFile();
        if (!file) continue;
        
        if (isAcceptedAttachment(file)) pastedFiles.push(file);
        else setFileError(t('invalidFileType'));
      }

      if (pastedFiles.length === 0) return;

      // Prevent default paste behavior for files
      e.preventDefault();

      const remainingSlots = maxFiles - files.length;
      const filesToAdd = pastedFiles.slice(0, remainingSlots).filter(validateFileSize);
      if (filesToAdd.length === 0) return;
      setFileError(null);

      const newFiles: ChatInputFile[] = filesToAdd.map((file, index) => ({
        id: `${Date.now()}-${index}-${Math.random().toString(36).slice(2, 9)}`,
        name: file.name || `pasted-image-${Date.now()}.png`,
        size: file.size,
        type: file.type,
        file,
        previewUrl: file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined,
        isDocument: isDocumentFile(file),
      }));

      if (onFilesChange) {
        onFilesChange([...files, ...newFiles]);
      } else {
        setInternalFiles((prev) => [...prev, ...newFiles]);
      }
    },
    [attachmentsDisabledDuringRun, allowAttachments, enableFileUpload, isAcceptedAttachment, files, maxFiles, onFilesChange, t, validateFileSize]
  );

  const handleDragEnter = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (attachmentsDisabledDuringRun || (!allowAttachments && !enableFileUpload)) return;
    setIsDragging(true);
  }, [attachmentsDisabledDuringRun, allowAttachments, enableFileUpload]);

  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    // Only set dragging to false if we're leaving the drop zone entirely
    if (dropZoneRef.current && !dropZoneRef.current.contains(e.relatedTarget as Node)) {
      setIsDragging(false);
    }
  }, []);

  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
  }, []);

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);

    if (attachmentsDisabledDuringRun) {
      if (e.dataTransfer.files.length > 0) setFileError(t('attachmentsDisabledDuringRun'));
      return;
    }
    const droppedFiles = Array.from(e.dataTransfer.files);
    if (droppedFiles.length === 0) return;
    const validFiles = droppedFiles.filter((file) => {
      if (isAcceptedAttachment(file)) return true;
      setFileError(t('invalidFileType'));
      return false;
    });

    if (validFiles.length === 0) return;

    const remainingSlots = maxFiles - files.length;
    const filesToAdd = validFiles.slice(0, remainingSlots).filter(validateFileSize);
    if (filesToAdd.length === 0) return;
    setFileError(null);

    const newFiles: ChatInputFile[] = filesToAdd.map((file, index) => ({
      id: `${Date.now()}-${index}-${Math.random().toString(36).slice(2, 9)}`,
      name: file.name,
      size: file.size,
      type: file.type,
      file,
      previewUrl: file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined,
      isDocument: isDocumentFile(file),
    }));

    if (onFilesChange) {
      onFilesChange([...files, ...newFiles]);
    } else {
      setInternalFiles((prev) => [...prev, ...newFiles]);
    }
  }, [attachmentsDisabledDuringRun, isAcceptedAttachment, files, maxFiles, onFilesChange, t, validateFileSize]);

  const isRunning = isLoading || isStreaming;
  const showStop = isRunning && Boolean(onStop);
  const canSubmit = (value.trim().length > 0 || files.length > 0 || imageReferences.length > 0)
    && !disabled
    && !isUploading;
  // Show attachment button if either vision or file upload is enabled
  const showAttachments = allowAttachments || enableFileUpload;
  
  // Build accepted file types based on enabled features
  const buildAcceptedTypes = () => {
    const types: string[] = [];
    for (const modality of ['image', 'audio', 'video']) {
      if (!nativeModalities.has(modality)) continue;
      const mimes = inputMimeTypes?.[modality];
      types.push(...(mimes?.length ? mimes : [`${modality}/*`]));
    }
    if (enableFileUpload) {
      types.push(...(fileUploadConfig?.allowed_extensions || DOCUMENT_EXTENSIONS));
      types.push(...DOCUMENT_MIME_TYPES);
    }
    return types.length > 0 ? types.join(',') : acceptedFileTypes;
  };
  const effectiveAcceptedTypes = buildAcceptedTypes();

  // Separate image and document files for different display styles
  // Images: has previewUrl and is image type (not marked as document)
  const imageFiles = files.filter(f => f.previewUrl && f.type.startsWith('image/') && !f.isDocument);
  // Documents: everything else (no preview, or marked as document, or non-image type)
  const documentFiles = files.filter(f => !f.previewUrl || f.isDocument || !f.type.startsWith('image/'));

  return (
    <div 
      ref={dropZoneRef}
      className={cn('relative mx-auto max-w-[52rem] px-4', className)}
      onDragEnter={handleDragEnter}
      onDragLeave={handleDragLeave}
      onDragOver={handleDragOver}
      onDrop={handleDrop}
    >
      {/* Drag overlay */}
      {isDragging && showAttachments && (
        <div className="absolute inset-0 z-10 flex items-center justify-center rounded-2xl border-2 border-dashed border-primary bg-primary/5 backdrop-blur-sm">
          <p className="text-sm font-medium text-primary">{t('dropFiles')}</p>
        </div>
      )}

      {/* Input Area - OpenAI Style */}
      <div className={cn(
        'flex flex-col rounded-2xl border bg-background dark:bg-muted shadow-sm',
        isDragging && 'opacity-50'
      )}>
        {/* File Attachments Preview */}
        {(files.length > 0 || imageReferences.length > 0) && (
          <div className="space-y-1.5 px-2.5 pt-2">
            {/* Image Previews - Grid layout */}
            {(imageFiles.length > 0 || imageReferences.length > 0) && (
              <div className="flex flex-wrap gap-2">
                {imageReferences.map((ref) => (
                  <ReferenceImagePreview
                    key={ref.asset_ref}
                    reference={ref}
                    alt={t('referenceImage')}
                    removeLabel={t('removeReferenceImage')}
                    onRemove={onRemoveImageReference}
                  />
                ))}
                {imageFiles.map((file) => (
                  <ImagePreview key={file.id} file={file} onRemove={removeFile} />
                ))}
              </div>
            )}
            {/* Document Previews - Compact list */}
            {documentFiles.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {documentFiles.map((file) => (
                  <DocumentPreview key={file.id} file={file} onRemove={removeFile} />
                ))}
              </div>
            )}
          </div>
        )}
        {fileError && (
          <p className="px-2.5 pt-1.5 text-xs text-destructive">{fileError}</p>
        )}

        {/* Text Input */}
        <div className="px-2.5 pt-2">
          <Textarea
            ref={textareaRef}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
            onCompositionStart={handleCompositionStart}
            onCompositionEnd={handleCompositionEnd}
            placeholder={placeholder ?? t('placeholder')}
            disabled={disabled}
            data-testid="chat-input"
            className={cn(
              'min-h-9 max-h-32 w-full resize-none border-0 bg-transparent dark:bg-transparent shadow-none focus-visible:ring-0 py-1.5 px-0 text-base md:text-base',
              'placeholder:text-muted-foreground/60 placeholder:truncate'
            )}
          />
        </div>

        {/* Bottom Actions */}
        <div className="flex items-center justify-between gap-1 px-1.5 pb-1.5 pt-1">
          {/* Attachment Button */}
          <div>
            {showAttachments && (
              <>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept={effectiveAcceptedTypes}
                  multiple
                  className="hidden"
                  onChange={handleFileSelect}
                  disabled={disabled || attachmentsDisabledDuringRun || files.length >= maxFiles}
                />
                <Tooltip>
                  <TooltipTrigger
                    render={
                      <button
                        type="button"
                        className={cn(
                          'flex h-9 w-9 items-center justify-center rounded-full hover:bg-accent transition-colors',
                          (disabled || attachmentsDisabledDuringRun || files.length >= maxFiles) && 'opacity-50 cursor-not-allowed'
                        )}
                        onClick={() => fileInputRef.current?.click()}
                        disabled={disabled || attachmentsDisabledDuringRun || files.length >= maxFiles}
                      >
                        <Plus className="h-5 w-5" />
                      </button>
                    }
                  />
                  <TooltipContent>
                    {attachmentsDisabledDuringRun
                      ? t('attachmentsDisabledDuringRun')
                      : files.length >= maxFiles
                        ? t('maxFilesReached', { max: maxFiles })
                        : t('attachFile')}
                  </TooltipContent>
                </Tooltip>
              </>
            )}
          </div>

          {/* Submit and Stop Controls — mutually exclusive: stop while a run
              is active, otherwise send */}
          <div className="flex items-center gap-1">
            {showStop && (
              <Tooltip>
                <TooltipTrigger
                  render={
                    <button
                      type="button"
                      aria-label={t('stop')}
                      className="flex h-9 w-9 items-center justify-center rounded-full bg-foreground text-background hover:bg-foreground/90 dark:bg-white dark:hover:bg-white/90 transition-colors cursor-pointer shrink-0"
                      onClick={(e) => {
                        e?.preventDefault?.()
                        e?.stopPropagation?.()
                        onStop?.()
                      }}
                    >
                      <StopCircle className="h-5 w-5" />
                    </button>
                  }
                />
                <TooltipContent>{t('stop')}</TooltipContent>
              </Tooltip>
            )}
            {(!showStop || canSubmit) && (
              <Tooltip>
                <TooltipTrigger
                  render={
                    <button
                      type="button"
                      aria-label={t('send')}
                      className={cn(
                        'flex h-9 w-9 items-center justify-center rounded-full transition-colors',
                        canSubmit
                          ? 'bg-foreground text-background hover:bg-foreground/90 dark:bg-white dark:hover:bg-white/90 cursor-pointer'
                          : 'bg-muted text-muted-foreground cursor-not-allowed dark:bg-white/10'
                      )}
                      onClick={handleSubmit}
                      disabled={!canSubmit}
                    >
                      <ArrowUp className="h-5 w-5" />
                    </button>
                  }
                />
                <TooltipContent>{isRunning ? t('steeringQueued') : t('send')}</TooltipContent>
              </Tooltip>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

interface FilePreviewProps {
  file: ChatInputFile;
  onRemove: (id: string) => void;
}

// Image preview with thumbnail
function ImagePreview({ file, onRemove }: FilePreviewProps) {
  const isUploading = file.isUploading;
  const progress = file.uploadProgress ?? 0;

  return (
    <div className="relative group">
      <div className="w-16 h-16 rounded-lg overflow-hidden border relative">
        <img
          src={file.previewUrl}
          alt={file.name}
          className={cn(
            "w-full h-full object-cover transition-opacity",
            isUploading && "opacity-50"
          )}
        />
        {/* Upload Progress Overlay */}
        {isUploading && (
          <div className="absolute inset-0 flex items-center justify-center bg-background/30">
            <div className="w-10 h-10 relative">
              <svg className="w-full h-full -rotate-90" viewBox="0 0 36 36">
                <circle
                  cx="18"
                  cy="18"
                  r="15"
                  fill="none"
                  className="stroke-muted-foreground/30"
                  strokeWidth="3"
                />
                <circle
                  cx="18"
                  cy="18"
                  r="15"
                  fill="none"
                  className="stroke-primary"
                  strokeWidth="3"
                  strokeDasharray={`${progress * 0.94} 100`}
                  strokeLinecap="round"
                />
              </svg>
              <span className="absolute inset-0 flex items-center justify-center text-xs font-medium">
                {Math.round(progress)}%
              </span>
            </div>
          </div>
        )}
      </div>
      {/* Remove Button */}
      {!isUploading && (
        <button
          type="button"
          onClick={() => onRemove(file.id)}
          className="absolute -top-1.5 -right-1.5 w-5 h-5 rounded-full bg-destructive text-destructive-foreground flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity"
        >
          <X className="h-3 w-3" />
        </button>
      )}
    </div>
  );
}

interface ReferenceImagePreviewProps {
  reference: ChatInputImageReference;
  alt: string;
  removeLabel: string;
  onRemove?: (assetRef: string) => void;
}

function ReferenceImagePreview({ reference, alt, removeLabel, onRemove }: ReferenceImagePreviewProps) {
  return (
    <div className="relative group" data-testid="reference-image-preview">
      <div className="w-16 h-16 rounded-lg overflow-hidden border relative">
        <AuthenticatedImage
          src={reference.url}
          alt={alt}
          className="w-full h-full object-cover"
        />
      </div>
      {onRemove && (
        <button
          type="button"
          aria-label={removeLabel}
          onClick={() => onRemove(reference.asset_ref)}
          className="absolute -top-1.5 -right-1.5 w-5 h-5 rounded-full bg-destructive text-destructive-foreground flex items-center justify-center opacity-100 sm:opacity-0 sm:group-hover:opacity-100 focus-visible:opacity-100 transition-opacity cursor-pointer"
        >
          <X className="h-3 w-3" />
        </button>
      )}
    </div>
  );
}

// Compact document preview
function DocumentPreview({ file, onRemove }: FilePreviewProps) {
  const isUploading = file.isUploading;
  const progress = file.uploadProgress ?? 0;

  // Format file size
  const formatSize = (bytes: number) => {
    if (bytes < 1024) return `${bytes}B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)}KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
  };

  return (
    <div className="relative group inline-flex items-center gap-1.5 px-2 py-1 rounded-md border bg-muted/50 text-xs overflow-hidden">
      {/* Progress background */}
      {isUploading && (
        <div 
          className="absolute left-0 top-0 h-full bg-primary/15 transition-all duration-200"
          style={{ width: `${progress}%` }}
        />
      )}
      <FileTypeIcon
        filename={file.name}
        mimeType={file.type}
        className="h-3.5 w-3.5 shrink-0 z-10"
      />
      <span className="truncate max-w-24 z-10">{file.name}</span>
      <span className="text-muted-foreground z-10">
        {isUploading ? `${Math.round(progress)}%` : formatSize(file.size)}
      </span>
      {/* Remove Button */}
      {!isUploading && (
        <button
          type="button"
          onClick={() => onRemove(file.id)}
          className="ml-0.5 p-0.5 rounded hover:bg-muted z-10"
        >
          <X className="h-3 w-3 text-muted-foreground" />
        </button>
      )}
    </div>
  );
}
