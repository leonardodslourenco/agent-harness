---
name: ui-craft-audit
description: >-
  Implements approved DESIGN_PLAN.md UI slices from DESIGN.md tokens, runs
  check_tokens.py to catch hardcoded colors, and audits craft, media,
  responsiveness, states, and a11y across 3 viewports. Activate when building
  or auditing UI slices; DO NOT activate before DESIGN.md approval.
---

# UI Craft & Visual Audit

Build each approved visual slice strictly from `DESIGN.md` and validate it deterministically and visually before closing the slice.

## Phase 1 — Token-Faithful Implementation

1. **Check gate:** confirm `DESIGN.md` and `DESIGN_PLAN.md` are approved on a dedicated branch (`feat/` or `fix/`).
2. **Milestone 0 first:** create the real token layer (CSS variables / `@theme` / `ThemeData` / `StyleSheet`), load declared fonts, and verify assets exist before feature screens.
3. **Craft execution:**
   - Alternate section compositions intentionally (asymmetric splits, full-bleed media, tabular metric bands, surface contrast shifts).
   - Keep images undistorted (`aspect-ratio`, `object-cover`, overlays under text); restrict SVG to UI icons, vector logos, or illustrative themes.
   - Animate compositor properties (`transform`, `opacity`, `clip-path`) with `prefers-reduced-motion` support.
   - Wire semantic landmarks (`h1` unique, `<label>`, `aria-label`, accurate `alt`) and required states while building.

## Phase 2 — Token Audit & 3-Viewport Inspection

1. **Deterministic token check:** run [check_tokens.py](../../scripts/check_tokens.py) (`python <path-to-check_tokens.py> --root src`). Replace reported hardcoded `#hex`/`rgb()`/`hsl()` with tokens (or add `token-ok` only on justified exceptions like third-party brand marks).
2. **Inspect rendered UI:**
   - **Browser Mode (preferred for web):** run the local dev server and inspect **Mobile (`375x812`)**, **Tablet (`768x1024`)**, and **Desktop (`1280x800+`)** for zero console/network/404 errors, loaded images (`naturalWidth > 0`), and smooth transitions without stuck `opacity: 0` or layout shift.
   - **Static Fallback (no browser / native mobile):** inspect markup/widgets, styles, tokens, and asset paths directly; mark report **Static mode**.
3. **5-Pillar Check & Verdict:** verify **Craft & Media**, **Token Fidelity**, **Responsiveness** (zero horizontal overflow), **States**, and **A11y**. Fix blockers, re-check, and output **Mode**, **5-Pillar Status**, **`check_tokens.py` Result**, and **Verdict** (`Approved` or `Blocked`).
