import { ApiStatusCard } from "@/features/health/ApiStatusCard";

export function App() {
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-8 px-4 py-12">
      <header className="text-center">
        <h1 className="text-3xl font-bold tracking-tight">AI Factory Platform</h1>
        <p className="mt-2 text-muted-foreground">
          From any requirement to a production-ready application.
        </p>
      </header>
      <ApiStatusCard />
    </main>
  );
}
