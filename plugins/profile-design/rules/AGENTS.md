# Design Profile Rules

- **Design Gate:** Never write application UI code before `DESIGN.md` (+ gitignored `design-preview.html`) is explicitly approved by the user; for multi-screen apps or complex layouts, also get `DESIGN_PLAN.md` approved first.
- **Single Source of Truth:** Every color, font, spacing, radius, shadow, and motion curve must come from `DESIGN.md` tokens. If a token is missing, update `DESIGN.md` first instead of hardcoding values in UI files.
- **Mode A vs. Mode B:**
  - **Mode A (Website / Landing):** prioritize above-the-fold clarity, varied section cadence, real brand/media fidelity, and conversion flows. Do not add artificial `loading`/`empty`/`error` states to static sections.
  - **Mode B (Web / Mobile App):** prioritize end-to-end flows, persistent shell/navigation, and real `loading`, `empty`, and `error` states on async views and forms.
- **Anti-Slop Craft:** Avoid vague aesthetic adjectives and repetitive "centered heading + 3 identical cards" layouts. Match media style to the theme (real brand photography/logos vs. vector illustrations only for illustrative themes).
- **States & A11y:** Implement `default`, `hover`, `focus-visible`, `active`, and `disabled` on all interactive controls; enforce WCAG AA contrast, semantic landmarks, `>= 44x44px` mobile touch targets, and `prefers-reduced-motion`.
- **On-Demand Skills:** Use `design-spec` for brand extraction, `DESIGN.md`, `design-preview.html`, and `DESIGN_PLAN.md`; use `ui-craft-audit` when implementing UI slices and running token + 3-viewport visual audits.
