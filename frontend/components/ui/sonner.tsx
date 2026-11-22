"use client"

import { useTheme } from "next-themes"
import { Toaster as Sonner, toast } from "sonner"

type ToasterProps = React.ComponentProps<typeof Sonner>

function Toaster({ ...props }: ToasterProps) {
  const { theme = "system", resolvedTheme } = useTheme()

  return (
    <Sonner
      {...props}
      theme={(theme === "system" ? resolvedTheme : theme) as ToasterProps["theme"]}
      className="toaster group"
      toastOptions={{
        // An inline surface outranks sonner's per-type rich colors and turns
        // every error toast neutral. Keep the themed fallback in a utility
        // class so typed toasts still get their own color.
        classNames: {
          toast: "group toast text-sm shadow-lg border border-border bg-popover text-popover-foreground",
          description: "text-muted-foreground",
          actionButton: "bg-primary text-primary-foreground",
          cancelButton: "bg-muted text-muted-foreground",
        },
      }}
    />
  )
}

export { Toaster, toast }
