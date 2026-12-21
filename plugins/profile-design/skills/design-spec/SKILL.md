---
name: design-spec
description: >-
  Extracts brand tokens into DESIGN.md, checks WCAG 2.1 contrast with
  contrast.py, renders a gitignored design-preview.html, and writes a Mode A/B
  DESIGN_PLAN.md. Activate when defining or revising a UI design system or
  plan; DO NOT activate for minor CSS edits or bug fixes.
---

# Design Spec & Plan

Produce an approved `DESIGN.md`, `design-preview.html`, and `DESIGN_PLAN.md` before writing application UI code.

## Phase 1 — Brand Research, `DESIGN.md` & Preview

1. **Collect real brand assets:** for any named brand or URL, inspect the official site (in browser when available) to capture real logo, palette, typography, slogan, and photography into a clean folder (`public/images/` or `assets/`). If direction is unclear, ask 3–4 short questions with recommended defaults.
2. **Author `DESIGN.md`** at the repo root:
   - **Direction:** Mode A or Mode B, theme (`Light | Dark | Dual`), surface separation strategy, and real brand notes.
   - **Semantic Color Tokens:** `bg-canvas`, `bg-surface`, `bg-elevated`, `text-primary`, `text-muted`, `border-subtle`, `border-strong`, `accent-primary`, `accent-hover`, `status-success/warning/error` (plus dual-theme pairs if applicable).
   - **Typography:** families + fallbacks and scale (`token`, mobile/desktop size, weight, line-height, tracking).
   - **Layout, Radii, Elevation & Motion:** spacing scale (`4px`–`96px`), max-width, breakpoints (`375px / 768px / 1280px`), exact `radius-*`/`shadow-*`, durations (`150ms`–`600ms`), easing, and reduced-motion behavior.
   - **Media, Components, Do/Don't & Stack Mapping:** asset ratios/overlays, base component specs, 4–6 Do and Don't rules, and target token convention (`@theme`/CSS vars, `ThemeData`, or `StyleSheet`).
3. **Verify WCAG 2.1 contrast:** run [contrast.py](../../scripts/contrast.py) (`python <path-to-contrast.py> "#fg" "#bg"` or `--file DESIGN.md`) on every foreground/background pair and fix any AA failure (`4.5:1` normal / `3.0:1` large) before previewing.
4. **Generate `design-preview.html`** (confirm it is in `.gitignore`): show a real above-the-fold mini-hero + one key section with real assets/motion, plus token swatches with verified ratios, type scale, and interactive buttons/inputs. **Pause for explicit approval.**

## Phase 2 — `DESIGN_PLAN.md`

After `DESIGN.md` approval, create `DESIGN_PLAN.md` on `docs/project-setup` without duplicating token tables:
- **Mode A:** section map (hero, alternating cadence, media/interactions, CTAs) in 2–3 lean milestones for landing pages.
- **Mode B:** screen inventory, persistent `AppShell`/routes, component layers (Primitives -> Shell -> Domain), and async states.
- Start with **Milestone 0** (token layer, fonts, assets, base shell), followed by visual slices audited with `ui-craft-audit`.
- List real open decisions with 1-line defaults, then **pause for explicit approval**.
