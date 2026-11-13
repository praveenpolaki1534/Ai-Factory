import { describe, expect, it } from "vitest";

import { loadVerifyKeys, UsedTokens, verifyToken } from "./token.js";

/**
 * A token made by the api's signer (`aifp.preview.tokens.issue`) with a fixed key and time, so
 * this test fails when the two sides stop agreeing on the format.
 */
const PUBLIC_KEY = "A6EHv_POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg";
const PREVIEW = "abcdefghijklmnopqrstuvwxyz";
const ISSUED_AT = 1_800_000_000;
const TOKEN =
  "eyJhbGciOiJFZERTQSIsInR5cCI6IkpXVCJ9." +
  "eyJhdWQiOiJwcmV2aWV3IiwicGlkIjoiYWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXoiLCJwcmoiOiIwMDAwMDAwMC0w" +
  "MDAwLTAwMDAtMDAwMC0wMDAwMDAwMDAwMDEiLCJvcmciOiIwMDAwMDAwMC0wMDAwLTAwMDAtMDAwMC0wMDAwMDAwMDAw" +
  "MDIiLCJzdWIiOiIwMDAwMDAwMC0wMDAwLTAwMDAtMDAwMC0wMDAwMDAwMDAwMDMiLCJpYXQiOjE4MDAwMDAwMDAsImV4" +
  "cCI6MTgwMDAwMDMwMCwianRpIjoidmVjdG9yLWp0aS0wMDAxIn0." +
  "y7G9OcuXjhb3x98io25J9-KMmcuArewRL22t7OJpcoko9xbszMyHE7zHKlD1WESbge7muzCm1z2i29QT3U59CQ";

const keys = loadVerifyKeys([PUBLIC_KEY]);

describe("preview tokens", () => {
  it("accepts a token the api signed, once", () => {
    const used = new UsedTokens();
    expect(verifyToken(TOKEN, keys, PREVIEW, used, ISSUED_AT + 100)).toEqual({
      pid: PREVIEW,
      jti: "vector-jti-0001",
      exp: ISSUED_AT + 300,
      subject: "00000000-0000-0000-0000-000000000003",
    });
    expect(verifyToken(TOKEN, keys, PREVIEW, used, ISSUED_AT + 101)).toBe("replayed");
  });

  it("refuses a token for another preview, an expired one and a changed one", () => {
    const other = "bcdefghijklmnopqrstuvwxyza";
    expect(verifyToken(TOKEN, keys, other, new UsedTokens(), ISSUED_AT + 1)).toBe("wrong_preview");
    expect(verifyToken(TOKEN, keys, PREVIEW, new UsedTokens(), ISSUED_AT + 300)).toBe("expired");
    const [header, payload, signature] = TOKEN.split(".") as [string, string, string];
    const claims = JSON.parse(Buffer.from(payload, "base64url").toString("utf8")) as object;
    const forged = Buffer.from(JSON.stringify({ ...claims, pid: other })).toString("base64url");
    expect(
      verifyToken(`${header}.${forged}.${signature}`, keys, other, new UsedTokens(), ISSUED_AT),
    ).toBe("bad_signature");
    expect(verifyToken("not-a-token", keys, PREVIEW, new UsedTokens(), ISSUED_AT)).toBe(
      "malformed",
    );
  });

  it("refuses a token signed with a key it does not hold, and one with another algorithm", () => {
    const stranger = loadVerifyKeys(["AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"]);
    expect(verifyToken(TOKEN, stranger, PREVIEW, new UsedTokens(), ISSUED_AT + 1)).toBe(
      "bad_signature",
    );
    const none = Buffer.from(JSON.stringify({ alg: "none" })).toString("base64url");
    const [, payload, signature] = TOKEN.split(".") as [string, string, string];
    expect(
      verifyToken(`${none}.${payload}.${signature}`, keys, PREVIEW, new UsedTokens(), ISSUED_AT),
    ).toBe("malformed");
    expect(() => loadVerifyKeys(["c2hvcnQ"])).toThrow(/32 bytes/);
  });
});
