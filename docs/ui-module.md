# mochi ui: design

**Status: design proposal for mochi 0.2. Nothing here is built yet.**

## Goal

Let an AI agent build **native FileMaker layouts** (real FileMaker objects, not a web viewer) that look as polished as a modern HTML design: consistent spacing, type, colour, button states and icons.

- **In scope:** the static look, plus the states FileMaker itself supports (hover, pressed, focus, disabled, checked).
- **Out of scope:** animation, custom interaction, web viewers.

## Why a prompt alone isn't enough

"Use an 8-point grid and nicer buttons" helps a little. But the agent can't see a FileMaker layout through ADK, it's unreliable at placing dozens of objects by hand-computed coordinates, and "nicer" means something different in every session. So the design rules have to be **checked by code**, and the coordinates **computed by code**.

## Principles

1. **One source of truth.** Design tokens plus a layout spec generate both the FileMaker layout and an HTML preview, so they look the same by construction.
2. **The agent writes structure; code writes coordinates.** Specs say "a row of two cards with a medium gap", never "left: 312".
3. **Named styles only.** Every object wears a theme style generated from the tokens; no local formatting.
4. **Check before and after.** Lint before applying; one visual check at the end.
5. **Generic.** Nothing assumes a particular solution; project conventions live in settings.

---

## What ADK provides (checked against ADK 0.18's own help)

**Layouts:** `create:layout` and `update:layout`, each with `objects`.

- **Object types:** `field`, `label`, `portal`, `webViewer`, `group`, `line`, `rectangle`, `roundedRectangle`, `oval`, `tabControl`, `tabPanel`, `popoverButton`, `slideControl`, `slidePanel`, `buttonBar`, `button`, `graphic`, `chart`.
- **`bounds`:** `{left, top, width, height}` in points, relative to the parent object.
- **`anchors`:** `{top, left, right, bottom}`, each true or false. This is how an object resizes with the window.
- **`style`:** a named style from the layout's theme.
- **Nesting:** `objects` inside portals, groups, button bars, tab and slide panels, and popovers, with child bounds relative to the container.
- **Other useful keys:** `tooltip`, `hideCondition`, `placeholderText`, the accessibility keys, `objectName`, `action` (one script step), `scriptTriggers`, `parts`, `geometry`.
- **Icons:** `icon` takes the path of a PNG or SVG file on this machine, which FileMaker stores in the file's image library. `iconId` reuses one that's already there.

**Themes:** `create:theme` (derived from an existing theme) and `update:theme`.

- A theme has three payloads, `css`, `colorPalette` and `namedStyleNames`. Each one is replaced whole.
- **Theme CSS rules:**
  - selectors look like `objectType.StyleClass:state`
  - **no cascade**: each object type × style × state is its own slot
  - 19 states, including `normal`, `hover`, `pressed`, `focus`, `disabled`, `checked`, `placeholder`
  - only 8 shorthands (`padding`, `margin`, `border-color`, `border-style`, `border-width`, `border-radius`, `overflow`, `writing-mode`)
  - points are the default unit
  - gradients only in the old `-webkit-gradient(...)` form
  - about 40 FileMaker-only `-fm-*` properties, such as `-fm-icon-color`

**Not provided:** auto layout (no flexbox or grid), text measurement, and any way to render or screenshot a layout.

---

## The pieces

```
tokens.json ──► mochi ui theme ──► theme CSS + style names ──► mochi apply ──► FileMaker theme
     │                                       └──► preview.css
     ▼
spec.json ──► mochi ui lint ──► mochi ui build ──► layout ops ──► mochi apply ──► FileMaker layout
                                       └──► preview.html (same boxes, same styles)
                                                     │
            mochi ui snap ◄── FileMaker screenshot ◄─┴─► browser screenshot  (one side-by-side image)
```

All files live in `.mochi/ui/`:

```
.mochi/ui/
  tokens.json        colours, spacing, type, radii, sizes
  styles.json        optional overrides of the built-in component styles
  RULES.md           the agent rules for layout work (also installed as the Claude Code skill)
  icons/             one-colour SVG icons
  specs/             one spec per layout, e.g. Customer Detail.json
  out/               generated ops, preview.html, snapshots (not committed)
```

### 1. Design tokens: `tokens.json`

```json
{
  "grid": 8,
  "space":  { "xs": 4, "sm": 8, "md": 16, "lg": 24, "xl": 32, "xxl": 48 },
  "color":  { "bg": "#F6F6F4", "surface": "#FFFFFF", "text": "#1C1C1E", "textMuted": "#6B6B70",
              "border": "#E2E2DF", "primary": "#2F6FEB", "onPrimary": "#FFFFFF",
              "danger": "#D93B3B", "success": "#1F9D55", "warning": "#B7791F", "focus": "#2F6FEB" },
  "font":   { "family": "Helvetica Neue", "fallback": "Arial" },
  "type":   { "title":   { "size": 22, "weight": "bold",   "lineHeight": 28 },
              "heading": { "size": 17, "weight": "bold",   "lineHeight": 24 },
              "body":    { "size": 15, "weight": "normal", "lineHeight": 20 },
              "caption": { "size": 12, "weight": "normal", "lineHeight": 16 } },
  "radius": { "sm": 4, "md": 8, "lg": 12, "pill": 999 },
  "border": { "width": 1 },
  "control":{ "height": 40, "minTouch": 44 },
  "icon":   { "sm": 16, "md": 20, "lg": 24 }
}
```

- Values are in points.
- Only two font weights (normal and bold), the ones FileMaker renders reliably in every theme.
- Fonts must be installed on every client, so the default is a system font with a fallback.

### 2. Theme generator: `mochi ui theme`

- Builds one CSS slot per named style × object type × state, from the tokens and the built-in component styles.
- Writes `namedStyleNames` (display names such as "Button · Primary" for classes such as `ui_button_primary`) and a `colorPalette` from the token colours.
- Emits a single `update:theme` op, or `create:theme` derived from a base theme the first time, to run through `mochi apply`.
- **Keeps your existing styles.** It reads the current theme first and replaces only `ui_*` classes, because each payload is replaced whole.
- Also writes `preview.css` with the same values, for the HTML preview.

**Built-in styles (v1):**

| Group | Styles | States generated |
|---|---|---|
| Buttons | Primary, Secondary, Ghost, Danger, Icon | normal, hover, pressed, focus, disabled |
| Fields | Input, Input · Invalid, Label | normal, focus, placeholder, disabled |
| Text | Title, Heading, Body, Caption, Muted | normal |
| Shapes | Surface, Card, Divider, Pill | normal |
| Lists | Portal · List (row, alternate row, active row) | normal |
| Controls | Segmented (button bar), Tabs (tab control) | normal, hover, checked |
| Badges | Info, Success, Warning, Danger | normal |

### 3. Components

Each component is a recipe: parameters in, FileMaker objects out, each wearing a `ui_*` style. Each also knows its natural height, so the compiler can stack components.

| Component | Parameters | FileMaker objects |
|---|---|---|
| `text` | text, variant | label |
| `button` | label, variant, icon?, script? / action? | button (height = control height) |
| `iconButton` | icon, variant, tooltip, script? | button with icon only, at least minTouch × minTouch |
| `field` | field, label, placeholder?, width | label above a field (16 + 4 + 40 pt) |
| `card` | padding, children | rounded rectangle behind its children |
| `list` | occurrence, rows, rowHeight, columns | portal with one field or label per column |
| `segmented` | options, script? | button bar with segments |
| `tabs` | panels | tab control with tab panels |
| `badge` | text or field, tone | label wearing a Pill style |
| `header` | title, actions | title text plus right-aligned buttons |
| `divider` | none | line |
| `emptyState` | icon, title, text, action? | icon, two texts and a button, centred |

Projects can add their own recipes in `.mochi/ui/components/`. v1 accepts declarative recipes only (JSON describing a small box tree), so no project code runs.

### 4. Layout spec and compiler: `mochi ui build`

The agent describes the screen the way HTML/flex does:

```json
{
  "layout": "Customer Detail",
  "file": "Sales",
  "table": "Customer",
  "size": { "width": 1024, "height": 768, "resize": "fluid" },
  "root": { "stack": "column", "padding": "lg", "gap": "md", "children": [
    { "header": { "title": "Customer", "actions": [
      { "button": { "label": "Save", "variant": "primary", "script": "Save Customer", "icon": "check" } } ] } },
    { "row": { "gap": "md", "children": [
      { "card": { "width": "fill", "children": [
        { "field": { "field": "Customer::Name", "label": "Name" } },
        { "field": { "field": "Customer::Email", "label": "Email" } } ] } },
      { "card": { "width": 320, "children": [
        { "list": { "occurrence": "Customer_Invoice", "rows": 6, "rowHeight": 40,
                    "columns": [ { "field": "Customer_Invoice::Number", "width": "fill" },
                                 { "field": "Customer_Invoice::Total", "width": 96, "align": "end" } ] } } ] } } ] } } ] }
}
```

**Box model:** a deliberate subset of flexbox.

- `stack` is `column` or `row` (`row` and `column` keys are shortcuts).
- Spacing: `gap`, `padding`.
- Alignment: `align` (start, center, end, stretch) and `justify` (start, end, space-between).
- Sizes are `fill` (shares the remaining space), `hug` (the component's natural size), or a fixed size in points or token names.
- No wrapping. Same input, same output, every time.

**What the compiler does:**

1. Lays out the box tree and **snaps every edge to the grid**: spacing in multiples of 8, sizes in multiples of 4.
2. **Sets anchors** from the intent. A `fill` width anchors left and right, bottom-aligned items anchor to the bottom, everything else anchors top and left. A fluid layout then resizes like a responsive web page.
3. **Emits FileMaker objects** in z-order, backgrounds first, with child bounds made relative wherever FileMaker nests them (portals, groups, popovers, panels).
4. **Estimates text widths** with a per-font character-width table, for `hug` sizes and for "may be cut off" warnings.
5. **Writes the ops** to `out/<layout>.ndjson`, ready for `mochi apply`:
   - `create:layout` for a new layout
   - for an existing layout, replacing only the objects mochi created earlier, recognised by an `objectName` prefix (see open questions)
6. **Writes `out/<layout>.html`** from the same box tree with `preview.css`. That's the reference picture.

### 5. Lint: `mochi ui lint`

Runs on a spec before building, and on existing layouts (from the index's layout detail).

| Rule | Checks |
|---|---|
| Grid | Positions and spacing are multiples of the grid |
| Styles | Every object wears a `ui_*` named style; no `localStyle` |
| Touch | Buttons and controls are at least `minTouch` |
| Text fit | Estimated text width fits its box |
| Contrast | WCAG AA from token colours: 4.5:1 for body text, 3:1 for large text and icons |
| Overlap | No unintended overlaps (backgrounds behind content are allowed) |
| Bounds | Nothing past the layout width or a part's edge |
| Icons | File exists, square viewBox, one colour |
| Rhythm | Gaps between siblings are consistent |

### 6. Icons: `.mochi/ui/icons/`

- **Format:** square viewBox (24×24), filled shapes only (outline any strokes), no embedded colours, no text, no scripts.
- **`mochi ui icons check`** cleans each file (strips colours, ids, comments and editor metadata, sets the viewBox) and reports anything it can't fix.
- **Recolouring:** the theme colours icons per state (`-fm-icon-color`), so one file covers normal, hover, pressed and disabled. *Still to confirm that this applies to custom SVGs; see open questions.*
- **No duplicates:** the first use sends the file path (`icon`); later builds reuse the stored copy (`iconId`, found through the index), so the file's image library doesn't fill up with copies.
- **Icon sets:** start from an open-licence set and keep the licence file in `icons/`. Stroke-based sets need outlining first; filled sets work as they are.

### 7. Visual check: `mochi ui snap "Customer Detail"`

1. Screenshots the FileMaker layout. On macOS this captures the FileMaker Pro window showing the layout (`screencapture`, which needs Screen Recording permission). The fallback runs a small helper script that saves the layout as PDF and converts it to PNG; that helper is added to the file only if you agree.
2. Screenshots `out/<layout>.html` in a browser at the same size.
3. Joins the two into one side-by-side image, `out/<layout>.compare.png`.

The agent looks at **one image per layout, once, at the end**, not a screenshot after every change.

### 8. Agent rules, loaded only for layout work

The UI rules are **not** added to `AGENTS.mochi.md`. That file is read at the start of every session, so anything in it is paid for every time, even when the session never touches a layout. Instead, the rules load on demand:

- **Claude Code:** `mochi ui init` installs a skill, `.claude/skills/mochi-ui/SKILL.md`. Its description ("building or changing native FileMaker layouts, themes or icons") makes Claude Code load it only for layout tasks.
- **Other agents** (Cursor, Codex and others without skills): `AGENTS.mochi.md` gets one line: "For layout work, read `.mochi/ui/RULES.md` first."
- **One source:** the skill and `RULES.md` hold the same text, generated from one file, so they can't drift apart. `mochi install` refreshes both on update.

The rules themselves:

- Never compute coordinates by hand. Write or edit a spec in `.mochi/ui/specs/` and run `mochi ui build`.
- Use only catalogue components and token names. If something is missing, add a recipe or ask.
- Order of work: `mochi ui lint` → `mochi ui build` → `mochi apply` → one `mochi ui snap` at the end.
- To change the look, change tokens or styles and run `mochi ui theme`, never one object.

**Prompt template for users:**

> *"Build the Customer Detail layout from `.mochi/ui/specs/Customer Detail.json`. Primary action top-right; fields in one card, invoices in a second card 320 pt wide. Lint, build, apply, and send me one compare image at the end."*

---

## Token and time budget: making native layouts as cheap as web viewer screens

Native layouts built through ADK have cost noticeably more than web viewer screens. On a real ADK build we measured:

| Agent wrote | Calls | Average per call |
|---|---|---|
| Native layout ops (`create:layout` / `update:layout`) | 24 | about 6,900 characters |
| Theme CSS | 11 | about 4,400 characters |
| Web viewer code edits | 337 | about 2,500 characters |

Each native layout step was about **2.7× bigger** than a web viewer edit, and output is the most expensive kind of token. The reasons:

- every object carries full JSON (bounds, style, nesting)
- a fix usually meant sending the whole object list again
- the coordinate arithmetic happened in the model's reasoning
- several layout attempts failed at the dry run
- every visual check was another screenshot

**How mochi ui cuts each cost:**

| Cost | Today | With mochi ui |
|---|---|---|
| Writing objects | The agent writes every object's JSON | The agent writes a spec and the compiler expands it. The example spec above is about 1,300 characters and would become roughly 30 objects (an estimated 8–10k characters of ops): **about 6–8× less to write** |
| Small changes | Re-send the object list | Change one value in the spec (a width, a gap) and rebuild |
| Coordinates | Worked out in the model's reasoning, often wrong | Computed by the compiler, exact |
| Reading a layout | Raw layout JSON | `mochi show layout` or the spec itself |
| Theme | Hand-written CSS for every state | Generated once from tokens |
| Failed attempts | Found at the dry run, one round trip each | Most caught by lint, locally, before FileMaker |
| Generated ops | n/a | Written to a file, never printed; `mochi apply` prints one line |
| Visual checks | A screenshot after each change | One side-by-side image at the end |

**Time:** lint and build run locally in about a second. FileMaker round trips per layout drop from several to about two (apply, then one snap).

**Target:** a native layout should cost about the same as the equivalent web viewer screen. To verify, build the same screen both ways and compare with `mochi usage` (part of the testing plan).

---

## Commands

| Command | Does |
|---|---|
| `mochi ui init` | Creates `.mochi/ui/` with starter tokens, one example spec and `RULES.md`; installs the on-demand `mochi-ui` skill for Claude Code and adds the one-line pointer to `AGENTS.mochi.md` |
| `mochi ui theme` | Tokens → theme ops (keeps non-`ui_*` styles) and `preview.css` |
| `mochi ui lint [spec \| --layout NAME]` | Checks a spec, or an existing layout from the index |
| `mochi ui build SPEC` | Spec → layout ops and `preview.html` |
| `mochi ui snap LAYOUT` | FileMaker and preview screenshots, side by side |
| `mochi ui icons check` | Cleans and checks SVG icons |
| `mochi ui read LAYOUT` (phase 4) | Existing layout → approximate spec, for moving old layouts onto the system |

## What will still differ from HTML

- **Text** doesn't reflow or measure itself: heights are fixed and long text is cut off.
- **Fonts** must be installed on every client (and on the server for PDFs).
- **Portal rows** have a fixed height, and hover styling inside portals is limited.
- **Gradients** use the old syntax only; **shadows** depend on the object type (see open questions).
- **Rendering** (anti-aliasing, text baselines) differs slightly: expect "very close", not pixel-identical.

## Open questions to settle while building

1. **Updating an existing layout:** exactly how `update:layout` treats `objects` (replace all, or add), and whether `objectName` is a reliable handle for replacing only mochi's objects.
2. **Custom SVG recolouring:** does `-fm-icon-color` recolour any SVG, or only certain shapes? Test with three icons.
3. **Shadows:** which object types take a shadow in theme CSS, and under which property name.
4. **Selector names:** the theme CSS name for each layout object type (for example button → `button`, rectangle → `shape`, field → `edit_box`, label → `text`), taken from `filemaker help reference themeCss`.
5. **Text width estimates:** how accurate they are for the default fonts on macOS and Windows.
6. **Snapshots on Windows**, and from a hosted file without FileMaker Pro in front.
7. **Parts:** how header and footer behave on resize, and list layouts (repeating body) as well as form layouts.

## Build plan

| Phase | Delivers | Useful on its own because |
|---|---|---|
| 1 | `ui init`, tokens, `ui theme`, `ui lint --layout` | Gives any existing solution a consistent, state-complete theme and a list of layout problems |
| 2 | Components, `ui build`, `preview.html` | New layouts from specs, on the grid, matching the preview |
| 3 | `ui snap`, `ui icons check` | One-image visual checks; clean, recolourable icons |
| 4 | `ui read` | Moves existing layouts onto the system |

Each phase is tested on two different solutions before the next one starts.
