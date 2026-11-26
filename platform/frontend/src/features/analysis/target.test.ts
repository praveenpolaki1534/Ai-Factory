import { describe, expect, it } from "vitest";

import { DEFAULT_TARGET } from "@/features/analysis/queries";
import { isBuildable, stackName, targetMismatch } from "@/features/analysis/target";

describe("migration target (18 T0)", () => {
  it("names a stack by its backend and frontend", () => {
    expect(stackName(DEFAULT_TARGET)).toBe("FastAPI + React");
    expect(stackName({ backend: { framework: "nestjs" } })).toBe("NestJS");
    expect(stackName(null)).toBe("the target stack");
  });

  it("lists what the person chose that the platform does not build", () => {
    const chosen = {
      backend: { framework: "nestjs", language: "typescript" },
      frontend: { framework: "react", language: "typescript" },
      database: { engine: "mysql" },
    };
    expect(targetMismatch(chosen, DEFAULT_TARGET)).toEqual(["NestJS", "MySQL"]);
    expect(targetMismatch({ backend: { framework: "fastapi" } }, DEFAULT_TARGET)).toEqual([]);
    expect(targetMismatch(undefined, DEFAULT_TARGET)).toEqual([]);
  });

  it("accepts a choice whose every part is left out or built", () => {
    const base = { frontendLanguage: "typescript" };
    expect(
      isBuildable({ ...base, frontend: "react", backend: "fastapi", database: "postgresql" }, [
        DEFAULT_TARGET,
      ]),
    ).toBe(true);
    expect(
      isBuildable({ ...base, frontend: "none", backend: "fastapi", database: "none" }, [
        DEFAULT_TARGET,
      ]),
    ).toBe(true);
    expect(
      isBuildable({ ...base, frontend: "react", backend: "django", database: "postgresql" }, [
        DEFAULT_TARGET,
      ]),
    ).toBe(false);
    expect(isBuildable({ ...base, frontend: "vue", backend: "none", database: "none" }, [])).toBe(
      false,
    );
  });
});
