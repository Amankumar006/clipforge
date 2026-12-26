import { Component, StrictMode, type ErrorInfo, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App.tsx';
import './index.css';

interface ErrorBoundaryState {
  error: Error | null;
}

class ErrorBoundary extends Component<{ children: ReactNode }, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('ClipForge UI crashed', error, info.componentStack);
  }

  render() {
    if (this.state.error) {
      return (
        <main className="mx-auto max-w-xl px-6 py-20 text-zinc-900">
          <h1 className="text-lg font-semibold">ClipForge ran into a display error</h1>
          <p className="mt-2 text-sm text-zinc-600">Your job may still be processing on the server.</p>
          <pre className="mt-4 overflow-auto rounded-md bg-zinc-100 p-3 text-xs text-red-700">{this.state.error.message}</pre>
          <button
            type="button"
            className="mt-5 rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white"
            onClick={() => window.location.reload()}
          >
            Reload app
          </button>
        </main>
      );
    }
    return this.props.children;
  }
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </StrictMode>
);
