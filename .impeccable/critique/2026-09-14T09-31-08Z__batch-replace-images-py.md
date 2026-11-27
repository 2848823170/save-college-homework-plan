---
target: batch_replace_images.py
total_score: 25
max_score: 40
na_heuristics: 
p0_count: 1
p1_count: 2
target_identity: "file:C:\\Users\\Administrator\\PycharmProjects\\PythonProject\\朱海鹏最严厉的父亲\\batch_replace_images.py"
target_fingerprint: "sha256:68f3cdbff5535daa4bebd82582a47019b3c4e98e1e044069df1c378f4b8fb309"
target_path: "C:\\Users\\Administrator\\PycharmProjects\\PythonProject\\朱海鹏最严厉的父亲\\batch_replace_images.py"
timestamp: 2026-09-14T09-31-08Z
slug: batch-replace-images-py
closed: true
---
`Method: dual-agent (A: a0affd9aa6b9bffd3 · B: ad9fac8eee46e6bbb)`

**Platform note:** native Windows Tkinter/ttk desktop app, not a web page — no DOM, no dev server, and the project's `detect.mjs` linter targets HTML/CSS/JSX syntax absent from this file. A live-screenshot attempt failed because the automation session could not bring the Tk window to the foreground on this machine. Both assessments are grounded in a full, independently-verified read of the source; line citations were spot-checked against the live file and all checked out exactly.

## Design Health Score

| # | Heuristic | Score | Key Issue |
|---|-----------|-------|-----------|
| 1 | Visibility of System Status | 3 | Progress bar + phase text cover the real path, but the app logs a "written" status even on the path where nothing was written (see P0) |
| 2 | Match System / Real World | 3 | Domain-correct Chinese copy, concrete example hint; minor jargon softened by inline hint |
| 3 | User Control and Freedom | 2 | No cancel for a running batch or for the blocking Tesseract-installer download |
| 4 | Consistency and Standards | 3 | Consistent hint styling; error-dialog titles drift between "提示"/"失败"/"错误" for the same severity |
| 5 | Error Prevention | 3 | Strong `_collect_inputs` validation; Spinbox range (1–15) isn't enforced on typed values, only the arrows |
| 6 | Recognition Rather Than Recall | 3 | Full settings persistence across runs; no inline warning near the output-path field when it equals the source |
| 7 | Flexibility and Efficiency | 1 | Zero keyboard bindings anywhere in the file — no Enter-to-run, no arrow-key paging |
| 8 | Aesthetic and Minimalist Design | 2 | 8 stacked sections in one non-scrolling window; indentation done with literal full-width spaces instead of padding |
| 9 | Error Recovery | 4 | Genuinely excellent — permission errors name the exact file and the likely cause with next steps |
| 10 | Help and Documentation | 1 | No help affordance beyond 3 inline gray hint labels |
| **Total** | | **25/40** | **Acceptable — solid engineering, real usability gaps** |

## Design Specificity Verdict

**LLM assessment:** The feature set is genuinely task-specific (OCR-zoom preview, dual detection/output panes, one-click Tesseract installer) but none of that specificity shows up visually — every section gets identical LabelFrame→Frame→Label/Entry treatment, zero ttk.Style() customization, zero custom fonts. A well-engineered backend wrapped in default Tk chrome, not an interface authored around its task.

**Deterministic scan:** `detect.mjs --json` returned exit 0, `[]`. Verified this is not meaningful: the detector's rule set matches CSS/Tailwind/JSX syntax that cannot appear in Python/Tcl-Tk source, so the empty result is a structural certainty, not a quality signal.

**Visual overlays:** None available for this run (see platform note).

## Overall Impression

Underneath generic Tk chrome is careful engineering — the error messages alone are better than most shipped software. But the interface stopped at "it works": no keyboard path exists, the window's stated minimum size can't fit its own content, and there's a real bug where the app claims to have written a file it never wrote.

## What's Working

1. Error messages are specific and actionable (exact file + likely cause + next step), not generic.
2. The dual OCR-zoom + output-effect preview with yellow bounding boxes and click-to-zoom is a real, task-specific safety mechanism.
3. Safe-by-default file handling — output defaults to a new `_replaced` file; overwriting the source requires explicit path match + confirm + automatic backup.

## Priority Issues

**[P0] The app reports "written successfully" on a run that wrote nothing.** *(Independently confirmed by both assessments via different methods — strongest signal in this report.)*
- Why it matters: when a docx has zero images in a recognized format and watermarking is enabled, `process_docx()` returns before ever calling `repack_docx()`, but `_execute_worker`'s guard only catches the "watermark also off" case — it falls through to a "处理完成，已写入" success dialog for a file that was never written.
- Fix: return an explicit `images_found` signal distinct from "zero matches," and branch the worker's messaging on that before claiming completion.
- Suggested command: `/impeccable harden`

**[P1] No cancel for a running batch or the Tesseract installer download.**
- Why it matters: `_execute_worker` runs on a daemon thread with no cancellation flag; `_install_tesseract_worker`'s `proc.wait()` blocks until the installer window closes. Only recourse for a stall is killing the process.
- Fix: add a cancel button wired to a flag checked in the per-image loop and in `download_file`'s read loop.
- Suggested command: `/impeccable harden`

**[P1] The window's own stated minimum size can't fit the two preview panes it always shows.**
- Why it matters: `PREVIEW_MAX_SIZE=(420,320)` means the two side-by-side previews need 840px of width alone; `root.minsize(780, 680)` is 60px narrower than just the images, before padding/chrome (true deficit ~150-200px).
- Fix: raise `minsize` to fit (~1050×900), or wrap previews/log in a scrollable container.
- Suggested command: `/impeccable adapt`

**[P2] The three inline hint labels fail text contrast.**
- Why it matters: `foreground="#888"` against the Tk default `#f0f0f0` background computes to 3.11:1, below WCAG AA's 4.5:1 for normal text — including the label explaining overwrite/backup behavior right before a destructive action.
- Fix: darken to at least `#666` (≈4.7:1) or `#595959`.
- Suggested command: `/impeccable polish`

**[P2] Zero keyboard path anywhere, and primary vs. destructive actions look identical.**
- Why it matters: no `.bind()` calls exist anywhere in the file; separately, 预览 (safe) and 执行 (can overwrite the source) are plain buttons 8px apart with no visual distinction despite different blast radii.
- Fix: bind Enter to Preview, arrow keys to prev/next; give 执行 a warning-accent style or more separation.
- Suggested command: `/impeccable layout`

## Persona Red Flags

**Sam (Accessibility-dependent):**
- Click-to-zoom preview images bind only `<Button-1>` on a `ttk.Label`, outside the default tab order — a keyboard-only user cannot reach the OCR-verification zoom view at all.
- OCR match highlight is a pure-color yellow rectangle with only a tiny "#N" tag as a non-color cue.
- Tesseract-ready status flips via label `.configure()` with no assistive-tech announcement.

**Riley (Stress-tester):**
- The P0 bug is exactly the degenerate input Riley tries first.
- The OCR-upscale Spinbox range (1-15) only constrains the arrow buttons; typing 500 directly is unblocked, and `find_matches` would attempt a 500x resize per image with no size guard, timeout, or cancel path.
- `_on_close` calls `root.destroy()` without checking `self._busy`; closing mid-execute while a background thread still calls `root.after(0, ...)` is an unguarded race.

## Minor Observations

- Full-width Unicode spaces used for indentation in exactly one place instead of `padx`.
- Error-dialog titles drift across "提示"/"失败"/"错误" for the same severity class.
- Three empty-preview-state strings are inconsistent (one has an action hint, two don't).
- `prev_img_btn`/`next_img_btn` sit only 4px apart with no `padx` on the first button.
- `DEFAULT_OLD = "ABC"` pre-fills a real-looking value on first launch rather than an empty field.

## Questions to Consider

- Why does every launch lead with Tesseract infrastructure status instead of dropping the user back into their last document, ready to hit Preview?
- Would disallowing same-path output entirely remove an entire class of accidental data loss for near-zero workflow cost?
- Should OCR-match confidence have an aggregate review list instead of one-at-a-time preview, given the realistic large-document behavior is likely "check #1, trust the rest"?
