"use client";

import { useTranslations } from "@/lib/i18n";
import { Badge } from "@/components/ui/badge";
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceDescription,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/ui/trace";
import { cn } from "@/lib/utils";
import {
  CheckCircleIcon,
  CircleIcon,
  Loader2Icon,
  type LucideIcon,
} from "lucide-react";
import type { ComponentProps, ComponentType, ReactNode } from "react";
import { createContext, memo, useCallback, useContext, useEffect, useId, useMemo, useRef, useState } from "react";
import { ThinkingLoader } from "./thinking-loader";

// Chain of Thought Context
type ChainOfThoughtContextValue = {
  isOpen: boolean;
  setIsOpen: (open: boolean) => void;
  isStreaming: boolean;
  contentId: string;
};

const ChainOfThoughtContext = createContext<ChainOfThoughtContextValue | null>(null);

export const useChainOfThought = () => {
  const context = useContext(ChainOfThoughtContext);
  if (!context) {
    throw new Error("ChainOfThought components must be used within ChainOfThought");
  }
  return context;
};

// Main Container
export type ChainOfThoughtProps = ComponentProps<"div"> & {
  isStreaming?: boolean;
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
};

const AUTO_CLOSE_DELAY = 3000;

export const ChainOfThought = memo(
  ({
    className,
    isStreaming = false,
    open,
    defaultOpen = true,
    onOpenChange,
    children,
    ...props
  }: ChainOfThoughtProps) => {
    const [uncontrolledOpen, setUncontrolledOpen] = useState(defaultOpen);
    const rootRef = useRef<HTMLDivElement>(null);
    const contentId = useId();
    const isOpen = open ?? uncontrolledOpen;
    const setIsOpen = useCallback((nextOpen: boolean) => {
      if (open === undefined) setUncontrolledOpen(nextOpen);
      onOpenChange?.(nextOpen);
    }, [open, onOpenChange]);
    const collapse = useCallback(() => {
      const root = rootRef.current;
      const scroller = root?.closest<HTMLElement>('[data-chat-scroller]');
      if (root && scroller) {
        const offset = root.getBoundingClientRect().top - scroller.getBoundingClientRect().top;
        if (offset < 0) scroller.scrollBy({ top: offset, behavior: "instant" });
      }
      setIsOpen(false);
    }, [setIsOpen]);
    const handleOpenChange = useCallback((nextOpen: boolean) => {
      if (nextOpen) setIsOpen(true);
      else collapse();
    }, [collapse, setIsOpen]);

    const [hasAutoClosed, setHasAutoClosed] = useState(false);
    const contextValue = useMemo(
      () => ({ isOpen, setIsOpen, isStreaming, contentId }),
      [isOpen, setIsOpen, isStreaming, contentId]
    );

    // Auto-close when streaming ends (once only)
    useEffect(() => {
      if (defaultOpen && !isStreaming && isOpen && !hasAutoClosed) {
        const timer = setTimeout(() => {
          setIsOpen(false);
          setHasAutoClosed(true);
        }, AUTO_CLOSE_DELAY);

        return () => clearTimeout(timer);
      }
    }, [isStreaming, isOpen, defaultOpen, setIsOpen, hasAutoClosed]);

    return (
      <ChainOfThoughtContext.Provider value={contextValue}>
        <Trace
          ref={rootRef}
          className={cn("not-prose w-full", className)}
          data-state={isOpen ? "open" : "closed"}
          {...props}
        >
          <TraceCollapsible open={isOpen} onOpenChange={handleOpenChange}>
            {children}
          </TraceCollapsible>
        </Trace>
      </ChainOfThoughtContext.Provider>
    );
  }
);
ChainOfThought.displayName = "ChainOfThought";

// Header with collapsible trigger
export type ChainOfThoughtHeaderProps = ComponentProps<"button"> & {
  title?: string;
  description?: ReactNode;
  icon?: ComponentType<{ className?: string; active?: boolean }> | null;
};

export const ChainOfThoughtHeader = memo(
  ({
    className,
    title,
    description,
    icon,
    children,
    ...props
  }: ChainOfThoughtHeaderProps) => {
    const { isOpen, isStreaming, contentId } = useChainOfThought();
    const Icon = icon === undefined ? (isStreaming ? ThinkingLoader : null) : icon;
    const t = useTranslations('chat.reasoning');

    return (
      <TraceCollapsibleTrigger
        className={cn(
          "group flex w-full items-center gap-2 bg-background py-1 text-muted-foreground text-sm transition-colors hover:text-foreground",
          className
        )}
        aria-expanded={isOpen}
        aria-controls={contentId}
        {...props}
      >
        <TraceLine status={isStreaming ? "running" : undefined}>
          {Icon ? (
            <TraceIcon className="size-7">
              <Icon className="size-7" active={isStreaming} />
            </TraceIcon>
          ) : null}
          <TraceTitle>{children ?? title ?? (isStreaming ? t('thinkingDefault') : t('thoughtDefault'))}</TraceTitle>
          {description ? <TraceDescription>{description}</TraceDescription> : null}
        </TraceLine>
      </TraceCollapsibleTrigger>
    );
  }
);
ChainOfThoughtHeader.displayName = "ChainOfThoughtHeader";

// Content container
export type ChainOfThoughtContentProps = ComponentProps<"div"> & {
  containScroll?: boolean;
};

export const ChainOfThoughtContent = memo(
  ({ className, children, containScroll = false, onWheel, ...props }: ChainOfThoughtContentProps) => {
    const { isOpen, contentId } = useChainOfThought();
    const ref = useRef<HTMLDivElement>(null);

    useEffect(() => {
      const element = ref.current;
      if (!element || !containScroll) {
        return;
      }

      const handleNativeWheel = (event: WheelEvent) => {
        const canScrollUp = element.scrollTop > 0.5;
        const canScrollDown = element.scrollHeight - element.scrollTop - element.clientHeight > 1;

        if ((event.deltaY < 0 && canScrollUp) || (event.deltaY > 0 && canScrollDown)) {
          event.stopPropagation();
        }
      };

      element.addEventListener("wheel", handleNativeWheel, { passive: true });
      return () => {
        element.removeEventListener("wheel", handleNativeWheel);
      };
    }, [containScroll, isOpen]);

    return (
      <TraceCollapsibleContent>
        <div
          id={contentId}
          ref={ref}
          data-state={isOpen ? "open" : "closed"}
          className={cn(
            "mt-3 mb-0 ml-0 space-y-2 border-0 p-0 text-sm leading-normal text-muted-foreground outline-none",
            className
          )}
          onWheel={onWheel}
          {...props}
        >
          <Trace>{children}</Trace>
        </div>
      </TraceCollapsibleContent>
    );
  }
);
ChainOfThoughtContent.displayName = "ChainOfThoughtContent";

// Step status
export type StepStatus = "pending" | "active" | "complete" | "error";

// Single step
export type ChainOfThoughtStepProps = ComponentProps<"div"> & {
  icon?: LucideIcon;
  iconContent?: ReactNode;
  label: string;
  /** Trailing metadata shown after the label, e.g. determinate progress. */
  description?: ReactNode;
  status?: StepStatus;
  collapsible?: boolean;
};

const statusIcons: Record<StepStatus, ReactNode> = {
  pending: <CircleIcon className="size-3.5 text-muted-foreground/50" />,
  active: <Loader2Icon className="size-3.5 text-primary animate-spin" />,
  complete: <CheckCircleIcon className="size-3.5 text-green-600" />,
  error: <CheckCircleIcon className="size-3.5 text-destructive" />,
};

export const ChainOfThoughtStep = memo(
  ({
    className,
    icon: Icon,
    iconContent,
    label,
    description,
    status = "pending",
    collapsible = false,
    children,
    ...props
  }: ChainOfThoughtStepProps) => {
    const stepIcon = iconContent ?? (Icon ? <Icon className="size-3.5" /> : statusIcons[status]);
    if (collapsible) {
      return (
        <TraceCollapsible className={className} {...props}>
          <TraceCollapsibleTrigger>
            <TraceLine status={status === "active" ? "running" : status === "complete" ? undefined : status}>
              <TraceIcon className={cn(status === "error" && "text-destructive", status === "active" && "text-primary")}>{stepIcon}</TraceIcon>
              <TraceTitle>{label}</TraceTitle>
              {description != null && <TraceDescription>{description}</TraceDescription>}
            </TraceLine>
          </TraceCollapsibleTrigger>
          <TraceCollapsibleContent>{children}</TraceCollapsibleContent>
        </TraceCollapsible>
      );
    }
    return (
      <div className={cn("text-muted-foreground", className)} {...props}>
        <TraceLine status={status === "active" ? "running" : status === "complete" ? undefined : status}>
          <TraceIcon className={cn(status === "error" && "text-destructive", status === "active" && "text-primary")}>{stepIcon}</TraceIcon>
          <TraceTitle>{label}</TraceTitle>
          {description != null && <TraceDescription>{description}</TraceDescription>}
        </TraceLine>
        {children && <div className="ml-5 mt-1.5">{children}</div>}
      </div>
    );
  }
);
ChainOfThoughtStep.displayName = "ChainOfThoughtStep";

// Search results container
export type ChainOfThoughtSearchResultsProps = ComponentProps<"div">;

export const ChainOfThoughtSearchResults = memo(
  ({ className, children, ...props }: ChainOfThoughtSearchResultsProps) => (
    <div className={cn("flex flex-wrap gap-1.5", className)} {...props}>
      {children}
    </div>
  )
);
ChainOfThoughtSearchResults.displayName = "ChainOfThoughtSearchResults";

// Single search result badge
export type ChainOfThoughtSearchResultProps = ComponentProps<"span">;

export const ChainOfThoughtSearchResult = memo(
  ({ className, children, ...props }: ChainOfThoughtSearchResultProps) => (
    <Badge className={cn("rounded-full", className)} variant="secondary" {...props}>
      {children}
    </Badge>
  )
);
ChainOfThoughtSearchResult.displayName = "ChainOfThoughtSearchResult";

// Image with caption
export type ChainOfThoughtImageProps = ComponentProps<"figure"> & {
  caption?: string;
};

export const ChainOfThoughtImage = memo(
  ({ className, caption, children, ...props }: ChainOfThoughtImageProps) => (
    <figure className={cn("space-y-1.5", className)} {...props}>
      {children}
      {caption && (
        <figcaption className="text-xs text-muted-foreground/70">
          {caption}
        </figcaption>
      )}
    </figure>
  )
);
ChainOfThoughtImage.displayName = "ChainOfThoughtImage";
