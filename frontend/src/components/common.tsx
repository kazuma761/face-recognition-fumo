import { useEffect, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, ImageOff, Search } from "lucide-react";
import { Badge, Button, Card, CardContent, Input, Skeleton, TH, TR, TD } from "./ui";
import { cn } from "@/lib/utils";

export function PageHeader({ title, description, actions }: { title: string; description?: string; actions?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function EmptyState({ icon, title, hint, action }: { icon?: ReactNode; title: string; hint?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-12 text-center">
      {icon && <div className="text-muted-foreground [&_svg]:h-8 [&_svg]:w-8">{icon}</div>}
      <p className="font-medium">{title}</p>
      {hint && <p className="max-w-md text-sm text-muted-foreground">{hint}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

export function StatCard({ label, value, sub, icon, loading, tone }: { label: string; value: ReactNode; sub?: ReactNode; icon?: ReactNode; loading?: boolean; tone?: "warning" | "danger" | "success" }) {
  return (
    <Card>
      <CardContent className="flex items-start justify-between gap-2 p-4">
        <div className="min-w-0">
          <p className="text-xs font-medium text-muted-foreground">{label}</p>
          {loading ? <Skeleton className="mt-2 h-7 w-16" /> : (
            <p className={cn("mt-1 text-2xl font-semibold tabular-nums", tone === "warning" && "text-warning", tone === "danger" && "text-destructive", tone === "success" && "text-success")}>{value}</p>
          )}
          {sub && <p className="mt-0.5 truncate text-xs text-muted-foreground">{sub}</p>}
        </div>
        {icon && <div className="rounded-md bg-muted p-2 text-muted-foreground [&_svg]:h-4 [&_svg]:w-4">{icon}</div>}
      </CardContent>
    </Card>
  );
}

export function Thumb({ src, alt, className }: { src?: string | null; alt: string; className?: string }) {
  const [err, setErr] = useState(false);
  useEffect(() => setErr(false), [src]);
  if (!src || err) {
    return <div className={cn("flex items-center justify-center rounded bg-muted text-muted-foreground", className)}><ImageOff className="h-4 w-4" /></div>;
  }
  return <img src={src} alt={alt} loading="lazy" onError={() => setErr(true)} className={cn("rounded object-cover", className)} />;
}

export function DecisionBadge({ decision, duplicate }: { decision: string; duplicate?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1">
      {decision === "recognized" ? <Badge variant="success">recognised</Badge> : <Badge variant="destructive">unknown</Badge>}
      {duplicate && <Badge variant="secondary">duplicate</Badge>}
    </span>
  );
}

export function StateBadge({ state }: { state?: string }) {
  const v = state === "live" ? "success" : state === "reconnecting" || state === "connecting" ? "warning" : state === "error" ? "destructive" : "secondary";
  return <Badge variant={v as any}>{(state ?? "unknown").replace("_", " ")}</Badge>;
}

export function Score({ value }: { value?: number | null }) {
  if (value == null) return <span className="text-muted-foreground">—</span>;
  return <span className="tabular-nums">{value.toFixed(2)}</span>;
}

/** Table state in the URL: page, page_size, sort, order, q + filters. */
export function useTableParams(defaults: Record<string, string> = {}) {
  const [sp, setSp] = useSearchParams();
  const get = (k: string) => sp.get(k) ?? defaults[k] ?? "";
  const set = (patch: Record<string, string | number | null | undefined>, resetPage = true) => {
    const next = new URLSearchParams(sp);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === undefined || v === "") next.delete(k);
      else next.set(k, String(v));
    }
    if (resetPage && !("page" in patch)) next.delete("page");
    setSp(next, { replace: true });
  };
  const page = Number(get("page") || 1);
  const pageSize = Number(get("page_size") || 25);
  return { get, set, page, pageSize, sort: get("sort"), order: get("order") || "desc", q: get("q") };
}

export function SearchBox({ value, onChange, placeholder = "Search…" }: { value: string; onChange: (v: string) => void; placeholder?: string }) {
  const [v, setV] = useState(value);
  useEffect(() => setV(value), [value]);
  useEffect(() => {
    const t = window.setTimeout(() => v !== value && onChange(v), 300);
    return () => window.clearTimeout(t);
  }, [v]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="relative w-full max-w-xs">
      <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
      <Input className="pl-8" value={v} onChange={(e) => setV(e.target.value)} placeholder={placeholder} aria-label="Search" />
    </div>
  );
}

export function SortTH({ col, label, sort, order, onSort, className }: { col: string; label: string; sort: string; order: string; onSort: (col: string, order: string) => void; className?: string }) {
  const active = sort === col;
  const Icon = !active ? ArrowUpDown : order === "asc" ? ArrowUp : ArrowDown;
  return (
    <TH className={className}>
      <button className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => onSort(col, active && order === "desc" ? "asc" : "desc")}>
        {label} <Icon className="h-3 w-3" />
      </button>
    </TH>
  );
}

export function Pager({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  return (
    <div className="flex items-center justify-between gap-2 border-t px-3 py-2 text-xs text-muted-foreground">
      <span>{total === 0 ? "0 rows" : `${(page - 1) * pageSize + 1}–${Math.min(total, page * pageSize)} of ${total}`}</span>
      <div className="flex items-center gap-1">
        <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page"><ChevronLeft /></Button>
        <span className="px-2 tabular-nums">{page} / {pages}</span>
        <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => onPage(page + 1)} aria-label="Next page"><ChevronRight /></Button>
      </div>
    </div>
  );
}

export function SkeletonRows({ cols, rows = 6 }: { cols: number; rows?: number }) {
  return (
    <>
      {Array.from({ length: rows }).map((_, i) => (
        <TR key={i}>
          {Array.from({ length: cols }).map((__, j) => (
            <TD key={j}><Skeleton className="h-4 w-full max-w-[140px]" /></TD>
          ))}
        </TR>
      ))}
    </>
  );
}
