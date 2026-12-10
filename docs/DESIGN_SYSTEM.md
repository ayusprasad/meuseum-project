# Museum Guide design system

This is the shared visual foundation for the visitor and staff interfaces. It keeps the existing routes and API behavior, provides a responsive application shell, and hosts reusable controls without adding a UI package. The `/design` gallery is available in Vite development mode and to authenticated managers; its tables and charts intentionally contain no sample museum records.

## Fonts and offline assets

- **Source Serif 4** variable Latin WOFF2 (regular and italic), from `@fontsource-variable/source-serif-4` **5.3.2**, licensed under the SIL Open Font License 1.1. The license is in `frontend/public/fonts/OFL-Source-Serif-4.txt`.
- **DM Sans** variable Latin WOFF2, from `@fontsource-variable/dm-sans` **5.3.1**, licensed under the SIL Open Font License 1.1. The license is in `frontend/public/fonts/OFL-DM-Sans.txt`.
- `frontend/src/styles/tokens.css` declares local `@font-face` rules with `font-display: swap`. The runtime has no remote font import or font host requirement.
- `frontend/public/manifest.webmanifest` and `frontend/public/icons/` provide local install metadata and SVG icons. The manifest does not add a service worker or promise offline data access.

## Theme tokens and contrast

`frontend/src/styles/tokens.css` defines parchment/terracotta/forest light tokens and botanical dark tokens, plus dedicated image, camera, avatar, status, and focus colors. Use `var(--...)` rather than fixed theme colors in component rules. Theme changes update the document `data-theme`, saved preference, and the browser's `theme-color` metadata.

Text-pair contrast was calculated using the WCAG relative-luminance formula. The selected pairs meet the 4.5:1 AA target for normal text:

| Pair | Light | Dark |
| --- | ---: | ---: |
| Main ink on page | 11.62:1 | 14.11:1 |
| Main ink on card | 12.56:1 | 11.70:1 |
| Muted text on page | 6.53:1 | 10.90:1 |
| Muted text on card | 7.05:1 | 9.04:1 |
| Accent text/contrast text on accent | 7.29:1 | 7.16:1 |
| Gold on page | 4.90:1 | 9.26:1 |
| Success on page | 7.22:1 | 9.63:1 |
| Danger on danger surface | 6.93:1 | 7.48:1 |

Other status and imagery text pairs were also checked: light gold on soft surface 4.62:1; dark success on soft surface 6.54:1; dark gold on soft surface 6.28:1; image and avatar labels range from 8.21:1 to 11.13:1. Focus outlines use a contrasting accent token and are at least 3 px thick.

## Application shell

`frontend/src/main.tsx` supplies a skip link, labelled primary navigation, `main#main-content`, responsive navigation drawer, theme control with `aria-pressed`, and backend connection banner. The mobile navigation uses a native modal `<dialog>` for focus containment and Escape handling; it has independent `site-nav-*` classes and does not reuse the manager page's staff drawer. Route components remain `React.lazy` imports, including `/collection` and `/design`.

The global `ErrorBoundary` hides raw dynamic-import URLs and provides a cache-busting reload action for stale chunk failures. `frontend/src/style.css` includes keyboard focus, wrapped score rows, reduced-motion behavior, mobile layout, and print rules. Print output removes controls and preserves readable artifact and answer content.

## Shared component APIs

Import controls from `frontend/src/components/ui.tsx`. `ui.css` is imported with the component module, so the gallery's component styles remain in its lazy CSS asset.

| Component | Main props / behavior |
| --- | --- |
| `Button` | Native button props; `variant`: `primary`, `secondary`, or `quiet`. |
| `IconButton` | Native button props plus required `label`; optional `variant`; 44 px minimum target. |
| `Input`, `Textarea`, `Select` | Native element props plus optional visible `label`; uses `name`, `id`, or a generated id. Supply an accessible name when omitting the visible label. |
| `Toggle` | `label`, `checked`, `onChange`, optional `disabled`/`id`; exposes switch state with `aria-checked`. |
| `Checkbox` | Native checkbox props plus required visible `label`. |
| `Tabs` | `label`, `items`, `value`, `onChange`; a labelled, keyboard-native pressed-button group. |
| `Card`, `Badge`, `RoleBadge` | Content container; `Badge` accepts neutral/success/warning/danger tone; `RoleBadge` styles a role name. |
| `Toast`, `Banner` | `Toast` announces a message and dismisses after six seconds; `Banner` accepts content, tone, and optional `status`/`alert` role. |
| `Dialog`, `Drawer` | `open`, `onClose`, accessible `label`, and children; built on native modal dialog behavior, including focus containment and Escape. `Drawer` applies the side-panel layout. |
| `Skeleton`, `EmptyState` | Loading lines; or a titled empty state with optional description/action. |
| `ProgressSteps` | `steps: { label, state: done\|current\|upcoming }[]`, optional accessible label. |
| `DataTable` | `items`, typed `columns` (`key`, `label`, optional `render`), accessible `label`, optional per-row label function. Horizontal overflow is keyboard accessible. |
| `ChartCard` | Typed `items`, title, label/value accessors, and table columns; values are bounded to 0–100 for the simple bar view; toggle exposes the accessible table alternative. |
| `StatTile` | `label`, `value`, and optional note. |
| `Icon` | Inline SVG `name` and optional `size`; decorative icons are hidden from assistive technology. |

Primitives are intentionally data-agnostic. Pages should pass live service results, provide loading/empty/error states, and retain existing role checks and mutation paths.

Visitor answers keep a compact, wrapping one-line summary visible: Faithfulness, estimated accuracy, supported and unsupported sentences, integrity, and hallucination check. The "How was this checked?" disclosure keeps the sentence-level evidence and limitations available without putting retrieval internals in the answer view.

## Verification

`npm run build` runs TypeScript project compilation and Vite production bundling. The current design pass preserves lazy route chunks and the QR decoder split. No backend tests or database mutations are part of this design-system change.

The production build on 2026-12-10 was warning-free. Compared with the audit in `docs/UX_AUDIT.md`:

| Asset | Current raw / gzip | Audit baseline raw / gzip |
| --- | ---: | ---: |
| Entry JavaScript | 175.72 / 57.68 KB | 174.36 / 57.10 KB |
| Shared CSS | 9.84 / 2.98 KB | 23.13 / 5.75 KB |
| Scan route JavaScript | 12.81 / 4.64 KB | 11.91 / 4.43 KB |
| Scan route CSS | 4.44 / 1.46 KB | included in shared CSS |
| Artifact route JavaScript | 33.07 / 11.19 KB | 32.90 / 11.38 KB |
| Artifact route CSS | 12.91 / 3.25 KB | included in shared CSS |
| Collection route JavaScript | 3.35 / 1.43 KB | previously included in entry |
| Collection route CSS | 3.04 / 1.01 KB | included in shared CSS |

The `/` view loads shared + scan CSS: **14.28 / 4.44 KB**, below the old shared CSS baseline. Artifact loads shared + artifact CSS: **22.75 / 6.23 KB**; raw bytes are **0.38 KB below** baseline, while gzip is **0.48 KB above**. The entry JavaScript is **1.36 KB raw / 0.58 KB gzip above** its baseline. WOFF2 files total **139,444 bytes** (DM Sans 36,932; Source Serif 4 regular 50,936; Source Serif 4 italic 51,576) and are separate from the JavaScript/CSS figures.

## Final verification

- `npm run build`: passed with TypeScript and Vite.
- `scripts/test_isolated.py tests -q`: **220 passed, 1 skipped**. The suite used a temporary copy with MySQL and local model startup disabled; the live museum database was not changed.
- Browser checks: all 10 routes in light and dark themes had **0 critical or serious axe findings**. The 320 px and 390 px layouts had no horizontal overflow. The first keyboard Tab reached the skip link. The manager section drawer passed mocked keyboard navigation, Escape, focus return, and axe checks.
- `scripts/e2e_camera_click.cjs`: **19/19** against an isolated SQLite copy. `scripts/e2e_connection_state.cjs`, `scripts/e2e_evaluation_line.cjs` (10 scenarios at desktop and mobile), `scripts/e2e_scores.cjs`, and `scripts/e2e_source_display.cjs` passed.
- The live MySQL role/upload E2E was not run because it creates users and documents and changes MySQL and museum SQLite rows. The audit and screenshots therefore show the manager sign-in boundary; authenticated staff CRUD is not independently verified here. A real phone camera, screen reader, and physical-device HTTPS session remain unverified.
- The 192-row held-out RAG evaluation and backend latency comparison were not rerun because no backend or retrieval code changed. The asset budget still has the small deltas above; the offline fonts are additional self-hosted WOFF2 files.
