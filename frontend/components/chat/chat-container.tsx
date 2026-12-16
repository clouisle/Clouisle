'use client';

import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslations } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import {
  MessageScroller,
  MessageScrollerButton,
  MessageScrollerContent,
  MessageScrollerItem,
  MessageScrollerProvider,
  MessageScrollerViewport,
  useMessageScroller,
} from '@/components/ui/message-scroller';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { scrollFadeClassName } from '@/components/ui/scroll-fade';
import { Message } from './message';
import { ArtifactFileList } from './artifact-file-list';
import { getMessageArtifacts } from './artifact-utils';
import type { ChatMessage, ChatPreviewPayload, FilePart, MessagePart } from './types';

interface ChatContainerProps {
  messages: ChatMessage[];
  className?: string;
  isStreaming?: boolean;
  isLoading?: boolean;
  /** Text shown in an assistant loading placeholder. */
  loadingLabel?: string;
  autoScroll?: boolean;
  renderPart?: (part: MessagePart, index: number) => React.ReactNode;
  emptyState?: React.ReactNode;
  /** Callback when regenerate is clicked for a message */
  onRegenerate?: (messageId: string) => void;
  /** Callback when a user message is edited */
  onEditMessage?: (messageId: string, content: string) => Promise<void>;
  /** Callback when version is switched for a message */
  onSwitchVersion?: (messageId: string, versionIndex: number) => void;
  /** Callback when a generated image is selected as a later reference */
  onSelectImageReference?: (image: { asset_ref: string; url: string }) => void;
  /** Show scroll to bottom button when not at bottom */
  showScrollToBottom?: boolean;
  /** Callback when a previewable code block is opened */
  onOpenCodePreview?: (payload: ChatPreviewPayload) => void;
  /** Hide tool call cards and tool execution details */
  hideToolCalls?: boolean;
  /** Hide token usage/speed stats popover */
  hideMessageActions?: boolean;
  /** Hide reasoning / chain-of-thought panel */
  hideReasoning?: boolean;
  /** Hide inline citation markers and the cited-sources list. */
  hideCitations?: boolean;
  /** Hide generated artifact lists below assistant messages. */
  hideArtifactList?: boolean;
  /** Current conversation ID (shown on errors for debugging) */
  conversationId?: string | null;
  /** Reserve space for an absolutely-positioned floating header (e.g. embed
   *  chat pages). Offsets the scroll viewport / empty state by the header
   *  height so initial content never renders underneath it. */
  headerInset?: boolean;
  /** Show a floating scale at the right edge with one evenly spaced tick per
   *  user message (a uniform list, like a table of contents). The message
   *  currently in view is highlighted (longer, solid mark); the rest are light
   *  gray. Clicking a tick scrolls to that message. */
  showUserMessageScale?: boolean;
}

const INITIAL_RENDERED_MESSAGE_COUNT = 20;
const MESSAGE_RENDER_BATCH_SIZE = 20;
const useIsomorphicLayoutEffect = typeof window !== 'undefined' ? useLayoutEffect : useEffect;
/** Vertical pitch (px) between scale ticks; the cluster is centered in the track. */
const USER_MESSAGE_SCALE_PITCH = 12;

function wheelDeltaY(event: WheelEvent, viewportHeight: number): number {
  if (event.deltaMode === WheelEvent.DOM_DELTA_LINE) return event.deltaY * 16;
  if (event.deltaMode === WheelEvent.DOM_DELTA_PAGE) return event.deltaY * viewportHeight;
  return event.deltaY;
}

/**
 * Browsers latch a wheel gesture to the scroll container under the pointer, so
 * a code block or tool panel that reaches its edge keeps swallowing the wheel
 * until the pointer moves. Take over at that edge and scroll the transcript.
 */
function attachWheelChaining(viewport: HTMLElement): () => void {
  const handleWheel = (event: WheelEvent) => {
    if (event.ctrlKey || event.deltaY === 0) return;
    const direction = Math.sign(event.deltaY);
    let element: Element | null = event.target instanceof Element ? event.target : null;
    let hasNestedScroller = false;

    while (element && element !== viewport) {
      if (element instanceof HTMLElement) {
        const { overflowY } = window.getComputedStyle(element);
        if (/(auto|scroll|overlay)/.test(overflowY) && element.scrollHeight - element.clientHeight > 1) {
          hasNestedScroller = true;
          const atStart = element.scrollTop <= 0;
          const atEnd = element.scrollTop + element.clientHeight >= element.scrollHeight - 1;
          if ((direction < 0 && !atStart) || (direction > 0 && !atEnd)) return;
        }
      }
      element = element.parentElement;
    }

    if (!hasNestedScroller) return;
    const atStart = viewport.scrollTop <= 0;
    const atEnd = viewport.scrollTop + viewport.clientHeight >= viewport.scrollHeight - 1;
    if ((direction < 0 && atStart) || (direction > 0 && atEnd)) return;

    event.preventDefault();
    viewport.scrollTop += wheelDeltaY(event, viewport.clientHeight);
  };

  viewport.addEventListener('wheel', handleWheel, { capture: true, passive: false });
  return () => viewport.removeEventListener('wheel', handleWheel, { capture: true });
}

/** One user-message mark on the right-edge scale, positioned in track coordinates. */
export interface UserMessageTick {
  id: string;
  /** Vertical offset (px) within the scale track. Ticks are spaced evenly. */
  y: number;
  /** 1-based ordinal of the user message across the whole conversation. */
  ordinal: number;
  /** Plain-text preview of the message, shown in the tick tooltip. */
  preview: string;
  /** True for the user message currently in view (highlighted, longer mark). */
  current: boolean;
}

/** Plain-text preview of a message's text parts ('' for image-only messages). */
export function userMessagePreview(message: ChatMessage): string {
  let text = '';
  for (const part of message.parts) {
    if (part.type === 'text') text += `${part.text} `;
  }
  return text.trim();
}

/** Pure: lay every user message out as a compact tick list on the right.
 *  Ticks use a fixed pitch (compressed evenly when the list would overflow
 *  the track) and the whole cluster is centered vertically in the track. */
export function computeUserMessageTicks(
  entries: Array<{ id: string; preview: string }>,
  trackHeight: number,
  ordinals: Readonly<Record<string, number>>,
  currentUserMessageId: string | null
): UserMessageTick[] {
  const ticks: UserMessageTick[] = [];
  const count = entries.length;
  if (count === 0 || trackHeight <= 0) return ticks;
  const pitch = Math.min(USER_MESSAGE_SCALE_PITCH, trackHeight / count);
  const clusterHeight = count * pitch;
  const startY = (trackHeight - clusterHeight) / 2;
  for (let i = 0; i < count; i += 1) {
    const { id, preview } = entries[i];
    const ordinal = ordinals[id];
    if (ordinal === undefined) continue;
    const y = startY + (i + 0.5) * pitch;
    ticks.push({ id, y, ordinal, preview, current: id === currentUserMessageId });
  }
  return ticks;
}

interface ChatMessageRowProps {
  message: ChatMessage;
  isCurrentStreaming: boolean;
  loadingLabel?: string;
  renderPart?: (part: MessagePart, index: number) => React.ReactNode;
  afterContent?: React.ReactNode;
  onRegenerate?: (messageId: string) => void;
  onEditMessage?: (messageId: string, content: string) => Promise<void>;
  onSwitchVersion?: (messageId: string, versionIndex: number) => void;
  onSelectImageReference?: (image: { asset_ref: string; url: string }) => void;
  onOpenCodePreview?: (payload: ChatPreviewPayload) => void;
  hideToolCalls: boolean;
  hideMessageActions: boolean;
  hideReasoning: boolean;
  hideCitations: boolean;
  conversationId?: string | null;
  onRequestScrollIntoView: (messageId: string) => void;
}

const ChatMessageRow = memo(function ChatMessageRow({
  message,
  isCurrentStreaming,
  loadingLabel,
  renderPart,
  afterContent,
  onRegenerate,
  onEditMessage,
  onSwitchVersion,
  onSelectImageReference,
  onOpenCodePreview,
  hideToolCalls,
  hideMessageActions,
  hideReasoning,
  hideCitations,
  conversationId,
  onRequestScrollIntoView,
}: ChatMessageRowProps) {
  const handleRegenerate = useCallback(() => {
    onRegenerate?.(message.id);
  }, [message.id, onRegenerate]);

  const handleEditMessage = useCallback((content: string) => {
    return onEditMessage?.(message.id, content) ?? Promise.resolve();
  }, [message.id, onEditMessage]);

  const handleSwitchVersion = useCallback((versionIndex: number) => {
    onSwitchVersion?.(message.id, versionIndex);
  }, [message.id, onSwitchVersion]);

  const handleRequestScrollIntoView = useCallback(() => {
    onRequestScrollIntoView(message.id);
  }, [message.id, onRequestScrollIntoView]);

  return (
    <Message
        message={message}
        isStreaming={isCurrentStreaming}
        loadingLabel={loadingLabel}
        renderPart={renderPart}
        afterContent={afterContent}
        onRegenerate={message.role === 'assistant' && onRegenerate ? handleRegenerate : undefined}
        onEditMessage={message.role === 'user' && onEditMessage && message.metadata?.pendingPersistence !== true ? handleEditMessage : undefined}
        onSwitchVersion={onSwitchVersion ? handleSwitchVersion : undefined}
        onSelectImageReference={onSelectImageReference}
        onOpenCodePreview={onOpenCodePreview}
        hideToolCalls={hideToolCalls}
        hideMessageActions={hideMessageActions}
        hideReasoning={hideReasoning}
        hideCitations={hideCitations}
        conversationId={conversationId}
        onRequestScrollIntoView={handleRequestScrollIntoView}
    />
  );
}, (prev, next) => (
  prev.message === next.message
  && prev.isCurrentStreaming === next.isCurrentStreaming
  && prev.loadingLabel === next.loadingLabel
  && prev.renderPart === next.renderPart
  && prev.afterContent === next.afterContent
  && prev.onRegenerate === next.onRegenerate
  && prev.onEditMessage === next.onEditMessage
  && prev.onSwitchVersion === next.onSwitchVersion
  && prev.onSelectImageReference === next.onSelectImageReference
  && prev.onOpenCodePreview === next.onOpenCodePreview
  && prev.hideToolCalls === next.hideToolCalls
  && prev.hideMessageActions === next.hideMessageActions
  && prev.hideReasoning === next.hideReasoning
  && prev.hideCitations === next.hideCitations
  && prev.conversationId === next.conversationId
  && prev.onRequestScrollIntoView === next.onRequestScrollIntoView
));

/**
 * A new user turn always resumes following the live edge: the reader just sent
 * a message, so it must not stay parked where they were reading.
 */
function FollowNewTurns({
  conversationId,
  lastUserMessageId,
  enabled,
}: {
  conversationId?: string | null;
  lastUserMessageId: string | null;
  enabled: boolean;
}) {
  const { scrollToEnd } = useMessageScroller();
  const previousRef = useRef<{ conversationId?: string | null; messageId: string | null } | null>(null);

  useIsomorphicLayoutEffect(() => {
    if (!enabled) return;
    const previous = previousRef.current;
    previousRef.current = { conversationId, messageId: lastUserMessageId };

    // The opening position is owned by `defaultScrollPosition`.
    if (!previous || previous.conversationId !== conversationId) return;
    if (!lastUserMessageId || lastUserMessageId === previous.messageId) return;
    scrollToEnd({ behavior: 'auto' });
  }, [conversationId, enabled, lastUserMessageId, scrollToEnd]);

  return null;
}

export function ChatContainer({
  messages,
  className,
  isStreaming = false,
  isLoading = false,
  loadingLabel,
  autoScroll = true,
  renderPart,
  emptyState,
  onRegenerate,
  onEditMessage,
  onSwitchVersion,
  onSelectImageReference,
  showScrollToBottom = true,
  onOpenCodePreview,
  hideToolCalls = false,
  hideMessageActions = false,
  hideReasoning = false,
  hideCitations = false,
  hideArtifactList = false,
  conversationId,
  headerInset = false,
  showUserMessageScale = false,
}: ChatContainerProps) {
  const scrollerRef = useRef<HTMLDivElement>(null);
  const detachWheelChainingRef = useRef<(() => void) | null>(null);
  const messageRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const loadOlderAnchorRef = useRef<{ element: HTMLDivElement; viewportTop: number } | null>(null);
  const setViewport = useCallback((element: HTMLDivElement | null) => {
    scrollerRef.current = element;
    detachWheelChainingRef.current?.();
    detachWheelChainingRef.current = element ? attachWheelChaining(element) : null;
  }, []);
  const [renderedMessageCount, setRenderedMessageCount] = useState(INITIAL_RENDERED_MESSAGE_COUNT);
  const [userMessageTicks, setUserMessageTicks] = useState<UserMessageTick[]>([]);
  const t = useTranslations('chat');

  const visibleMessages = useMemo(
    () => messages.slice(Math.max(0, messages.length - renderedMessageCount)),
    [messages, renderedMessageCount]
  );
  const lastUserMessageId = useMemo(() => {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      if (messages[index].role === 'user') return messages[index].id;
    }
    return null;
  }, [messages]);

  const hiddenMessageCount = messages.length - visibleMessages.length;

  const handleOpenArtifactPreview = useCallback((file: FilePart) => {
    if (!onOpenCodePreview) return;
    onOpenCodePreview({
      id: `artifact:${file.path ?? file.url ?? file.filename}`,
      kind: 'artifact',
      file,
    });
  }, [onOpenCodePreview]);

  // 1-based user-message ordinal for every message, used to label scale ticks.
  const userMessageOrdinals = useMemo(() => {
    const ordinals: Record<string, number> = {};
    let ordinal = 0;
    for (const message of messages) {
      if (message.role !== 'user') continue;
      ordinal += 1;
      ordinals[message.id] = ordinal;
    }
    return ordinals;
  }, [messages]);

  // Id of the user message currently in view; its scale tick is highlighted.
  const [currentUserMessageId, setCurrentUserMessageId] = useState<string | null>(null);

  useEffect(() => {
    setRenderedMessageCount((count) => Math.max(Math.min(count, messages.length), INITIAL_RENDERED_MESSAGE_COUNT));
  }, [messages.length]);

  const handleLoadOlder = useCallback(() => {
    const scroller = scrollerRef.current;
    if (scroller) {
      const scrollerTop = scroller.getBoundingClientRect().top;
      let anchor: HTMLDivElement | null = null;
      for (const message of visibleMessages) {
        const element = messageRefs.current[message.id];
        if (!element) continue;
        if (element.getBoundingClientRect().bottom > scrollerTop) {
          anchor = element;
          break;
        }
      }
      loadOlderAnchorRef.current = anchor
        ? { element: anchor, viewportTop: anchor.getBoundingClientRect().top - scrollerTop }
        : null;
    }
    setRenderedMessageCount((count) => Math.min(messages.length, count + MESSAGE_RENDER_BATCH_SIZE));
  }, [messages.length, visibleMessages]);

  // Keep the reader's place when a batch of older rows is prepended above the
  // first visible message.
  useIsomorphicLayoutEffect(() => {
    const anchor = loadOlderAnchorRef.current;
    if (!anchor) return;
    loadOlderAnchorRef.current = null;
    const scroller = scrollerRef.current;
    if (!scroller || !anchor.element.isConnected) return;
    const delta = anchor.element.getBoundingClientRect().top
      - scroller.getBoundingClientRect().top
      - anchor.viewportTop;
    if (Math.abs(delta) > 0.5) scroller.scrollTop += delta;
  }, [renderedMessageCount]);

  const requestMessageScrollIntoView = useCallback((messageId: string) => {
    const scroller = scrollerRef.current;
    const target = messageRefs.current[messageId];
    if (!scroller || !target) return;

    const scrollerRect = scroller.getBoundingClientRect();
    const targetRect = target.getBoundingClientRect();
    scroller.scrollTo({
      top: scroller.scrollTop + targetRect.top - scrollerRect.top,
      behavior: 'smooth',
    });
  }, []);

  // Recompute the scale list: every user message gets one evenly spaced tick.
  // Positions do not track message locations, so no DOM layout reads are
  // needed — only the track height (scroller clientHeight) and the message
  // list. Runs on message changes and viewport/container resizes.
  const updateUserMessageTicks = useCallback(() => {
    const scroller = scrollerRef.current;
    if (!scroller) return;
    const trackHeight = scroller.clientHeight;
    if (trackHeight <= 0) return;

    const entries: Array<{ id: string; preview: string }> = [];
    for (const message of messages) {
      if (message.role !== 'user') continue;
      entries.push({ id: message.id, preview: userMessagePreview(message) });
    }
    setUserMessageTicks(computeUserMessageTicks(entries, trackHeight, userMessageOrdinals, currentUserMessageId));
  }, [messages, userMessageOrdinals, currentUserMessageId]);

  // Track which user message is currently in view (scrollspy): the last
  // rendered user message whose top is above the viewport bottom. Its tick is
  // highlighted; at the bottom of the conversation this is the latest message.
  const updateCurrentUserMessage = useCallback(() => {
    const scroller = scrollerRef.current;
    if (!scroller) return;
    const viewportBottom = scroller.scrollTop + scroller.clientHeight;
    let currentId: string | null = null;
    for (const message of visibleMessages) {
      if (message.role !== 'user') continue;
      const element = messageRefs.current[message.id];
      if (!element) continue;
      const elementTop = element.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
      if (elementTop > viewportBottom) break;
      currentId = message.id;
    }
    setCurrentUserMessageId((previous) => (previous === currentId ? previous : currentId));
  }, [visibleMessages]);

  // Jump to the message behind a tick. Hidden messages are loaded first (older
  // batches) so the real element exists before the scroll is performed.
  const handleScaleTickClick = useCallback((messageId: string) => {
    const index = messages.findIndex((message) => message.id === messageId);
    if (index === -1) return;
    const neededCount = messages.length - index;
    if (neededCount > renderedMessageCount) {
      setRenderedMessageCount(neededCount);
      requestAnimationFrame(() => requestMessageScrollIntoView(messageId));
      return;
    }
    requestMessageScrollIntoView(messageId);
  }, [messages, renderedMessageCount, requestMessageScrollIntoView]);

  const handleScroll = useCallback(() => {
    if (showUserMessageScale) {
      updateCurrentUserMessage();
    }
  }, [showUserMessageScale, updateCurrentUserMessage]);

  // Combined refresh for the layout effect and its listeners.
  const refreshUserMessageScale = useCallback(() => {
    updateUserMessageTicks();
    updateCurrentUserMessage();
  }, [updateUserMessageTicks, updateCurrentUserMessage]);

  // Keep the scale in sync: initial layout, message changes (via the callback
  // identity), scroll (via onScroll), and track height changes (resize).
  useIsomorphicLayoutEffect(() => {
    if (!showUserMessageScale) return;
    const scroller = scrollerRef.current;
    if (!scroller) return;

    refreshUserMessageScale();
    const resizeObserver = new ResizeObserver(refreshUserMessageScale);
    resizeObserver.observe(scroller);
    window.addEventListener('resize', refreshUserMessageScale);
    return () => {
      resizeObserver.disconnect();
      window.removeEventListener('resize', refreshUserMessageScale);
    };
  }, [showUserMessageScale, refreshUserMessageScale]);

  if (messages.length === 0 && emptyState) {
    return (
      <div className={cn('h-full flex items-center justify-center', headerInset && 'pt-[60px]', className)}>{emptyState}</div>
    );
  }

  return (
    <MessageScrollerProvider
      key={conversationId ?? 'new-conversation'}
      autoScroll={autoScroll}
      defaultScrollPosition="end"
    >
      <FollowNewTurns
        conversationId={conversationId}
        lastUserMessageId={lastUserMessageId}
        enabled={autoScroll}
      />
      <div className={cn('relative h-full', className)}>
        <MessageScroller className="absolute inset-0">
          <MessageScrollerViewport
            data-chat-scroller
            ref={setViewport}
            className={cn(
              scrollFadeClassName('y'),
              "[scrollbar-gutter:stable] overscroll-contain",
              headerInset && "pt-[60px]",
            )}
            onScroll={handleScroll}
          >
            <MessageScrollerContent className="gap-0" aria-busy={isLoading || isStreaming}>
          {visibleMessages.map((message, index) => {
            const messageIndex = hiddenMessageCount + index;
            const isCurrentStreaming = isStreaming && messageIndex === messages.length - 1;
            const isGenerating = isCurrentStreaming || Boolean(message.metadata?.isLoading);
            const messageArtifacts = getMessageArtifacts(message);
            return (
              <MessageScrollerItem
                key={message.id}
                messageId={message.id}
                ref={(element) => { messageRefs.current[message.id] = element; }}
              >
              {/* Kept inside the first rendered message so older batches
                  prepend above a stable first child; the pinned scroller only
                  restores the reading position when that child moves. */}
              {index === 0 && hiddenMessageCount > 0 && (
                <div className="flex justify-center py-3">
                  <Button type="button" variant="ghost" size="sm" onClick={handleLoadOlder}>
                    {t('message.loadOlderMessages', { count: Math.min(hiddenMessageCount, MESSAGE_RENDER_BATCH_SIZE) })}
                  </Button>
                </div>
              )}
              <ChatMessageRow
                message={message}
                loadingLabel={loadingLabel}
                isCurrentStreaming={isCurrentStreaming}
                renderPart={renderPart}
                afterContent={messageArtifacts.length > 0 && !isGenerating && !hideArtifactList ? (
                  <ArtifactFileList
                    key={`artifacts-${message.id}`}
                    files={messageArtifacts}
                    className="mt-3 w-full"
                    onOpenPreview={onOpenCodePreview ? handleOpenArtifactPreview : undefined}
                  />
                ) : undefined}
                onRegenerate={onRegenerate}
                onEditMessage={isLoading || isStreaming ? undefined : onEditMessage}
                onSwitchVersion={onSwitchVersion}
                onSelectImageReference={onSelectImageReference}
                onOpenCodePreview={onOpenCodePreview}
                hideToolCalls={hideToolCalls}
                hideMessageActions={hideMessageActions}
                hideReasoning={hideReasoning}
                hideCitations={hideCitations}
                conversationId={conversationId}
                onRequestScrollIntoView={requestMessageScrollIntoView}
              />
              </MessageScrollerItem>
            );
          })}
              <MessageScrollerItem className="h-4" />
            </MessageScrollerContent>
          </MessageScrollerViewport>
          {showScrollToBottom && messages.length > 0 && (
            <MessageScrollerButton
              className="z-20 h-8 w-8 border-border/50 bg-background/95 shadow-md backdrop-blur-sm hover:bg-accent"
              label={t('message.scrollToEnd')}
            />
          )}
        </MessageScroller>

      {showUserMessageScale && (
        <div
          data-user-message-scale
          className={cn(
            "pointer-events-none absolute bottom-0 right-2 z-10 w-8",
            headerInset ? "top-[60px]" : "top-0",
          )}
        >
          {userMessageTicks.map((tick) => (
            <Tooltip key={tick.id}>
              <TooltipTrigger
                render={<button type="button" />}
                data-user-message-tick
                data-ordinal={tick.ordinal}
                data-current={tick.current || undefined}
                aria-label={t('message.userMessageScaleTick', { ordinal: tick.ordinal })}
                className="group/tick pointer-events-auto absolute right-0 flex h-4 w-8 -translate-y-1/2 items-center justify-end pr-0.5 rounded-full hover:bg-accent/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                style={{ top: tick.y }}
                onClick={() => handleScaleTickClick(tick.id)}
              >
                <span
                  className={cn(
                    'h-1 w-5 rounded-full bg-muted-foreground/30 shadow-sm transition-colors group-hover/tick:bg-muted-foreground/70',
                    tick.current && 'w-7 bg-primary group-hover/tick:bg-primary'
                  )}
                />
              </TooltipTrigger>
              <TooltipContent side="left" align="center" className="max-w-[16rem]">
                <p className="line-clamp-3 whitespace-pre-line break-words text-xs leading-relaxed">
                  {tick.preview || t('message.user')}
                </p>
              </TooltipContent>
            </Tooltip>
          ))}
        </div>
      )}

      </div>
    </MessageScrollerProvider>
  );
}
