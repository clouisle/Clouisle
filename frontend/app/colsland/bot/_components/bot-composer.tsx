'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { ArrowUp, Loader2, Plus, Square, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { ChatInputFile } from '@/components/chat'

export interface BotComposerProps {
  value: string
  onChange: (value: string) => void
  onSubmit: (message: string, files?: ChatInputFile[]) => void | Promise<void>
  onStop?: () => void
  disabled?: boolean
  isLoading?: boolean
  isStreaming?: boolean
  isUploading?: boolean
  allowAttachments?: boolean
  files?: ChatInputFile[]
  onFilesChange?: (files: ChatInputFile[]) => void
}

export function BotComposer({
  value,
  onChange,
  onSubmit,
  onStop,
  disabled = false,
  isLoading = false,
  isStreaming = false,
  isUploading = false,
  allowAttachments = false,
  files = [],
  onFilesChange,
}: BotComposerProps) {
  const t = useTranslations('platform.colslandBot')
  const textareaRef = React.useRef<HTMLTextAreaElement>(null)
  const fileInputRef = React.useRef<HTMLInputElement>(null)

  const canSend =
    !disabled &&
    !isUploading &&
    (value.trim().length > 0 || files.length > 0)
  const showStop = Boolean((isStreaming || isLoading) && onStop)

  // Keep textarea height synced to content up to a comfortable max height.
  React.useLayoutEffect(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`
  }, [value])

  const triggerSubmit = () => {
    if (!canSend || showStop) return
    void onSubmit(value, files)
  }

  const handleFilePick = (event: React.ChangeEvent<HTMLInputElement>) => {
    const selected = Array.from(event.target.files ?? [])
    event.target.value = ''
    if (!selected.length || !onFilesChange) return
    const next: ChatInputFile[] = selected.map((file) => ({
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      file,
      name: file.name,
      size: file.size,
      type: file.type,
      isDocument: !file.type.startsWith('image/') && !file.type.startsWith('audio/') && !file.type.startsWith('video/'),
    }))
    onFilesChange([...files, ...next])
  }

  const removeFile = (id: string) => {
    if (!onFilesChange) return
    onFilesChange(files.filter((file) => file.id !== id))
  }

  return (
    <div className="mx-auto w-full max-w-[740px] px-4 sm:px-6">
      {files.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-2 px-1">
          {files.map((file) => (
            <span
              key={file.id}
              className="inline-flex max-w-[220px] items-center gap-1.5 rounded-full bg-[#f2f2f3] px-3 py-1 text-xs text-foreground dark:bg-muted"
            >
              {file.isUploading && (
                <Loader2 className="size-3 shrink-0 animate-spin" aria-hidden="true" />
              )}
              <span className="truncate">{file.name}</span>
              <button
                type="button"
                aria-label={t('removeAttachment')}
                onClick={() => removeFile(file.id)}
                className="inline-flex size-4 shrink-0 items-center justify-center rounded-full text-muted-foreground hover:bg-background hover:text-foreground"
              >
                <X className="size-3" aria-hidden="true" />
              </button>
            </span>
          ))}
        </div>
      )}

      <div className="flex items-end gap-2 rounded-[28px] border border-border/75 bg-background px-3 py-2 shadow-[0_2px_12px_rgba(0,0,0,0.05)] transition-shadow focus-within:border-border focus-within:shadow-[0_4px_18px_rgba(0,0,0,0.08)] dark:shadow-[0_4px_20px_rgba(0,0,0,0.35)]">
        {allowAttachments && onFilesChange && (
          <>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              className="hidden"
              onChange={handleFilePick}
            />
            <button
              type="button"
              aria-label={t('attachFiles')}
              disabled={disabled || isUploading}
              onClick={() => fileInputRef.current?.click()}
              className="inline-flex size-11 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-40 md:size-8"
            >
              <Plus className="size-5" aria-hidden="true" />
            </button>
          </>
        )}

        <textarea
          ref={textareaRef}
          rows={1}
          value={value}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={(event) => {
            if (
              event.key === 'Enter' &&
              !event.shiftKey &&
              !event.nativeEvent.isComposing
            ) {
              event.preventDefault()
              triggerSubmit()
            }
          }}
          placeholder={t('placeholder')}
          aria-label={t('placeholder')}
          className={cn(
            'max-h-40 min-h-8 flex-1 resize-none bg-transparent py-1 text-[15px] leading-[1.45] text-foreground placeholder:text-muted-foreground/75 focus:outline-none disabled:opacity-60',
            !allowAttachments && 'pl-2',
          )}
        />

        {showStop ? (
          <button
            type="button"
            data-testid="bot-stop-button"
            aria-label={t('stop')}
            onClick={onStop}
            className="inline-flex size-11 shrink-0 items-center justify-center rounded-full bg-foreground text-background transition-transform hover:scale-105 active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:size-8"
          >
            <Square className="size-3.5 fill-current" aria-hidden="true" />
          </button>
        ) : (
          <button
            type="button"
            data-testid="bot-send-button"
            aria-label={t('send')}
            disabled={!canSend}
            onClick={triggerSubmit}
            className={cn(
              'inline-flex size-11 shrink-0 items-center justify-center rounded-full text-white transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring md:size-8',
              canSend
                ? 'bg-[#22a7f2] hover:bg-[#1995db] active:scale-95'
                : 'cursor-not-allowed bg-[#a6daf9] dark:bg-[#22a7f2]/35',
            )}
          >
            {isUploading ? (
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            ) : (
              <ArrowUp className="size-4 stroke-[2.25]" aria-hidden="true" />
            )}
          </button>
        )}
      </div>
    </div>
  )
}
