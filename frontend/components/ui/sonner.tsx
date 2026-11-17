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
        // Sonner's rich-colors variables can resolve to transparent surfaces
        // in this theme; an inline solid surface guarantees readable toasts.
        style: {
          background: "var(--popover)",
          color: "var(--popover-foreground)",
          border: "1px solid var(--border)",
        },
        classNames: {
          toast: "group toast text-sm shadow-lg",
          description: "text-muted-foreground",
          actionButton: "bg-primary text-primary-foreground",
          cancelButton: "bg-muted text-muted-foreground",
        },
      }}
    />
  )
}

export { Toaster, toast }
