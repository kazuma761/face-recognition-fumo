import { useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Loader2, ScanFace } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth";
import { Button, Card, CardContent, Field, Input } from "@/components/ui";

export function LoginPage() {
  const { user, login } = useAuth();
  const nav = useNavigate();
  const loc = useLocation() as { state?: { from?: string } };
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (user) return <Navigate to={loc.state?.from ?? "/"} replace />;
  return (
    <div className="flex min-h-full items-center justify-center bg-muted/40 p-4">
      <Card className="w-full max-w-sm">
        <CardContent className="space-y-5 p-6">
          <div className="flex items-center gap-2">
            <ScanFace className="h-6 w-6 text-primary" />
            <div>
              <h1 className="text-lg font-semibold">FaceAttend</h1>
              <p className="text-xs text-muted-foreground">Sign in to the attendance dashboard</p>
            </div>
          </div>
          <form
            className="space-y-4"
            onSubmit={async (e) => {
              e.preventDefault();
              setBusy(true);
              setError(null);
              try {
                await login(email, password);
                nav(loc.state?.from ?? "/", { replace: true });
              } catch (err: any) {
                setError(err?.message ?? "Login failed");
                toast.error(err?.message ?? "Login failed");
              } finally {
                setBusy(false);
              }
            }}
          >
            <Field label="Email" htmlFor="email">
              <Input id="email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required />
            </Field>
            <Field label="Password" htmlFor="password" error={error ?? undefined}>
              <Input id="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            </Field>
            <Button type="submit" className="w-full" disabled={busy}>
              {busy && <Loader2 className="animate-spin" />} Sign in
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
