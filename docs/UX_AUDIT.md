# UX audit baseline

Audit date: 2026-12-10
Checkout: `feat/lan-hosting`, commit `8529ee5`. The brief names `2bc194e`, but the current checkout includes the later reliability/UI fix commit. This audit records the actual current baseline without changing frontend files.

## Baseline build

Command: `npm --prefix frontend run build`
Result: success, 50 modules transformed, Vite build completed in 2.69 s.

| Asset | Raw | Gzip |
| --- | ---: | ---: |
| Initial entry JS | 174.36 KB | 57.10 KB |
| Shared CSS | 23.13 KB | 5.75 KB |
| Entry plus CSS | 197.49 KB | 62.85 KB |
| Scan route chunk | 11.91 KB | 4.43 KB |
| Artifact route chunk | 32.90 KB | 11.38 KB |
| QR decoder lazy chunk | 130.63 KB | 47.43 KB |

The QR decoder remains a separate lazy asset. The design pass must preserve route-level `React.lazy()` and keep initial plus route-specific JS and shared CSS within the corresponding baseline sizes.

## Screenshot inventory

Screenshots are in [`screenshots/ui-audit`](screenshots/ui-audit/). External hosts were blocked by Playwright, so Google Fonts did not load. The running `5174/8001` instance was used only for page navigation and GET requests; no login, mutation route, or form submission was used. The running backend had MySQL enabled, so this capture does not satisfy the requested `MYSQL_ENABLED=false` isolation. The manager page remained at its authentication boundary; no manager data or login was captured. These limits should be resolved with an isolated review instance before using screenshots to judge authenticated staff states.

| Screen/state | Viewports and themes |
| --- | --- |
| Scan landing, camera idle | 390×844, 768×1024, 1440×900, light and dark |
| Collection with records | 390×844, 768×1024, 1440×900, light and dark |
| Artifact details, story and chat | 390×844, 768×1024, 1440×900, light and dark |
| Collection with no matches | 390×844, light and dark |
| Artifact not found | 390×844, light and dark |
| Artifact loading | 390×844, light and dark |
| Manager authentication boundary | 390×844, light and dark |

Representative files: `scan-390x844-light.png`, `collection-1440x900-dark.png`, `artifact-1440x900-light.png`, `collection-empty-light.png`, `artifact-error-light.png`, `artifact-loading-light.png`, and `manager-auth-light.png`.

## Screen jobs and breaks

| Screen | User job | Broken step observed in code or screenshots | Priority |
| --- | --- | --- | --- |
| Scan | Open the camera, scan a museum QR, or select a QR image | The text entry path is missing: `#qr-text-input`, Open, and Paste QR text are absent even though camera E2E expects them. The mobile helper says “paste with Ctrl+V”; error copy mentions a script path. `cameraError` can remain visible over later image-decoding status. | High |
| Collection | Find an artifact, inspect it, and open its record | The older 5173 screenshot showed a failed lazy module fetch. In this checkout CollectionPage is statically imported, which avoids that particular route chunk failure but increases the initial entry chunk. Search has no clear control, visible result count, or explicit no-match state. | High |
| Artifact and chat | Read the record, verify an answer, and ask a question | Story text is clamped without a reveal action; details are limited to eight fields. The answer panel exposes internal scoring names and refusal phrasing, and the score row can overflow on mobile. The header says ONLINE without checking connection state, streamed messages sit in a polite live region, and language options include an unverified Hindi label. | High |
| Add document | Submit a PDF and understand its processing result | The page uses `.add-document-page` while shared staff controls target `.staff-page`; file-by-file progress and extracted field preview need review. | Medium |
| Curator | Review submitted documents and their outcomes | Table lacks row-specific accessible names and searchable status handling is limited; staff jobs need recognizable per-row action labels. | Medium |
| Manager overview | Review visitor activity and move between manager tasks | The drawer is hidden on desktop and sets `aria-hidden` while closed. E2E switches sections directly from Overview to Questions, which will fail if desktop nav is unavailable. Several metric panels need exact table alternatives. | High |
| Manager Ask | Ask an analytics question and understand its answer | UI displays generated SQL and raw result-table details. Earlier screenshots show jargon and generic refusal for “how many questions … [artifact]”. Keep the validated analytics answers, but make evidence disclosure optional and improve artifact-question intent matching. | High |
| Login/setup/password | Sign in or complete first-time account setup | Login success reads stale identity immediately after refresh. Keep the existing routes and do not add password complexity hints. | Medium |
| Error page | Recover when a route or chunk fails | ErrorBoundary class and heading selectors do not match the CSS (`.boundary-actions` vs `.error-actions`, `h1` vs `h2`); dynamic module errors expose raw URLs. | High |
| PWA and print | Install, navigate with a keyboard, and print an artifact or QR | No manifest/icon links, skip link, main-content anchor, labelled primary nav, dynamic theme-color update, or print rules. | Medium |

## Preserve list and E2E contracts

- Preserve all current routes: `/`, `/collection`, `/artifact/:id`, `/add-document`, `/curator`, `/manager`, `/report`, `/login`, `/setup`, and `/change-password`. Settings stays removed.
- Keep camera start behind the “Scan QR code” button, Stop scanning, permission-denied alert, Try again, upload, paste-image behavior, secure-context guidance, and 409/404 handling.
- Keep QR text entry contract: `#qr-text-input`, a button named `Open`, and camera-failure fallback button named `Paste QR text`. `scripts/e2e_camera_click.cjs` also expects `Upload photo of QR`, “Camera permission was denied”, “Camera paused while this tab was hidden”, and the exact camera-on status.
- Keep chat input `#question`, “Send question”, and `role="region" aria-label="Answer evaluation"`; `scripts/e2e_access_roles.cjs` scans a QR, asks a question, and checks the completed evaluation region.
- Keep manager controls named Overview, Questions, Documents, Ask the dashboard, Reports, Users, and Refresh. Preserve keyboard arrow navigation between tabs, login field IDs, per-row review/task actions, and auth role boundaries in `scripts/e2e_access_roles.cjs`.
- Keep connection recovery language and behavior in `scripts/e2e_connection_state.cjs`: one failed artifact fetch must not show an unreachable banner or raw fetch error; repeated health failures show the banner; recovery clears it without reload.
- Keep faithful answer metrics, sources, voice controls, safe refusal, upload/approval, collection search, live feeds, CSV export, reports, user management, and the offline Roaming RAG data boundary.

## Design brief

Keep the warm parchment and forest palette in light mode and botanical green palette in dark mode. Use one bundled editorial serif for display headings and a bundled sans face for body text and controls. Use color tokens with tested text contrast instead of fixed theme-specific values embedded in component rules. Keep the scanner and its primary action visible on mobile, use readable wrapping for evidence and evaluation, and replace hidden truncation with explicit disclosure controls. Provide desktop manager navigation inline and a labelled mobile drawer with Escape, focus management, and a visible return path. Add landmarks, focus styles, reduced-motion handling, honest loading and empty states, and print layouts. The interface must work with all external network access blocked.
