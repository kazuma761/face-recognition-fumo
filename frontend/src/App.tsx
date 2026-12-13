import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { LiveProvider } from "@/lib/live";
import { AppLayout } from "@/components/layout";
import { LoginPage } from "@/pages/login";
import { OverviewPage } from "@/pages/overview";
import { CamerasPage } from "@/pages/cameras";
import { CameraDetailPage } from "@/pages/camera-detail";
import { EmployeesPage } from "@/pages/employees";
import { EmployeeFormPage } from "@/pages/employee-form";
import { EmployeeDetailPage } from "@/pages/employee-detail";
import { EmployeeImportPage } from "@/pages/employee-import";
import { UnknownsPage } from "@/pages/unknowns";
import { AttendancePage } from "@/pages/attendance";
import { EventsPage } from "@/pages/events";
import { SettingsPage } from "@/pages/settings";

function RequireAuth({ children }: { children: JSX.Element }) {
  const { user, loading } = useAuth();
  const loc = useLocation();
  if (loading) {
    return <div className="flex h-full items-center justify-center text-muted-foreground"><Loader2 className="h-5 w-5 animate-spin" /></div>;
  }
  if (!user) return <Navigate to="/login" replace state={{ from: loc.pathname }} />;
  return children;
}

function RequireAdmin({ children }: { children: JSX.Element }) {
  const { isAdmin } = useAuth();
  return isAdmin ? children : <Navigate to="/" replace />;
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        element={
          <RequireAuth>
            <LiveProvider>
              <AppLayout />
            </LiveProvider>
          </RequireAuth>
        }
      >
        <Route index element={<OverviewPage />} />
        <Route path="cameras" element={<CamerasPage />} />
        <Route path="cameras/:id" element={<CameraDetailPage />} />
        <Route path="employees" element={<EmployeesPage />} />
        <Route path="employees/new" element={<RequireAdmin><EmployeeFormPage /></RequireAdmin>} />
        <Route path="employees/import" element={<RequireAdmin><EmployeeImportPage /></RequireAdmin>} />
        <Route path="employees/:id" element={<EmployeeDetailPage />} />
        <Route path="employees/:id/edit" element={<RequireAdmin><EmployeeFormPage /></RequireAdmin>} />
        <Route path="unknown" element={<UnknownsPage />} />
        <Route path="attendance" element={<AttendancePage />} />
        <Route path="events" element={<EventsPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
