/** The stack a migration is built to, against the stack the person chose at creation (18 T0).
 *
 * The platform builds migrations to the stacks `GET /migration/targets` lists. A project may
 * have been created with another target (the creation page lets a person name any stack, so a
 * transformation can recommend it); the pages say so instead of silently building something
 * else. */
import {
  BACKENDS,
  DATABASES,
  FRONTENDS,
  type StackChoice,
} from "@/features/projects/creation/stacks";
import type { MigrationTarget } from "@/features/analysis/queries";

type Stack = Record<string, unknown> | null | undefined;

function part(stack: Stack, name: string, key: string): string | null {
  const value = stack?.[name];
  if (value === null || typeof value !== "object") return null;
  const found = (value as Record<string, unknown>)[key];
  return typeof found === "string" && found !== "" ? found : null;
}

function label(list: readonly { value: string; label: string }[], value: string): string {
  return list.find((c) => c.value === value)?.label ?? value;
}

/** "FastAPI + React" for a target or a stored stack; the database is left out of the name. */
export function stackName(stack: Stack): string {
  const backend = part(stack, "backend", "framework");
  const frontend = part(stack, "frontend", "framework");
  const names = [
    backend ? label(BACKENDS, backend) : null,
    frontend ? label(FRONTENDS, frontend) : null,
  ].filter((n): n is string => n !== null);
  return names.length > 0 ? names.join(" + ") : "the target stack";
}

/** The parts of the stack chosen at creation that the built target does not match, as the
 * names the person picked ("NestJS", "MySQL"). Empty when they agree, or when nothing was
 * chosen for a part. */
export function targetMismatch(chosen: Stack, target: MigrationTarget): string[] {
  const differs: string[] = [];
  const checks: [string, string, readonly { value: string; label: string }[]][] = [
    ["backend", "framework", BACKENDS],
    ["frontend", "framework", FRONTENDS],
    ["database", "engine", DATABASES],
  ];
  for (const [name, key, list] of checks) {
    const wanted = part(chosen, name, key);
    const built = part(target, name, key);
    if (wanted !== null && built !== null && wanted !== built) differs.push(label(list, wanted));
  }
  return differs;
}

/** Whether the creation page's "To" choice is one the platform can build: every part is either
 * left out or the same as one listed target's. */
export function isBuildable(choice: StackChoice, targets: readonly MigrationTarget[]): boolean {
  return targets.some((target) => {
    const same = (picked: string, name: string, key: string): boolean =>
      picked === "none" || picked === part(target, name, key);
    return (
      same(choice.backend, "backend", "framework") &&
      same(choice.frontend, "frontend", "framework") &&
      same(choice.database, "database", "engine")
    );
  });
}
