import { Badge } from "@/components/ui/badge"

type Variant = "default" | "secondary" | "destructive" | "outline"

// Every status the database allows (see supabase/migrations/*_create_tables.sql).
// events: processing, processed, skipped, failed. tickets: open, answered, escalated.
const VARIANTS: Record<string, Variant> = {
  processing: "outline",
  processed: "default",
  skipped: "secondary",
  failed: "destructive",
  open: "outline",
  answered: "default",
  escalated: "destructive",
}

export function StatusBadge({ status }: { status: string }) {
  return <Badge variant={VARIANTS[status] ?? "outline"}>{status}</Badge>
}
