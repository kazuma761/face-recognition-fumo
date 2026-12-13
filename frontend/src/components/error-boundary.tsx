import { Component, type ReactNode } from "react";
import { AlertTriangle } from "lucide-react";

/** Keeps one broken page from blanking the whole dashboard; resets when the route changes. */
export class ErrorBoundary extends Component<{ children: ReactNode; resetKey?: string }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidUpdate(prev: { resetKey?: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="flex flex-col items-center justify-center gap-2 py-16 text-center" role="alert">
        <AlertTriangle className="h-8 w-8 text-destructive" />
        <p className="font-medium">This page hit an error</p>
        <p className="max-w-md text-sm text-muted-foreground">{this.state.error.message}</p>
        <button className="text-sm text-primary underline" onClick={() => this.setState({ error: null })}>Try again</button>
      </div>
    );
  }
}
