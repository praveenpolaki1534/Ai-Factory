import { Component, type ErrorInfo, type ReactNode } from "react";

import { Button } from "@/components/ui/button";

interface Props {
  /** Names the area in the message, e.g. "Virtual office". */
  area: string;
  children: ReactNode;
  /** Changing the key resets the boundary (e.g. on navigation). */
  resetKey?: string;
  fallback?: (error: Error, reset: () => void) => ReactNode;
}

interface State {
  error: Error | null;
  resetKey: string | undefined;
}

/** Contains a crash to one panel so the rest of the workspace keeps working. */
export class ErrorBoundary extends Component<Props, State> {
  override state: State = { error: null, resetKey: this.props.resetKey };

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error };
  }

  static getDerivedStateFromProps(props: Props, state: State): Partial<State> | null {
    if (props.resetKey !== state.resetKey) return { error: null, resetKey: props.resetKey };
    return null;
  }

  override componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`[aifp] ${this.props.area} crashed`, error, info.componentStack);
  }

  reset = () => {
    this.setState({ error: null });
  };

  override render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    if (this.props.fallback) return this.props.fallback(error, this.reset);
    return (
      <div
        role="alert"
        className="flex flex-col items-start gap-3 rounded-lg border border-destructive/40 bg-destructive/5 p-4 text-sm"
      >
        <p className="font-medium text-destructive">{this.props.area} stopped working</p>
        <p className="text-foreground">{error.message || "An unexpected error occurred."}</p>
        <Button variant="outline" size="sm" onClick={this.reset}>
          Reload {this.props.area.toLowerCase()}
        </Button>
      </div>
    );
  }
}
