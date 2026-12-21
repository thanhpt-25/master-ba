# Spec 46: UI design kit and visual gate for generated frontends

Status: 46.1 built (kit and conventions); 46.2 and 46.3 open. Written after RUN-0025, which ended with every screen as unstyled HTML.

## 1. Finding

RUN-0025 reached IT 30/30 and ST 46/49, but its screens have no CSS, no layout and no visible feedback. The Implementation phase (spec 44) tests behaviour only; nothing in the stack scaffold, the conventions, the reviewer checklists or the gates asks for a finished look. The Basic Design names screens and items but not a visual system, so the coder has nothing to follow and the e2e writer has nothing to check.

## 2. Goal

Every frontend that MasterBA generates looks like a finished business application without a human designer in the loop (spec 45: the team decides). This is general for every stack and project; the HRM project is only the yardstick.

Non-goals: brand work per customer (a project may override the kit, section 6), pixel-perfect mock-ups from Basic Design, mobile apps.

## 3. The kit (stack-owned)

Each stack's scaffold ships a small design kit, written by MasterBA once per stack and not by the coder:

- **Tokens**: colour, spacing, type scale, radius, shadow, focus ring as CSS variables (`frontend/src/ui/tokens.css`).
- **Base**: reset, typography, forms, tables, buttons (`base.css`), imported once in `main.tsx`.
- **Shell**: an `AppShell` component (header with the signed-in user and sign-out, side or top menu, content area) that `App.tsx` uses for the menu of 4.x of spec 44.
- **Parts**: `Button`, `Field` (label, input, error text), `Table`, `Notice` (success, error, info), `EmptyState`, `Spinner`, `PageTitle`. Plain React, no external UI library, so the Docker build and the tests stay offline.
- Japanese business defaults: 日本語 fonts stack, date and number formats, 必須 mark, fixed button order (primary right).

The conventions of each stack (`stacks/*/conventions.md`) say: use the kit parts, no inline `style`, no new colour outside the tokens, every list has an empty state, every request has a loading and an error state, every form field has a label and an error text, every action that changes data shows a success notice.

## 4. Deterministic gate (`ui` code gate)

A new gate in `impl/code_gates.py`, run on frontend files after each slice that has screens and again in the system step:

1. `main.tsx` imports the kit stylesheets.
2. No inline `style=` attributes and no `<table>`, `<button>` or `<input>` outside the kit parts, except inside the kit itself.
3. Every `<input>` has an associated label (through `Field`).
4. Every screen file of the Basic Design has a loading, an error and an empty branch (a heuristic: the kit parts are used).
5. Colours in CSS written by the coder come from tokens.

Blocking for the coder like the other gates; the findings go back in the feedback.

## 5. Reviewer and visual check

- New checklist `UI-01` to `UI-05` (blocking where deterministic, advisory otherwise): consistency, feedback states, hierarchy, accessibility basics (contrast from tokens, focus order, labels), wording is natural Japanese.
- Phase B (later PR): the system step takes one screenshot per screen with Playwright after ST (the sandbox already has it), stored in `code/reports/RUN-####/screens/`, listed in the run report and the tab 実装. A vision-capable reviewer role reads them against the screen item and reports blockers for the coder. Behind a project setting because it costs tokens.

## 6. Per project override

`ProjectConfig.ui_theme` (optional): primary colour, font, logo text and density. The kit reads them as token overrides. No override means the stack default, so no question is ever asked of a person during a run.

## 7. Delivery plan

- **46.1** Kit and conventions for `nestjs-react` and `fastapi-react` (same React kit), scaffold tests, conventions text, AppShell wired into the scaffold.
- **46.2** The `ui` gate, the UI checklist, the reviewer rules in the coder's brief, tests with the fake sandbox.
- **46.3** Screenshots in the system step, the report section, the dashboard tab, the vision review behind a setting.
- Live check: a fresh run on a copy of PRJ-001 after 46.1 and 46.2; compare screenshots by eye with the owner.

## 8. Decisions already taken

- The kit is stack-owned and generic; the coder uses it and does not invent a look (consistency across slices, and it keeps tokens down).
- No external UI library in the first version (offline builds, stable tests).
- Visual review by a model is phase B and optional.

## 9. The kit of PR 46.1 (files and contracts)

Both React scaffolds (`nestjs-react`, `fastapi-react`) get the same `frontend/src/ui/` folder; every `.ts` and `.tsx` file starts with `// @trace scaffold`.

- `tokens.css` (custom properties: `--color-*`, `--space-*`, `--font-*`, `--radius`, `--shadow`, `--focus-ring`; a Japanese font stack first) and `base.css` (reset, body, headings, forms, tables, buttons, notices, shell layout). Both are imported by `main.tsx`; the tests need no import.
- `AppShell({ user, onSignOut, nav, current, onNavigate, children })`: header with the application name slot, the user ("{user} さん") and a sign-out button, a navigation list (`nav: { id, label }[]`, `current` marked with `aria-current="page"`) and the content area as `<main>`.
- `Button({ variant: 'primary' | 'secondary' | 'danger', busy, ...button props })`: `type` defaults to `button`; `busy` disables the button and sets `aria-busy`.
- `Field({ label, error, hint, required, control, ...input props })`: a label bound to the control with `useId`, a visible 必須 mark when `required`, the error text linked with `aria-describedby` and `aria-invalid`; `control(props)` replaces the default `<input>` for a select or a textarea.
- `Table({ columns, rows, rowKey, caption, empty })`: a table with a caption; no rows renders an `EmptyState` with `empty` (default text "データがありません。").
- `Notice({ kind: 'success' | 'error' | 'info', children })`: `role="alert"` for errors, `role="status"` otherwise.
- `EmptyState({ title, children })`, `Spinner({ label })` (`role="status"`, default label 読み込み中), `PageTitle({ children, actions })` (the one `h1` of a screen, with a slot for its buttons).
- `index.ts` exports all parts. The scaffold's `App.tsx` and `LoginPage.tsx` use them, so a project starts with a styled login and shell; the existing login tests keep their texts and roles.
- `conventions.md` of both stacks gets the rules of section 3 (kit parts only, no inline `style`, tokens only, loading, error and empty states, labelled fields, success notices) and says that `App.tsx` keeps a `nav` array with one entry per screen.
- `[workspace] refresh` lists the kit files, so a resumed project that already has code receives them (the coder's own `App.tsx` and `main.tsx` are not touched; 46.2 makes the gate ask for the stylesheet import).
- Tests: `ui/ui.test.tsx` covers every part (frontend coverage of the scaffold stays high); the stack tests check that both scaffolds have the same kit files.
