"use client"

import * as React from "react"
import { Dialog as DialogPrimitive } from "radix-ui"
//// Neoffice — ChevronsDownIcon/ChevronsUpIcon for the scroll cue added below (80920db)
import { ChevronsDownIcon, ChevronsUpIcon, XIcon } from "lucide-react"

import { cn } from "@/lib/utils"
//// Neoffice — added: the close button's screen-reader label was bare English text in upstream;
//// we route it through the shared translate helper like the rest of the SPA.
import _ from "@/lib/translate"
//// Neoffice — added: a dialog framed in the desk takes the whole window while it is open (lib/embedded.ts).
import { expandFrame } from "@/lib/embedded"

function Dialog({
  //// Neoffice — see the block marker below: props added to track open state (0c2bd0a "fix(bank reconciliation): the frame takes the window of the desk only while a dialog is open")
  open,
  defaultOpen,
  onOpenChange,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Root>) {
  //// Neoffice — added: framed in the desk, a dialog was centred in the room under the tabs and its buttons fell below the visible part
  //// (Daniel, 05.11). While the dialog is OPEN the frame takes the whole window, and gives it back as soon as it is not. It follows the
  //// open state of the root, never the mounting of DialogContent: that component is rendered for a closed dialog too, and the first
  //// version took the window of the desk at the load of the page. The root is always controlled here; its behaviour is unchanged.
  const [inner, setInner] = React.useState(!!defaultOpen)
  const shown = open ?? inner
  React.useEffect(() => (shown ? expandFrame() : undefined), [shown])
  return (
    <DialogPrimitive.Root
      data-slot="dialog"
      open={shown}
      onOpenChange={(next) => {
        setInner(next)
        onOpenChange?.(next)
      }}
      {...props}
    />
  )
}

function DialogTrigger({
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Trigger>) {
  return <DialogPrimitive.Trigger data-slot="dialog-trigger" {...props} />
}

function DialogPortal({
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Portal>) {
  return <DialogPrimitive.Portal data-slot="dialog-portal" {...props} />
}

function DialogClose({
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Close>) {
  return <DialogPrimitive.Close data-slot="dialog-close" {...props} />
}

function DialogOverlay({
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Overlay>) {
  return (
    <DialogPrimitive.Overlay
      data-slot="dialog-overlay"
      className={cn(
        //// Neoffice — z-50 raised to z-[1050] (e582a55): the dialog overlay rendered behind the
        //// Frappe desk chrome that wraps the embedded SPA.
        "data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 fixed inset-0 z-[1050] bg-black/50",
        className
      )}
      {...props}
    />
  )
}

//// Neoffice — added: a double chevron tells there is more to read below (and, once scrolled, above) in a long
//// window, as the desk windows do. It sits in the scrolling content itself, sticky and zero-high, so it takes no
//// room: DialogContent is the scroller (max-h-[90vh] + overflow-y-auto).
function useScrollEdges(anchor: React.RefObject<HTMLDivElement | null>) {
  const [edges, setEdges] = React.useState({ up: false, down: false })
  React.useEffect(() => {
    const scroller = anchor.current?.parentElement
    if (!scroller) return
    const update = () =>
      setEdges({
        up: scroller.scrollTop > 8,
        down: scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight > 8,
      })
    update()
    scroller.addEventListener("scroll", update, { passive: true })
    const observer = new ResizeObserver(update)
    observer.observe(scroller)
    Array.from(scroller.children).forEach((child) => observer.observe(child))
    return () => {
      scroller.removeEventListener("scroll", update)
      observer.disconnect()
    }
  }, [anchor])
  return edges
}

function ScrollCue({ direction }: { direction: "up" | "down" }) {
  const anchor = React.useRef<HTMLDivElement>(null)
  const edges = useScrollEdges(anchor)
  const shown = direction === "down" ? edges.down : edges.up
  const Icon = direction === "down" ? ChevronsDownIcon : ChevronsUpIcon
  return (
    <div
      ref={anchor}
      aria-hidden={!shown}
      className={cn(
        //// Neoffice — the scroll-up cue sits beside the close button, so it covers no label (cec250a)
        "pointer-events-none sticky z-20 flex h-0 justify-center",
        direction === "down" ? "bottom-24 -mt-4" : "top-2 -mb-4"
      )}
    >
      {shown && (
        <button
          type="button"
          aria-label={direction === "down" ? _("Scroll down") : _("Scroll up")}
          onClick={() => {
            const scroller = anchor.current?.parentElement
            scroller?.scrollBy({ top: (direction === "down" ? 1 : -1) * scroller.clientHeight * 0.8, behavior: "smooth" })
          }}
          className={cn(
            //// Neoffice — stronger border and plain background make the cue easier to see (aef7a65 "fix(bank-rec): the two scroll cues of a dialog sit at the middle, top and bottom, and are easier to see")
            "pointer-events-auto flex size-9 items-center justify-center rounded-full border-2 bg-background text-foreground shadow-lg hover:bg-muted",
            direction === "down" ? "-translate-y-full" : ""
          )}
        >
          <Icon className="size-4" />
        </button>
      )}
    </div>
  )
}

function DialogContent({
  className,
  children,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Content>) {
  //// Neoffice — added guard (89e7929). Radix marks everything outside its portal aria-hidden
  //// with pointer-events:none; that also killed the Nora Learn tutorial popup, which lives
  //// outside the React tree, so a user in a guided tour could not click anything once a modal
  //// was open. The interval strips those attributes back off the Learn nodes. No upstream
  //// equivalent: upstream ships no in-app tutorial.
  // Protect Nora Learn popup from being blocked by Radix hideOthers()
  // Radix sets aria-hidden + pointer-events:none on all elements outside the portal
  // We counter this by continuously stripping those attributes from Learn elements
  const noraGuardRef = React.useRef<ReturnType<typeof setInterval> | null>(null)
  //// Neoffice — removed the standalone `React.useEffect(() => expandFrame(), [])` that used to live here, and its marker
  //// (0c2bd0a "fix(bank reconciliation): the frame takes the window of the desk only while a dialog is open"): it ran on every
  //// mount of DialogContent, even for a closed dialog, so the frame expanded at page load; expand/collapse now follows the open
  //// state of the Dialog root, see the marker in the Dialog function above.
  React.useEffect(() => {
    noraGuardRef.current = setInterval(() => {
      document.querySelectorAll('.nora-lp, #nora-step-popover').forEach(el => {
        if (el.getAttribute('aria-hidden') === 'true') {
          el.removeAttribute('aria-hidden')
        }
        if ((el as HTMLElement).hasAttribute('inert')) {
          (el as HTMLElement).removeAttribute('inert')
        }
        ;(el as HTMLElement).style.setProperty('pointer-events', 'auto', 'important')
        ;(el as HTMLElement).style.setProperty('z-index', '2147483647', 'important')
        el.querySelectorAll('*').forEach(child => {
          ;(child as HTMLElement).style.setProperty('pointer-events', 'auto', 'important')
        })
      })
    }, 50)
    return () => {
      if (noraGuardRef.current) clearInterval(noraGuardRef.current)
    }
  }, [])

  return (
    <DialogPortal data-slot="dialog-portal">
      <DialogOverlay />
      <DialogPrimitive.Content
        data-slot="dialog-content"
        className={cn(
          //// Neoffice — same z-50 to z-[1050] bump (e582a55).
          "bg-background data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0 data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95 fixed top-[50%] left-[50%] z-[1050] grid w-full max-w-[calc(100%-2rem)] translate-x-[-50%] translate-y-[-50%] gap-4 rounded-lg border p-6 shadow-lg duration-200 sm:max-w-lg max-h-[90vh] overflow-y-auto",
          className
        )}
        {...props}
      >
        {/* //// Neoffice — see the block marker above (useScrollEdges/ScrollCue): the double chevron sits at both ends of the scrollable content (80920db) */}
        <ScrollCue direction="up" />
        {children}
        <ScrollCue direction="down" />
        <DialogPrimitive.Close className="ring-offset-background focus:ring-ring data-[state=open]:bg-accent data-[state=open]:text-muted-foreground absolute top-4 right-4 rounded-xs opacity-70 transition-opacity hover:opacity-100 focus:ring-2 focus:ring-offset-2 focus:outline-hidden disabled:pointer-events-none [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4">
          <XIcon />
          {/* //// Neoffice — see the marker on the translate import above: the close button's screen-reader label was bare English text in upstream, so it stayed English in other languages; it now goes through _() (54d0d0a "fix(i18n): pass bare UI strings and throw titles through the translate helpers"). */}
          <span className="sr-only">{_("Close")}</span>
        </DialogPrimitive.Close>
      </DialogPrimitive.Content>
    </DialogPortal>
  )
}

function DialogHeader({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="dialog-header"
      className={cn("flex flex-col gap-2 text-center sm:text-left", className)}
      {...props}
    />
  )
}

function DialogFooter({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="dialog-footer"
      className={cn(
        //// Neoffice — footer made sticky (e582a55). Our modals are much taller (VAT preview, split
        //// lines), so with upstream's static footer the action buttons scrolled out of reach.
        // Sticky so action buttons stay visible when modal content overflows
        // vertically (DialogContent has max-h-[90vh] + overflow-y-auto).
        "sticky bottom-0 z-10 -mx-6 -mb-6 mt-2 flex flex-col-reverse gap-2 border-t bg-background px-6 pb-6 pt-3 sm:flex-row sm:justify-end",
        className
      )}
      {...props}
    />
  )
}

function DialogTitle({
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Title>) {
  return (
    <DialogPrimitive.Title
      data-slot="dialog-title"
      className={cn("text-lg leading-none font-semibold", className)}
      {...props}
    />
  )
}

function DialogDescription({
  className,
  ...props
}: React.ComponentProps<typeof DialogPrimitive.Description>) {
  return (
    <DialogPrimitive.Description
      data-slot="dialog-description"
      className={cn("text-muted-foreground text-sm", className)}
      {...props}
    />
  )
}

export {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogOverlay,
  DialogPortal,
  DialogTitle,
  DialogTrigger,
}
