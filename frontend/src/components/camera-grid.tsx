import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Camera as CamIcon, Expand, Grid2x2, Grid3x3, Square } from "lucide-react";
import type { Camera } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button } from "./ui";
import { CameraTile } from "./camera-tile";
import { EmptyState } from "./common";

type Layout = 1 | 4 | 9;

export function CameraGrid({ cameras }: { cameras: Camera[] }) {
  const auto: Layout = cameras.length <= 1 ? 1 : cameras.length <= 4 ? 4 : 9;
  const [layout, setLayout] = useState<Layout | null>(() => (Number(localStorage.getItem("fa-grid")) as Layout) || null);
  const ref = useRef<HTMLDivElement>(null);
  const eff = layout ?? auto;
  useEffect(() => {
    if (layout) localStorage.setItem("fa-grid", String(layout));
  }, [layout]);
  const shown = cameras.slice(0, eff);
  const cols = eff === 1 ? "grid-cols-1" : eff === 4 ? "grid-cols-1 sm:grid-cols-2" : "grid-cols-2 lg:grid-cols-3";
  return (
    <div ref={ref} className="space-y-2 bg-background">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold">Live cameras</h2>
        <div className="flex items-center gap-1">
          {([1, 4, 9] as Layout[]).map((l) => (
            <Button key={l} variant={eff === l ? "secondary" : "ghost"} size="icon" onClick={() => setLayout(l)} aria-label={`Layout ${l}`} title={l === 1 ? "1 tile" : l === 4 ? "2x2" : "3x3"}>
              {l === 1 ? <Square /> : l === 4 ? <Grid2x2 /> : <Grid3x3 />}
            </Button>
          ))}
          <Button variant="ghost" size="icon" aria-label="Fullscreen" title="Fullscreen" onClick={() => ref.current?.requestFullscreen?.()}>
            <Expand />
          </Button>
        </div>
      </div>
      {cameras.length === 0 ? (
        <div className="rounded-lg border">
          <EmptyState icon={<CamIcon />} title="No cameras yet" hint="Add a camera to see it live here." action={<Button asChild size="sm"><Link to="/cameras?add=1">Add camera</Link></Button>} />
        </div>
      ) : (
        <div className={cn("grid gap-2", cols)}>
          {shown.map((c) => <CameraTile key={c.id} camera={c} />)}
        </div>
      )}
      {cameras.length > eff && <p className="text-xs text-muted-foreground">{cameras.length - eff} more camera(s) not shown in this layout.</p>}
    </div>
  );
}
