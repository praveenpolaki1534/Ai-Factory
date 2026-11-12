import { describe, expect, it } from "vitest";

import { canReprocess, documentTone, scanSummary } from "@/features/projects/queries";

describe("document status", () => {
  it("labels every backend status (05 §4.2)", () => {
    expect(documentTone("uploaded")).toEqual({ tone: "busy", label: "Queued for ingestion" });
    expect(documentTone("uploaded", { ingestion: { reason: "needs_extractor" } }).label).toBe(
      "Stored · no text extractor for this type yet",
    );
    expect(documentTone("extracting")).toEqual({ tone: "busy", label: "Extracting text" });
    expect(documentTone("ingested")).toEqual({ tone: "ok", label: "Ingested" });
    expect(documentTone("failed").tone).toBe("fail");
  });

  it("allows reprocessing only when nothing is running", () => {
    expect(["uploaded", "ingested", "failed"].every(canReprocess)).toBe(true);
    expect(["validating", "extracting", "indexing", "rejected"].some(canReprocess)).toBe(false);
  });

  it("reads the stored scan summary and the spec's example shape", () => {
    expect(
      scanSummary({
        verdict: "critical",
        critical_chunks: 2,
        warning_chunks: 1,
        redactions: 3,
        scanned_at: "t",
      }),
    ).toEqual({
      verdict: "critical",
      criticalChunks: 2,
      warningChunks: 1,
      redactions: 3,
      scannedAt: "t",
    });
    expect(scanSummary({ verdict: "warnings", findings_count: 1 })).toMatchObject({
      verdict: "warning",
      warningChunks: 1,
    });
    expect(scanSummary(null)).toBeNull();
    expect(scanSummary({ verdict: "unknown" })).toBeNull();
  });
});
