# Changelog

This list covers kroppy's additions since the fork of krop 0.7. Entries are in reverse chronological order, newest first, each tagged Feature or Fix.

## 2026-12-31

- **Fix:** Saving no longer turns some black-and-white pages into negatives. When a 1-bit image had to be saved as plain Flate (the jbig2 tool failed or was missing, and the CCITT encoder could not write a single strip, as happens on some systems), the fallback wrote black pixels as 1, which PDF shows as white. Those pages are now saved with the correct black and white. Also, when Save replaced an image whose source had a /Decode [1 0] entry, that entry stayed on the new image and inverted it; it is now removed, as it already was for other save paths.

- **Fix:** Hard Crop on Save uses less memory on 1200 dpi black-and-white scans. When cropping a CCITT image, kroppy now keeps the decoded pixels in their packed 1-bit form instead of expanding them to one byte per pixel. On a 22-page score whose pages are 9689x13786 pixels (134 megapixels each), peak memory for the hard-crop step fell from about 600 MB to about 260 MB, and the cropped images are byte-for-byte the same as before.

- **Feature:** The run log now records memory while kroppy is busy. During Save, Analyze all, color scan and Trim margins on all pages, a MEM line is written about every 5 seconds and at each save step. It shows the current activity, the main process memory, the worker processes' memory and their combined total, available system memory and swap used, plus the largest image decoded in that step. Nothing is written while kroppy is idle. If kroppy and its workers use more than about 40% of RAM, or available memory falls below 15%, a MEM WARN line is written and new parallel work runs one job at a time until memory recovers.

## 2026-12-30

- **Fix:** Moving between pages on large scans is responsive again. Finding where an image sits on a page no longer decodes the image, which took about half a second per lookup on a 145 MB file and now takes about 10-20 ms; the rectangles are the same, including images placed more than once, images inside Form XObjects, and rotated or cropped pages. Drawing a preview no longer scans pages from the start the slow way: rendering the preview for page 32 of that file went from about 12 s to about 0.2 s. Previews are now made only for the page on screen: queued previews for pages you have left are dropped, and a preview starts only after the page has been shown for a fifth of a second, so flipping quickly through pages does not pile up work. Previews already built stay cached, and Save still encodes every page's chosen target, including pages that were never previewed.

- **Fix:** The control command inspect no longer counts references back to parent objects, such as the main window, in a child object's size; it lists those back-references and marks them. It also reports correctly when the result limit leaves out children.

- **Fix:** The Analysis panel now clearly marks every page being analyzed, measured, or checked for color, with a bright teal row, dark teal border, and bold black text, including when the row is selected. Previously most pages ran their full analysis after a quick first pass and stayed light violet as if they were still queued, and the pale teal used elsewhere was hidden on selected rows. Queued pages remain light violet; an analyzed page still waiting for its color check says "waiting for colors".

- **Fix:** Opening the Analysis panel lists every page again, each marked "not analyzed" until Analyze all runs, or with its earlier results if analysis already ran. Since analysis became manual, page rows were only created when Analyze all started, so the panel opened blank. Opening the panel still does not start any analysis.

- **Feature:** Analyze all now also checks every page for colored vector fills and strokes, the check that Flatten to black uses. Pages already checked (shown pages, Scan colors, or trim) are not checked again, and the results are shared with the Flatten buttons. Stop and resume on Analyze all also stop and resume the color checks, and the run is not finished until they are done; a page counts toward the progress only once it is analyzed and its colors are checked. Whenever a page is shown in the main viewer, its colors are checked in the background shortly after it is drawn, on any tab. Fast paging checks only the page you stop on. Trim Margins on all pages (including copier-aware trim and the control-socket trim commands) checks every page it visits, reusing known results, and those checks are finished before the trim is reported finished; if the trim is cancelled, the pages checked so far are kept. The separate Scan colors button stays for a full-file scan with its own Stop and progress. If Keep white changes after Analyze all finished, Analyze all is enabled again and rechecks the colors without redoing the analysis; Scan colors can recheck them too.

- **Feature:** Analysis is faster. When the full page scan finds that 1-bit (1bpp or JBIG2) passes the error limit and is the smallest option, the heavier options (JPEG, grayscale JPEG, indexed color and RGB) are no longer measured for that image. They stay listed without values, and picking one, or choosing it as the target for all images, still measures it. The log gets one line per such image saying which options were skipped and why. The check for a near black-and-white image now runs once per image instead of once per option, and an unused color-statistics step was removed from the page scan. The chosen targets are unchanged.

- **Feature:** The control socket has read-only memory commands. `memory` reports the process RSS, peak RSS and swap, the memory of worker child processes, and the entry count, bytes held and budget of each image cache. `inspect [path] [limit]` browses the object tree from the main window and the module-level caches, listing children with their type, length and estimated deep size, largest first; paths step by attribute name or [key]. It never evaluates code or properties, handles cycles, counts shared numpy buffers once, and stops after a time limit so the window cannot hang. `help` lists the available commands.

- **Fix:** Packaged builds made from a shallow clone (as in CI, which checks out only the latest commit) now fetch the full history first, so the bundled changelog can list every commit made after CHANGELOG.md was last updated. If the fetch fails or takes too long, the build continues as before.

- **Feature:** The changelog in Help → View Changelog stays current on every build. It shows the entries written here, then any commits made after the last update of this file, grouped by date. When kroppy runs from a source checkout and there are uncommitted changes, an **Uncommitted changes** section at the top lists the changed files with their added and removed line counts, plus a description if one is given in the `KROPPY_CHANGELOG_NOTES` environment variable or a `CHANGELOG.local.md` file. Packaged builds include the combined changelog as it was when they were built, including any later commits that did not update this file.

- **Feature:** The color scan for Flatten to black now runs only when you ask for it. Opening a file no longer scans it. Opening the Advanced tab checks only the page on screen. A **Scan colors** button in the Vector colors group scans the whole file; while it runs, the button shows progress and turns into Stop, and clicking it stops the scan but keeps what it found. The next click continues from there. Flatten all pages turns on once the scan finds a page with color.

- **Fix:** Analysis uses much less memory. Cached images are kept compressed, the caches are limited to a fixed size (about 900 MB in total), and they are cleared when another file is opened. On four pages of a large color score, peak memory dropped from about 3.9 GB to about 1.6 GB.

- **Feature:** Analysis no longer starts on its own. Opening the Analysis window only shows results from earlier runs. **Analyze all** starts it; while it runs, the button fills up, shows "Stop N/M", and stops the analysis when clicked, keeping finished results. Clicking again continues where it stopped. In the page list, queued pages are tinted light violet and pages being analyzed are light teal.

- **Feature:** The Analysis window starts closed every time kroppy launches and whenever a new file is loaded. Loading another file stops any analysis in progress. Open it from View → Analysis.

## 2026-12-10

- **Fix:** Opening a large file no longer stalls. Saved crops are restored without rendering every page, and the crop check is skipped when no page is cropped.

- **Fix:** The Analysis panel stays responsive on large files. Whole-tree refreshes are throttled, and rows are added in batches.

- **Feature:** Pages were checked for colored vector text, lines, and shapes in the background after a file opened, with progress and a cancel button in the status bar, so Flatten to black could tell which pages had color. (Later changed to run only on request.)

## 2026-12-03

- **Fix:** The Log panel now scrolls to the newest line and follows new entries whenever it is shown, including View → Log, the shortcut, and a dock restored at startup. The earlier pass often ran while the scrollbar still had no range, then a later range update left the view at the top and turned follow off. It now also scrolls when the scrollbar range is set, and after the dock is laid out.

- **Fix:** Delete matches now removes only the selected characters, by rewriting the PDF text operators (Tj/TJ), instead of using a redaction box. A redaction box also deleted any other glyph whose font bounding box overlapped the selection, which could take a line of text or music below the match. The rest of the line stays in place. The same change is in pdf-regex-strip. Find logs each selection box and the text operator that produced it; Delete logs the operator, the removed and kept text, and the box.

- **Fix:** A successful Save now records the output file name and its full absolute path in the run log, and in the Log panel, for example: SAVE done name="X.pdf" path="/Users/nick/Downloads/X.pdf".

## 2026-12-02

- **Fix:** The Log panel now starts scrolled to the newest line, and in follow mode, whenever it is shown: at startup if it was left open, when you choose View → Log, after a filter change or Clear view, and when the dock is hidden and then shown again (including lines that arrived while it was hidden).

- **Fix:** Delete matches now removes the selected text from the preview right away, not only later at Save. The red frames clear, the results area shows "Deleted X matches on Y pages", and Find after a delete reports 0 for those matches. Save writes the already-redacted pages once. The source file is never changed. Logs a REGEX delete line with scope, pages, count, and time.

- **Feature:** A Log panel, toggled from the View menu (Ctrl+Shift+L), shows the run log as it is written. The view follows new lines while you are at the bottom, and pauses if you scroll up until you return to the bottom. A filter, a Clear view button (which does not delete the log file), and Copy are included. The last 5,000 lines are kept. Whether the panel is open is saved with the other window settings.

- **Fix:** Cleanup no longer runs automatically when you set an image to 1-bit (JBIG2 or CCITT) or when you Save. Setting a 1-bit target only converts the image. Cleanup runs only from the Clean up this page and Clean up all pages buttons. A cleaned result is kept for the preview and for Save until you change that image's target, which drops it and notes this in the results area. The 1-bit encode cache no longer includes cleanup settings, so changing a target or a cleanup number is not slowed by a hidden cleanup pass.

- **Feature:** Flatten vector colors to black is now two action buttons, Flatten this page and Flatten all pages, with a Keep white option. Either button applies the change now, shows it in the preview, and keeps it so Save writes it. A results area lists per-page operator counts and a total. A button is greyed out, with a hint, when the page or document has no colored vector fills or strokes, or while a run is in progress. The source file is never changed. Logs a TOBLACK action line.

- **Feature:** A new Text group on the Advanced tab finds text by regular expression, then acts on the result in two steps. Find shows "X matches on Y pages" in a small results area and draws red frames around each match in the preview; the frames are an overlay only and are never saved, and changing or clearing the regex removes them. A checkbox chooses whole-line or match-only, and another ignores case. Delete matches stays greyed out, with a hint, until there is a selection; it removes the matched text for real (not a black box) in the preview right away, and Save writes it. The source file is never changed. Logs REGEX find and REGEX delete lines. The matching and redaction logic is a copy of pdf-regex-strip (desky-scan-tools, krop/regexstrip.py); changes in either copy must be applied to the other.

- **Feature:** A new Vector colors group has a Flatten vector colors to black option (keep white on by default), a copy of pdf-to-black (desky-scan-tools, krop/toblack.py): vector fill and stroke colors become DeviceGray black, white is kept, and images are left alone. It runs at Save, shows a summary line of what changed, and logs a TOBLACK line. While porting it, a bug was fixed in both copies: pages whose content stream list was an array produced a broken page after flattening.

- **Feature:** The Advanced Cleanup group has Clean up this page and Clean up all pages buttons, plus a results area for the last run. Each button runs the checked steps (despeckle, fill, then edges) on images that already have a 1-bit target (JBIG2 or CCITT), shows progress, installs the cleaned preview, and keeps it for Save. A button is disabled when it has nothing to do — no cleanup step is on, or there is no 1-bit image in scope — with a hint to set a 1-bit target first, for example Target for all images = 1bpp. It does not switch color or gray pages to 1-bit on its own.

- **Fix:** The Despeckle checkbox is now on its own full-width row, with a Speck size box on the row below, matching Fill solid holes and Straighten edges. Putting the checkbox in the form's label column squeezed it on macOS, where labels are right-aligned, so only a bare box showed next to the 4 px size box.

- **Fix:** Spin boxes and combo boxes on the Basic and Advanced tabs, including Cleanup, ignore the mouse wheel unless the control has been clicked or tabbed into. An unfocused wheel scrolls the settings panel instead of changing a value.

- **Fix:** The Despeckle checkbox and its size box on the Advanced Cleanup tab no longer overlap, so the first row is readable. Every Cleanup control and label has a tooltip that explains what it does, what raising or lowering a value does, the units (pixels at 600 dpi, scaled to the image), the default, and that cleanup applies only to 1-bit pages after the hard crop.

- **Feature:** 1-bit pages can be cleaned after the hard crop: despeckle, fill solid holes, and straighten edges. The fill and edge steps are a port of the pdf-fill-solid command (desky-scan-tools, commit 7ff95a3); changes in either copy must be applied to the other, and the parity test must stay passing. Controls are on the Advanced tab, with the same numeric defaults as that command (despeckle is off by default). Cleanup runs only for JBIG2 and CCITT targets, is included in the preview, is cached under the current settings (a change of settings starts a new encode), and is applied to the cropped bitmap on Save. Each page logs a CLEANUP line with pixels changed and the time taken.

- **Fix:** If the preview already on screen is the same page, image, and target, a crop tweak no longer reinstalls or repaints it, and the log gets one "already shown" line instead of a cache-hit line for every adjustment.

- **Fix:** After a hard crop, Save crops cached 1-bit encodings in parallel on the analysis worker count, then installs them in page order. The log records "cropped-bitmap reuse phase" with the worker count and wall time. A 16-page save that used to spend about 8 seconds on this step, one page after another, should now finish it in about 2 seconds on 4 cores.

- **Fix:** The analysis process pool now opens the PDF in each worker, and keeps it open, before the first page scan. Earlier warmup only imported the analyze module, so the first four quick scans still each took about 4 seconds to import PyMuPDF and PikePDF and open the file; later pages were about 0.5 seconds. The run log records the warmup time.

- **Fix:** Every preview install, draw, skip, and cache hit is now written to the run log at info, with the page, xref, target, and time in milliseconds. Choosing a Target for all images still installs and draws the cached preview on the page on screen; that path is now logged too. Earlier, a ready preview was applied silently, so the log had no "preview" lines.

- **Fix:** After a hard crop, Save no longer throws away a cached 1-bit, gray, or indexed encoding and starts over from the original image. It crops the already-thresholded bitmap to the new box and only re-does the final JBIG2, CCITT, or Flate step. The log records "reused (cropped cached bitmap)" with the time per image. JPEG and other encodings that cannot be cropped this way are still re-encoded.

- **Feature:** The option to recover and view crop boxes when opening a kroppy-saved PDF is also on the Advanced tab, so it can be changed when the system file dialog is used. It is the same setting as the checkbox on kroppy's own Open dialog, and the two stay in sync.

- **Fix:** Choosing a Target for all images now applies that target on every page, including the page on screen, and installs its cached preview. If a measurement is over the error limit, the target is still applied when you picked it explicitly; the dropdown marks the row (for example "mae 35.0 > 4.0") and the log records "over limit" with the numbers. Recommended (per image) still skips an over-limit target. Page 1 of a color scan can have a much higher error than later grayscale pages; that is real, not a bad cache.

- **Fix:** A cached target preview is reused when you change a crop or go to another page. The encoding is only rebuilt if the chosen target or the source image actually changed. Earlier, each page turn and each bottom-edge skip started a new 3–9 second preview job and then threw it away, logged as "a newer pick replaced it". The log now says "cache hit, reused (no re-encode)" when the stream is reused, or "kept, not drawn: page no longer shown (stream cached)" / "target changed (stream cached)" when it is not drawn.

- **Fix:** The analysis process pool is started at startup so later page scans do not pay the cost of starting a worker. Opening the file now also opens the PDF in each worker.

## 2026-12-01

- **Feature:** Lazy analysis. Opening a file runs only the quick first pass on every page, including the page on screen; nothing is scanned in full or measured. Each image's Target dropdown lists every possible target (keep, rgb-24, JPEG qualities, indexed palettes, gray, 1-bit, JBIG2, and the rest) with a dash in place of size and error. Only keep, the image as it is now, shows numbers. Picking another target computes just that entry for that image (encode, size, error, preview) and fills in its row; nothing else is measured. **Analyze all** is the explicit way to scan and measure everything. **Target for all images** (other than Recommended) measures only that one target for each image on the worker pool, with a progress bar under the dropdown. Page-level recommendations stay blank until something is measured. Each on-demand measurement is logged with its page, image, target, worker and milliseconds.

- **Feature:** Save shows a progress window: cropping, hard cropping, then one step per image, e.g. "Encoded page 7 of 16 (jbig2) — 5 of 16 images done", then installing. The window stays responsive while images encode. It is skipped for `kroppy --go`.

- **Feature:** Save encodes images in parallel on as many threads as analysis workers, then installs them in page order. The log records the worker count, each image's start and end time, worker, and encode time, and the wall time of the encode phase. An image whose bytes are unchanged by the crop reuses the stream already encoded for its preview instead of encoding again; the log says "reused" or "re-encode".

- **Fix:** "failed preview … preview was not drawn" no longer appears while trimming. A preview that finishes after its page was left, or after a newer pick for that image, is kept and drawn when the page is shown again, and the log says why it was not drawn. A preview that fails to install for another reason is retried once.

- **Fix:** Errors during Save are no longer re-raised out of the Save action, which could abort the app on macOS.

- **Feature:** At the info log level, the run log records the analysis worker count, every page scan (first pass or full) and measurement start and finish with its worker and time, and the total analysis wall time.

- **Feature:** Save applies each image's chosen Analysis target after the hard crop, as a separate step. Hard crop still keeps the current encoding; then each non-keep target (1-bit JBIG2, JPEG quality 45, and the rest) is encoded from the cropped output and written into the saved file. A target that is still pending is encoded at save time instead of being skipped. Failures are logged and that image is left unchanged so the rest of the save can finish.

- **Feature:** The run log stays open through repeated saves of the same document. It ends only when the app closes or a different file is opened. Settings has an option to ask "Delete the run log?" at that point. Every save is logged in full: each image's page and xref, the filter, bit depth, and size before and after, the target used, encode time, skips, errors, and the final file size.

- **Fix:** The Analysis dock widens itself so every table column fits at its derived minimum width, without a sideways scroll. The extra width is taken from the page view or, if needed, by growing the window, and is clamped to the available screen.

- **Fix:** A failed preview no longer leaves its page on the hourglass or keeps the final summary and blocker list stale. After every measurement and every failure, a fully scanned image gets its intended (smallest safe) target applied, the failed target stops reserving a worker, and the scheduler carries on with the other pages.

- **Feature:** The Analysis status line lists every page a worker is busy with, taken from the jobs actually running, for example "measuring p7, p8, p9 · first pass p10".

- **Fix:** The Analysis Page, Size, and Status columns never clip their text. Their minimum widths come from the longest text in each column, the font, and the tree's indent, so two- and three-digit page numbers, sizes, and status labels always show, and dragging a column narrower stops at that width.

- **Fix:** The left settings panel opens at the width of the Basic tab's labels, including the checkbox indicator, group-box frames, and the page and tab margins. Unused stacked-widget margins and a reserved scrollbar are not counted, so the panel is not wider than those labels. A saved splitter width below that floor is ignored. The panel can still be dragged narrower; checkbox and radio labels then wrap onto another line instead of clipping. Advanced labels, such as Re-detect margins, may wrap at the Basic startup width.

- **Fix:** Merge identical images no longer overlaps the Extra operations group title.

- **Fix:** Before the window is shown, kroppy reads the available geometry of the screen it will open on and shrinks or moves a saved size so the window fits on screen. The left settings pages scroll if the window is shorter than their content.

- **Feature:** The control socket layout command reports window and screen geometry, splitter sizes, the left panel's needed versus actual width, and each label's wrap, clip, and overlap state.

- **Fix:** After deferred candidate measurements finish, the recommended target is updated from the placeholder keep to the smallest safe option. wait_idle and the Analysis Status no longer stay stuck when the chosen target already moved on.

- **Fix:** When XDG_CONFIG_HOME is set, settings are stored as an ini file there on every platform, including macOS. Qt's native macOS backend would otherwise ignore that variable and keep using the user's real preferences.

- **Feature:** Analysis uses one worker per CPU core (override with KROPPY_WORKERS or the Analysis/Workers setting). Page scans run in a process pool; image measurements stay on threads in the app so they share the decoded-image cache and can run jpegtran and jbig2 at the same time. The page on screen still comes first; a core is reserved for it only while it still needs work. The verbose log tags each job with a worker id.

- **Fix:** The Analysis Label column can be resized again by dragging the separator between Label and Target. Leftover panel width now goes to Status, so a header refit no longer snaps Label back.

- **Feature:** Merge identical images now sits directly under Hard Crop on Save in the Basic settings tab, instead of on the toolbar. The saved setting and save-time behavior are unchanged.

- **Fix:** A scanned page's Analysis label and Target stay blank until that page has a full analysis. The cheap first pass no longer shows a color (or other) guess.

- **Feature:** A verbose analysis log records every job that is queued, started, finished, cancelled, or failed, plus timings, sizes, error values, and why the scheduler did or did not take a page. Turn it on with --log-level verbose, KROPPY_LOG_LEVEL=verbose, or Settings → Verbose analysis log.

- **Fix:** A full analysis of a page that is not on screen now queues that page's candidate measurements, so pages no longer sit at measuring with an empty work queue. A stale analysis generation also releases the page so it can be tried again. The document summary waits until every page is fully measured. External encoders (jpegtran, jbig2) are stopped if they hang for two minutes.

- **Fix:** After a finished analysis, Trim Margins on all pages (individual selections) no longer overwrites later pages with another page's results. Walking the pages no longer yanks the Analysis focus, and a late cheap first-pass result cannot replace a completed full page.

- **Fix:** A page's Analysis Status stays at first pass or measuring N/M until every image on that page has a full analysis, all candidate targets have been measured, and the smallest safe target (or a pick you made) is selected. Only then does it turn into a green done.
- **Fix:** The left Basic/Advanced/Help settings panel defaults to the width of its labels plus a small margin, and the splitter can be dragged narrower than a long checkbox or group title. A width you choose is still remembered the next time kroppy starts.
- **Feature:** The Analysis Target column header, page-row Target cells, and each image's target dropdown have tooltips that explain what is shown: the page-level label versus the storage format written on Save, that Recommended is the smallest safe choice, that keep leaves the original stream unchanged, and that orange means the choice is over the error limit.
- **Fix:** With Recommended (per image), each image's target dropdown shows that image's smallest safe encoding. After the cheap first pass, a full analysis (when you open the page's twistie, when the page is on screen, or in the background once idle) updates the dropdown unless you picked a target by hand.
- **Fix:** Converting a JPEG to gray no longer pipes the bytes through jpegtran's stdin/stdout, which some wrappers truncate, and a truncated or unreadable JPEG is skipped instead of failing the whole analysis.

- **Feature:** After the first Trim, the Trim Margins buttons and menu items say ReTrim, unless Re-detect margins is checked, in which case they stay Trim. Opening a new document restores Trim.
- **Fix:** 1bpp and JBIG2 of an already-near-binary scan are judged on mean error only, so antialiased scanner edges no longer paint the row orange when the mean is under the limit. Analysis also stops treating a candidate's maximum error as a hard gate, which had marked otherwise-fine gray-4 rows over the limit.
- **Feature:** The Analysis panel has a document-wide target under the mean-error row. Picking one applies it to every image; a target that is over the error limit or unavailable for an image falls back to that image's recommended target. Recommended (per image) still picks the smallest safe target for each image.

- **Feature:** In the Analysis panel, each image row uses the full panel width for its detail text, and the target dropdown opens at least as wide as its longest choice.
- **Feature:** View Changelog lists each change newest first, with Feature or Fix on the same line, instead of splitting features and fixes into separate sections.
- **Feature:** Each Analysis page row shows whether it is queued, being analyzed, or done, and the status updates as the scan runs. A page with no images is marked done.
- **Fix:** After you skip a region inward, Trim Margins with Re-detect off looks for ink only inside the current selection, so other edges can shrink without bringing back the skipped ink.
- **Feature:** The Qt Open dialog lists files newest-first and has a search box that narrows the list as you type. The native macOS Open dialog is unchanged.
- **Feature:** The Analysis panel says **No images on this page — nothing to reduce** on a vector or text-only page, and the document summary counts those pages.
- **Feature:** **View Changelog** is available from the Help menu, showing kroppy's features and fixes by date.
- **Fix:** When you reopen a cropped PDF, analysis and on-page previews use the full page you see, not the smaller cropped box.
- **Fix:** The control socket used by kroppyctl now stays on a short path, so it works on macOS where a long temporary path would fail.

## 2026-11-27

- **Feature:** On macOS, Open uses the native file dialog. Use `--qt-file-dialog` if you need the Qt dialog instead.

## 2026-11-12

- **Feature:** **Re-detect margins** searches the page again and then turns itself off. A trim can keep the page's original orientation.
- **Feature:** Changing Padding and trimming again reuses the last content box when Re-detect margins is off, instead of searching the page from scratch.
- **Fix:** The Padding field is read at the moment a trim or skip runs, so a change in the field is used immediately.
- **Fix:** Image-target previews stay honest: gray and indexed color look like the saved result, and a chosen target is encoded once and shown on the same area of the page.

## 2026-11-11

- **Feature:** A local control socket and the **kroppyctl** command can drive a running window.
- **Feature:** An Analysis panel recommends a smaller safe color mode and bit depth for each image. You can pick a storage target (keep, gray, palette, JBIG2, and similar) and preview it on the page. Chosen targets are written into the PDF when you save.
- **Fix:** Neutral transparency, ICC profiles, and spot ink are not counted as color when recommending a target.
- **Feature:** A run log can be written beside the PDF. A clean log is deleted when the session ends.
- **Feature:** jbig2, jbig2dec, and jpegtran are bundled with the app.
- **Feature:** The application is now called **kroppy**.
- **Fix:** The CropBox is kept inside the MediaBox.
- **Feature:** **Hard Crop on Save** physically cuts embedded images to the visible box.

## 2026-11-05

- **Fix:** Cropped PDFs keep their document outline and page labels.

## 2026-11-04

- **Fix:** Images shared by several pages stay shared after a crop, instead of being duplicated.
- **Feature:** A **Min gap** setting treats short white runs as part of the region. Each moved edge backs off by the current Padding value.
- **Feature:** Right-click **Skip next region inward** on one edge or all four, for this page, from this page to the end, or all pages, with undo.

## 2026-11-03

- **Fix:** `--go` now crops and exits instead of hanging.
- **Fix:** Saving on Windows no longer fails with a permission error from an already-open file.
- **Fix:** Reopening a file in the same window no longer duplicates selections.
- **Fix:** Copier trim lines up more closely with earlier crop results on the right and bottom edges.
- **Fix:** The page context menu works with PyQt6.
- **Feature:** Open and Save dialogs accept `.PDF` as well as `.pdf`, and include an All Files filter.
- **Feature:** Opening an already-cropped PDF shows the full page with your crops as editable selections (this is on by default; `--no-recover-crops` turns it off). The original page size is kept so this works later.
- **Fix:** The MediaBox is cropped too, so tools that ignore CropBox still see the trimmed page.
- **Feature:** A live activity log can be written with `--log` (or the Settings menu).
- **Feature:** **Copier-aware trim** skips the scanner's black edge and the white gap after it, with a Dust filter.
- **Feature:** **Trim Margins on all pages** is available in individual-page mode, so each page gets its own crop.
