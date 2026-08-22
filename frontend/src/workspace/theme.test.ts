/**
 * Static CSS audit for the colorblind-safe ink system (GW3 Phase 1, "The Desk").
 *
 * The writer is red-green colorblind. This is the greppable half of Done-Means #4:
 * no dark-red / dark-green ink may survive, green is retired in favour of teal, and
 * every severity cue must carry a second, non-hue signal (a border STYLE).
 * The visual CVD-simulation half is verified separately (Task 9).
 *
 * These assertions read the CSS as raw text — they cannot be fooled by a token
 * indirection, because they scan for the literal banned colours anywhere.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

// Resolve from the workspace-relative source paths. Vitest runs with cwd at the
// frontend package root, so these are stable regardless of how import.meta.url
// is schemed under the test transform.
const theme = readFileSync(
  resolve(process.cwd(), "src/workspace/theme.css"),
  "utf8",
);
const studio = readFileSync(
  resolve(process.cwd(), "src/studio/studio.css"),
  "utf8",
);
const themeLower = theme.toLowerCase();
const studioLower = studio.toLowerCase();

describe("colorblind-safe ink system — banned colours", () => {
  // The retired dark-red (editor) and dark-green (strength) literals, in every
  // form a stylesheet could smuggle them back in: hex, spaced rgba, unspaced rgba.
  const banned: { label: string; needle: string }[] = [
    { label: "dark red hex #c34a33", needle: "#c34a33" },
    { label: "dark green hex #58754a", needle: "#58754a" },
    { label: "soft green hex #9dbd8e", needle: "#9dbd8e" },
    { label: "red rgba (spaced)", needle: "rgba(195, 74, 51" },
    { label: "red rgba (unspaced)", needle: "rgba(195,74,51" },
    { label: "dark green rgba (spaced)", needle: "rgba(88, 117, 74" },
    { label: "dark green rgba (unspaced)", needle: "rgba(88,117,74" },
    { label: "soft green rgba (spaced)", needle: "rgba(157, 189, 142" },
    { label: "soft green rgba (unspaced)", needle: "rgba(157,189,142" },
  ];

  for (const { label, needle } of banned) {
    it(`theme.css contains no ${label}`, () => {
      expect(themeLower).not.toContain(needle.toLowerCase());
    });
    it(`studio.css contains no ${label}`, () => {
      expect(studioLower).not.toContain(needle.toLowerCase());
    });
  }

  it("no old dark-red variant sneaks past the vermillion ceiling (banned hexes absent)", () => {
    // Belt-and-braces: the specific retired darks must never reappear in either file.
    for (const hex of ["#c34a33", "#58754a", "#9dbd8e", "#5c7a4c", "#e4a08f"]) {
      expect(themeLower).not.toContain(hex);
      expect(studioLower).not.toContain(hex);
    }
  });
});

describe("green is retired in favour of teal", () => {
  it("the old --bp-green: #58754a definition is gone", () => {
    // Tolerate any whitespace between the token, colon, and value.
    expect(themeLower).not.toMatch(/--bp-green\s*:\s*#58754a/);
  });

  it("if --bp-green still exists, it is not the old green value", () => {
    const match = themeLower.match(/--bp-green\s*:\s*([^;]+);/);
    if (match) {
      const value = match[1].trim();
      expect(value).not.toBe("#58754a");
      // it now aliases teal (either directly or via var(--bp-teal))
      expect(value === "var(--bp-teal)" || value.includes("2e8f8f")).toBe(true);
    }
  });

  it("a teal token exists to carry the strength/approval role", () => {
    expect(themeLower).toMatch(/--bp-teal\s*:\s*#2e8f8f/);
  });
});

describe("retired-rail CSS purge — no duplicate galley/rail definitions", () => {
  // The deleted Review/Canon rails left `.bp-*` rules that collided with the new
  // galley LetterDoc / CanonBookDoc classes and (being later in the file) won the
  // cascade — plan items painted whole-line red, the letter body shrunk to the
  // rail's 14px, canon entity headers went ink-faint. These guard the fix.
  function selectorCount(sel: string): number {
    // Count bare simple-selector rule openings: `\n  .sel {`
    const re = new RegExp(`(^|\\n)\\s*${sel.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\s*\\{`, "g");
    return (theme.match(re) ?? []).length;
  }

  it("the letter body class .bp-letter-open is defined exactly once (galley paper style)", () => {
    expect(selectorCount(".bp-letter-open")).toBe(1);
  });

  it("the canon entity header .bp-canon-entity is defined exactly once (book style)", () => {
    expect(selectorCount(".bp-canon-entity")).toBe(1);
  });

  it("no bare .bp-plan-{must,should,could} rule paints the whole plan item by hue", () => {
    // Severity may color the marker (::before) and the word label (.bp-plan-sev),
    // never the bare item. A bare `.bp-plan-must {` rule is the retired rail bug.
    for (const rank of ["must", "should", "could"]) {
      expect(theme).not.toMatch(new RegExp(`\\.bp-plan-${rank}\\s*\\{`));
    }
  });
});

describe("GW3 Phase 4 — search CSS hygiene (K1, K7)", () => {
  it("K1: exactly ONE @keyframes bp-caret-blink survives (jazz remnant removed)", () => {
    const count = (theme.match(/@keyframes\s+bp-caret-blink\b/g) ?? []).length;
    expect(count).toBe(1);
  });

  it("K1: the dead .bp-voice-error rule is gone", () => {
    expect(themeLower).not.toContain("bp-voice-error");
  });

  it("K7: per-instance ::highlight rules exist for BOTH galley and table families", () => {
    for (const name of [
      "bp-find-galley",
      "bp-find-galley-current",
      "bp-find-table",
      "bp-find-table-current",
    ]) {
      expect(theme).toContain(`::highlight(${name})`);
    }
  });
});

describe("severity carries a second, non-hue cue (border-style)", () => {
  // Tightened: each severity's border STYLE must be WIRED to its own anchor
  // class, not merely present somewhere in the file. A per-class regex catches a
  // rule that lost its style keyword even while the word survives elsewhere.
  const wired: { cls: string; style: string }[] = [
    { cls: "bp-anchor-must", style: "solid" },
    { cls: "bp-anchor-should", style: "dashed" },
    { cls: "bp-anchor-could", style: "dotted" },
    { cls: "bp-anchor-strength", style: "double" },
  ];
  for (const { cls, style } of wired) {
    it(`.${cls} is wired to a "${style}" rule`, () => {
      // `[^}]*` keeps the match inside the class's own rule block.
      expect(theme).toMatch(new RegExp(`${cls}[^}]*\\b${style}\\b`));
    });
  }
});
