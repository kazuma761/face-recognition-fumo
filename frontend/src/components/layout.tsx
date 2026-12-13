import { NavLink, Outlet, useLocation } from "react-router-dom";
import { ErrorBoundary } from "./error-boundary";
import { CalendarCheck, Camera, Cog, HelpCircle, LayoutDashboard, ListChecks, LogOut, Moon, ScanFace, Sun, Users } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { useLive } from "@/lib/live";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { Button } from "./ui";

const NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/cameras", label: "Cameras", icon: Camera },
  { to: "/employees", label: "Employees", icon: Users },
  { to: "/unknown", label: "Unknown faces", icon: HelpCircle },
  { to: "/attendance", label: "Attendance", icon: CalendarCheck },
  { to: "/events", label: "Events", icon: ListChecks },
  { to: "/settings", label: "Settings", icon: Cog },
];

export function EngineState() {
  const { status } = useLive();
  const online = status && status.online !== false;
  const label = online ? `${(status!.device ?? "engine").toUpperCase()} · ${status!.cameras_live} camera${status!.cameras_live === 1 ? "" : "s"} live` : "Engine offline";
  return (
    <div className="flex items-center gap-2 text-xs" data-testid="engine-state">
      <span className={cn("h-2 w-2 rounded-full", online ? "bg-success" : "bg-destructive")} />
      <span className={online ? "text-foreground" : "text-muted-foreground"}>{label}</span>
    </div>
  );
}

export function AppLayout() {
  const { user, logout } = useAuth();
  const { theme, toggle } = useTheme();
  const loc = useLocation();
  return (
    <div className="flex h-full">
      <aside className="flex w-14 shrink-0 flex-col border-r bg-card md:w-56">
        <div className="flex h-14 items-center gap-2 border-b px-3 md:px-4">
          <ScanFace className="h-5 w-5 text-primary" />
          <span className="hidden font-semibold md:inline">FaceAttend</span>
          <span className="ml-auto hidden rounded bg-muted px-1.5 text-[10px] text-muted-foreground md:inline">R&amp;D</span>
        </div>
        <nav className="flex-1 space-y-0.5 p-2">
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              title={label}
              className={({ isActive }) => cn(
                "flex items-center gap-3 rounded-md px-2.5 py-2 text-sm transition-colors",
                isActive ? "bg-primary/10 font-medium text-primary" : "text-muted-foreground hover:bg-accent hover:text-foreground",
              )}
            >
              <Icon className="h-4 w-4 shrink-0" />
              <span className="hidden md:inline">{label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="space-y-2 border-t p-3">
          <div className="hidden md:block"><EngineState /></div>
          <div className="flex items-center gap-1">
            <Button variant="ghost" size="icon" onClick={toggle} aria-label="Toggle theme" title="Toggle theme">
              {theme === "dark" ? <Sun /> : <Moon />}
            </Button>
            <Button variant="ghost" size="icon" onClick={logout} aria-label="Log out" title="Log out"><LogOut /></Button>
            <div className="hidden min-w-0 md:block">
              <p className="truncate text-xs">{user?.email}</p>
              <p className="text-[10px] uppercase text-muted-foreground">{user?.role}</p>
            </div>
          </div>
        </div>
      </aside>
      <main className="min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[1600px] p-4 md:p-6">
          <ErrorBoundary resetKey={loc.pathname}>
            <Outlet />
          </ErrorBoundary>
        </div>
      </main>
    </div>
  );
}
