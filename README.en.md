# RenameTime — Add a date prefix from the Windows context menu

[简体中文](README.md) | **English** | [日本語](README.ja.md) | [Русский](README.ru.md)

Rename any file or folder to "date + original name" with one right-click:

```
report.pdf (created 2015-10-10)  →  20151010 report.pdf
```

Select one or more files/folders in Explorer, right-click → **Add date prefix**.
Files and folders can be mixed, and a multi-selection is handled as a single batch.

## Download

Grab it from **[Releases](../../releases)** (Windows 10/11, no Python needed).
Unzip `RenameTime.zip`, then double-click `install.bat` once (or run `RenameTime.exe --register`)
to register the context menu; double-click `uninstall.bat` to remove it and stop the hotkey background.

| File | Size | Notes |
|---|---|---|
| `RenameTime.zip` | 12.8 MB | **The only package.** Unpacks to a `RenameTime` folder (`RenameTime.exe`, `_internal`, `relay.vbs`, `install.bat`, `uninstall.bat`). **Keep the whole folder together** — copying only the exe will not work |

> There is only one form of the program: unzip and run, no installer, loaded directly from the
> folder (no self-extraction on launch). Multi-selection is relayed by `relay.vbs` so the main
> app always runs as a single process.

## What's new in v1.6 — tray icon in the notification area

Once the global hotkey is enabled, the background process now shows a small icon in the notification area (bottom right) for day-to-day management (pure ctypes, still no GUI library loaded):

| Action | Result |
|---|---|
| Left-click the icon | Opens the settings window |
| Right-click → Open settings… | Opens the settings window |
| Right-click → Enable hotkey (checkable) | Pauses/resumes hotkey registration; unticking only pauses the hotkey, keeps the tray icon, and turns auto-start off |
| Right-click → Start with Windows (checkable) | Toggles auto-start independently |
| Right-click → Hotkey: Ctrl+Alt+D | Shows the current hotkey |
| Right-click → Quit background | Stops the background process and removes auto-start (same as the background part of `uninstall.bat`) |

- If the icon is hidden in the taskbar's "Show hidden icons (∧)" overflow, drag it onto the taskbar to keep it visible.
- Memory is essentially unchanged: ~1.9 MB working set idle, ~15.8 MB private, 4 threads, 0% CPU.
- When paused from the tray, the Hotkey tab shows "running (hotkey paused from tray)"; tick and save there to resume.
- New `tray.py` (pure ctypes hidden window + `Shell_NotifyIconW` + popup menu, re-adds the icon after Explorer restarts); `test_hotkey.py` grew to 82 assertions; all 218 test assertions pass.

## What's new in v1.5 — global hotkey (background resident, default Ctrl+Alt+D)

No need to open the context menu any more: a tiny background process stays ready and does the job on a single key press.

| Situation | Pressing `Ctrl+Alt+D` |
|---|---|
| Files/folders selected in Explorer | Adds the date and renames immediately using the current settings (same rules as the context menu, silent, no window; undoable on the Undo tab) |
| Typing in any other program | Inserts today's date at the cursor (formatted by "Date format", without time; also works in Explorer's address bar and rename box) |

- Open Settings → **Hotkey** tab, tick the checkbox and save. Click the hotkey box and press a new combination to change it (must include Ctrl or Alt); Reset returns to `Ctrl+Alt+D`.
- Enabling registers auto-start for the current user (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`). Untick and save, or run `uninstall.bat` (removes the context menu and stops the background process) to turn it off.
- **Tiny**: the background process never loads the GUI library, runs a single thread and uses 0% CPU when idle; measured on the packaged build: ~0.5 s to start, ~1.7 MB working set idle (~6 MB after one trigger, ~16 MB private).
- If the combination is taken by another program, saving reports it and asks for another one; windows running as administrator (elevated) may not receive simulated keystrokes.
- Command line: `RenameTime.exe --hotkey-start` / `--hotkey-stop` / `--hotkey-status`.
- New `test_hotkey.py` (82 assertions as of v1.6, including a real keypress → Chinese date typed into a text box, tray creation/click, and tray menu pause/resume/quit logic); all 218 test assertions pass.

## v1.4.1 fix: occasional missed rename on rapid consecutive right-clicks, plus faster startup

- **Missed rename fixed**: at the moment the previous batch released `relay.lock`, a new batch's relay could think the main app was still running, skip launching a new process, and leave its path in the queue forever (right-click appears to do nothing or hangs). The main process now releases `relay.lock` before its final queue sweep; a new relay that arrives during the old process's teardown waits for `batch.lock` and takes over. The relay also writes to a `.part-` temp file and renames it, so a half-written path can never be read.
- **Faster startup**: wxPython is now loaded only when a window is actually needed; plain right-click renaming never loads it. Single-file rename now takes ~1.0-1.4 s; consecutive batches had zero missed files.

## What's new in v1.4 — no unpacking, and no process per file

Both root causes of the slowness are gone:

| Problem | Before | v1.4 |
|---|---|---|
| Single-file exe unpacks 31 MB on every launch | ~1.9 s startup | Loads directly: ~0.4 s |
| N selected files → N full program processes | 20 files in 16.4 s | **One main process**: 20 files in 3.4 s |

**How**: the context menu is registered to a tiny relay script `relay.vbs` (~50 ms — it just
writes its path into `%APPDATA%\RenameTime\queue\` and wakes the main app). Explorer still calls
it once per selected item, but those are instant scripts; the real `RenameTime.exe --drain`
runs as a single process, waits for the queue to settle, then processes every path in one go.
The existing queue locks and fault tolerance remain as a safety net.

Measured with the real context-menu verb (ShellExecuteW), zero missed files:

| Selected files | v1.3 | v1.4 |
|---|---|---|
| 1 | 2.8 s | **1.4 s** |
| 5 | 5.3 s | **1.3 s** |
| 20 | 16.4 s | **3.4 s** |
| 40 | ~30 s | **6.6 s** |

> Renaming itself is still 1 ms per file; the rest is process startup and waiting for the
> relays to deliver their paths. New `test_relay.py` (17 assertions) verifies "12 files at
> once → only one main process"; all 143 test assertions pass.

## v1.3.1 fix — UnicodeDecodeError after multi-select rename

**Symptom**: after right-clicking a few dozen files at once, every later right-click showed
`UnicodeDecodeError: 'utf-8' codec can't decode byte 0x9a in position 419` and the app was unusable.

**Cause**: with a multi-selection, Explorer starts one process per file, and about 40 processes
appended their paths to the same queue file `batch_queue.txt` at once. On Windows, text-mode
append is really "seek to end, then write" and is not atomic, so two processes overwrite each
other — cutting a Chinese character in half and leaving invalid UTF-8. The old reader decoded the
whole file strictly, so one bad line crashed the batch; since the crash happened before stale
queue cleanup, the corrupted queue stayed in `%APPDATA%\RenameTime\` and every later run failed
at the same line.

**Fix**:
1. Added a dedicated mutex `batch_queue.lock` around queue append/take (auto-cleared if the
   holder dies), so concurrent writes can no longer overwrite each other;
2. Queue reading is now line-by-line tolerant: bad lines are dropped, valid paths still processed;
3. Added `test_queue.py` (18 assertions: bad-line tolerance, 25 processes × 3 rounds, stale-lock
   recovery, stale-queue cleanup).

## What's new in v1.3 — 15 MB down to 12 MB

PyInstaller bundles libraries this program never uses. After verifying each is unreferenced in the source, they are now excluded:

| Excluded module | Space saved | Why it was unused |
|---|---|---|
| `hashlib` / `_hashlib` | **7.6 MB** (`libcrypto-3-x64.dll`) | The program is offline; it does no cryptography |
| `wx.html` | **1.3 MB** | The v1.0 HTML preview feature was dropped; zero references remain |
| `email` | 20 modules | Pulled in transitively by `importlib.metadata`; this project ships its own i18n dictionary |
| `gettext` / `tarfile` / `lzma` / `bz2` | ~0.3 MB | No `.tar`/`.xz`/`.bz2` reading, and i18n does not use gettext |

Result: single-file exe **14.5 MB → 11.7 MB (-19%)**, folder build **40.3 MB → 31.0 MB (-23%)**, with no functional change (all 101 tests pass).

> Of what remains, roughly 7 MB is wxWidgets and 6 MB is the Python interpreter — framework internals that cannot be trimmed further.

> Since v1.2 the zip build is recommended: the single-file exe unpacks its dependencies to a
> temp folder on every start, which costs about 1.5 extra seconds. The folder build loads
> directly and starts far quicker. Both builds are functionally identical.

## What's new in v1.2 — 16.8 s down to 1.6 s

**Renaming itself has always taken about 1 millisecond.** `os.rename` only edits the directory
entry; it neither reads nor writes file contents, so even a 300 MB file renames in 0.8 ms.
All the time went into startup overhead:

| Stage | Cost |
|---|---|
| The actual rename | **1 ms** |
| exe unpacking itself on launch (every single time) | ~1500 ms |
| Batch aggregation wait (a flaw in the old logic) | ~15000 ms |

Three fixes:

1. **The aggregation wait idled for the full 15 seconds** (the main culprit). The old logic
   declared a batch finished when the queue had been quiet for 1 second. But a PyInstaller
   onefile exe needs ~1.5 s to unpack, so process starts are staggered: the first process had
   already delivered its path and exited while the others had not even been created yet. That
   looked like "batch over", so it idled until the 15 s cap. The condition is now **both**
   "queue quiet for 0.35 s" **and** "no other process is still starting".
2. **Switched to an onedir build** (the optional zip). onefile unpacks its whole runtime to a
   temp directory on every launch (~1.5 s); onedir loads directly (~350 ms).
3. **Fixed three races that could silently skip files** (occasionally a selected file was never
   renamed):
   - taking the queue changed from "read then delete" to an **atomic rename**, so a path arriving
     during deletion is no longer wiped away with it;
   - the leader now **holds the batch lock for its whole run**. Releasing it early let late
     arrivals become followers and exit, leaving their path in the queue forever;
   - the PID written into the lock file was never read. If the leader was killed, the lock
     lingered for 30 s during which every process only delivered and none executed. It is now
     checked for a live owner and taken over immediately.

Measured end to end (right click to renamed, 12 benchmark runs, **zero skipped files**):

| Files selected | v1.0 | v1.2 |
|---|---|---|
| 1 | 16.8 s | **1.6 s** |
| 5 | 16.9 s | **1.6 s** |
| 20 | 17.4 s | **2.5 s** |
| 50 | 17.5 s | **4.9 s** |

## What's new in v1.1

| Feature | Description |
|---|---|
| 🌐 **Multi-language UI** | Built-in **English / 简体中文 / 日本語 / Русский**. Switch it from the "Interface language" box at the top of the settings window — the whole UI updates immediately. The context menu text itself needs one extra click of "Register to context menu". |
| 🧹 **Clear all history** | A new "Clear all history" button on the Undo tab wipes every recorded batch (with a confirmation dialog that tells you how many batches will be removed). |
| 🔕 **Don't record history** | A new "Keep rename history (needed for undo)" checkbox. Untick it and renaming no longer writes any history (only `launch.log`), which also means you can no longer undo. Takes effect immediately — no need to press Save. |
| 🌐 **Multi-language README** | This document exists in four languages — use the switcher at the top. |

> v1.1 adds a `language` field to the config file. `verb_text` (the menu caption) now
> follows the UI language automatically when left empty.

## ⚠️ Known issues

### HTML files: the context menu misbehaves, currently unusable

Using the context menu on a `.html` file may pop up the browser's "Do you want to open
this file?" security prompt instead of renaming it. **The file is not renamed, HTML files
are currently unusable.**

| Item | Details |
|---|---|
| Symptom | A browser dialog appears instead of the rename happening |
| Scope | `.html` (`.htm` may be affected too); other file types and folders work fine |
| Current status | In the project's automated tests HTML files (including ones carrying the "from the Internet" `Zone.Identifier` mark) rename correctly; the problem still reproduces in real Explorer, so **the root cause is not fully identified and it is treated as an open bug** |
| Workarounds | ① Turn on "Show a result window after running" so you can at least see whether the program was called; ② Turn off "Run immediately" and use the preview/confirm mode; ③ Drag the HTML file onto the `RenameTime.exe` icon |

When reproducing, please attach `%APPDATA%\RenameTime\launch.log` — the program logs the
arguments it received on every invocation.

---

## 1. Installation (30 seconds)

1. Unzip `RenameTime.zip` to any fixed location (e.g. `D:\Tools\RenameTime\`);
2. Double-click `install.bat` in the folder (same as running `RenameTime.exe --register`);
3. Done. The entry now appears when you right-click a file or folder.

You can also double-click `RenameTime.exe`, open the **Context menu** tab and click
**Register to context menu**.

For the **global hotkey**: open Settings → **Hotkey** tab, tick "Enable global hotkey" and save (default `Ctrl+Alt+D`, customizable; starts with Windows).

> Registration writes to the per-user registry (`HKCU\Software\Classes`) — **no administrator
> rights needed**. To uninstall, double-click `uninstall.bat` (removes the context menu, stops the
> hotkey background process and its auto-start), or click "Remove from context menu" in the settings,
> then delete the whole `RenameTime` folder. Re-register after moving the folder (the registry stores the
> absolute path of `relay.vbs`).

## 2. Options

### Basic

| Option | Description |
|---|---|
| Interface language | 简体中文 / English / 日本語 / Русский — the entire UI is rebuilt instantly |
| Date source | Created / Modified / Accessed date |
| Date format | 8 built-in presets, or type your own strftime codes |
| Include time | No / Hour:minute (1430) / Hour:minute:second (14-30-05), with a configurable date-time separator |
| Separator | Between the date and the original name: space, `_`, `-`, `.` or nothing |
| Position | Date **before** the name (prefix) or **after** it (suffix, before the extension) |
| Run immediately | Rename straight away on right-click; untick to get a preview window first |
| Show result window | Show a per-item result window after running (with one-click undo) |

### Advanced

| Option | Description |
|---|---|
| Existing date prefix | **Skip** (default, prevents `20151010 20151010 report.pdf`) / Replace the old date / Add another one anyway |
| Name conflict | Auto-add `(1)`, `(2)`… when the target exists, or skip |
| Scope | Files and folders / files only / folders only |
| Recursive | When right-clicking a folder, process everything inside it too |
| Hidden files | Whether to process hidden/system files (skipped by default) |
| Sequence | Append `_001`, `_002`… after the date (digits and separator configurable) |
| Excluded extensions | e.g. `.lnk, .tmp` — matching files are left alone |

### Global hotkey (new in v1.5)
On the **Hotkey** tab:

- Tick "Enable global hotkey" and save; a background process starts and auto-start with Windows is registered.
- Click the hotkey box and press the combination you want (must include Ctrl or Alt, e.g. `Ctrl+Alt+D`); Reset returns to the default.
- What it does: with files/folders selected in Explorer, silently renames them using the current settings (no result window, but recorded in undo history); while typing in any other program, inserts today's date at the cursor (using the date format above, without time).
- The page shows whether the background process is running (with PID) and whether auto-start is on; if the combination is taken, saving asks you to choose another.
- The background process never loads the GUI library and uses 0% CPU when idle; windows running as administrator may not receive simulated keystrokes.

### Interface language (new in v1.1)

The "Interface language" box at the top of the settings window offers
**简体中文 / English / 日本語 / Русский**:

- the entire UI (tabs, buttons, tooltips, error messages, the preview and result windows,
  and even the sample file names shown in the date-format presets) is rebuilt instantly;
- the choice is written to the config file (`language`) immediately and kept across restarts;
- **the context menu caption needs one extra "Register to context menu" click**, because it
  lives in the registry rather than being read live;
- on first run the language is guessed from the system locale (`LANG` / `locale`),
  falling back to Simplified Chinese.

### Context menu

- Customise the menu caption (**leave it empty to follow the UI language**);
- Optionally also register on the empty space inside a folder (applies to the folder itself);
- Re-register after changing the caption or the options, and after moving the program.

### Undo (enhanced in v1.1)

- Every batch is recorded automatically (the most recent 50 batches are kept);
- Restore a whole batch from the Undo tab or the result window — names are changed back in
  reverse order;
- Items whose original name is already taken are skipped and reported;
- **Clear all history** — wipes every batch, after asking for confirmation and telling you
  how many batches will go;
- **Keep rename history (needed for undo)** — untick it and renaming stops writing history
  immediately (so undo becomes unavailable); the buttons grey out when there is nothing to
  undo, and a hint under the checkbox tells you the current state.

## 3. Common formats

| Desired result | Setting |
|---|---|
| `20151010 report.pdf` | `%Y%m%d` + space |
| `2015-10-10 report.pdf` | `%Y-%m-%d` |
| `2015_10_10 report.pdf` | `%Y_%m_%d` + `_` |
| `20151010_1430 report.pdf` | `%Y%m%d` + hour:minute |
| `2015-10-10 14-30-05 report.pdf` | `%Y-%m-%d` + hour:minute:second |

Useful strftime codes: `%Y` year (4 digits), `%y` year (2 digits), `%m` month, `%d` day,
`%H` hour, `%M` minute, `%S` second, `%j` day of year. Literal text (including Chinese
年月日) can be typed in as-is.

## 4. Command line

```bat
RenameTime.exe                  open the settings window
install.bat                     register the context menu (same as RenameTime.exe --register)
uninstall.bat                   remove the context menu and stop the hotkey background (= --unregister + --hotkey-stop)
RenameTime.exe --register       register the context menu
RenameTime.exe --unregister     remove the context menu
RenameTime.exe --status         show the registration status
RenameTime.exe --undo           undo the most recent batch
RenameTime.exe --hotkey-start   enable the global hotkey background (and auto-start with Windows)
RenameTime.exe --hotkey-stop    stop the hotkey background and remove auto-start
RenameTime.exe --hotkey-status  show the hotkey background status
rem internal:
RenameTime.exe --run FILE...    run one batch directly (CLI / drag-and-drop testing)
RenameTime.exe --drain          collect the relay.vbs queue and run (what the context menu uses)
RenameTime.exe --hotkey         run the global hotkey listener in the background (used by auto-start)
```

Dropping files/folders onto `RenameTime.exe` opens the preview window.

## 5. FAQ

**Q: The language switched but the context menu still shows the old caption.**
A: The caption lives in the registry and is not refreshed live. Go to the "Context menu" tab
and click "Register to context menu" once more.

**Q: Can I pin the menu caption to one language regardless of the UI language?**
A: Yes — type your own text into "Menu caption". Leaving it empty means "follow the UI language".

**Q: Nothing happens when I right-click / I can't see the menu.**
A: Launch the exe → "Context menu" → "Check registration status". If you moved the program,
register again. Every invocation is logged to `%APPDATA%\RenameTime\launch.log`, which shows
exactly what the system passed in and where it stopped — send that file if you need help.

**Q: If I select many files, will I get many windows? How can it be faster?**
A: No. Explorer's mechanism for legacy (static registry) context menu entries is to **call the
command once per selected item**, and the command line can only use `%1` — there is no static
menu syntax that passes the whole selection at once. So the command is registered to a tiny relay
script `relay.vbs`: each file only starts that ~50 ms script (writes one path file and exits),
while the real worker `RenameTime.exe --drain` starts **only once**, waits for all paths to
arrive and processes them in a single process, showing one result window.
Time therefore grows slowly with the selection (1 file ~1.4 s, 20 files ~3.4 s, 40 files ~6.6 s),
and renaming itself takes about 1 ms per file.

**Q: Why is the menu entry at the very top?**
A: To avoid confusion with the built-in "Open" entry (clicking that by mistake would open the
file in its default program — an HTML file would launch the browser). Our entry is pinned to
the top with `Position=Top`.

**Q: Do dates pile up if I right-click repeatedly?**
A: Not by default. Files whose name already starts with a date are skipped; to overwrite an old
date, choose "Replace existing date" under Advanced.

**Q: I made a mistake.**
A: Click "Undo this batch" in the result window, or pick the batch on the Undo tab.

**Q: The file is in use / being edited.**
A: The rename fails for that item and the result window lists it with the reason; other files
are unaffected.

**Q: Very long paths (over 260 characters).**
A: The program calls the `\\?\` long-path API internally, so those work fine.

## 6. Files

| File | Description |
|---|---|
| `rename_time.py` | Full source (Python + wxPython) |
| `hotkey.py` | Global hotkey low-level module (pure ctypes: RegisterHotKey, Explorer selection via Shell.Application, SendInput text, background message loop; no wx) |
| `tray.py` | Tray icon module (pure ctypes: hidden window, `Shell_NotifyIconW`, right-click popup menu, re-adds after taskbar restart) |
| `i18n.py` | i18n string tables (146 entries × 4 languages) |
| `relay.vbs` | Context-menu relay script (shipped next to the exe; per-item lightweight script, one main process) |
| `install.bat` | One-click context-menu registration (included in the zip) |
| `uninstall.bat` | One-click context-menu removal and stop the hotkey background (included in the zip) |
| `RenameTime/` | Prebuilt program folder (see [Releases](../../releases)): `RenameTime.exe` + `_internal` + `relay.vbs` + `install.bat` + `uninstall.bat` |
| `test_i18n.py` | i18n module self-test (key alignment, placeholders, fallback — 19 assertions) |
| `test_engine.py` | Rename engine self-test (26 assertions) |
| `test_queue.py` | Batch queue regression test (bad-line tolerance, concurrent append, stale lock recovery — 18 assertions) |
| `test_relay.py` | relay.vbs + `--drain` end-to-end test (12 files at once → one main process, etc. — 17 assertions) |
| `test_hotkey.py` | Global hotkey & tray tests (parsing, daemon lifecycle, real keypress typing a date, rename logic, settings page, CLI, tray create/click/menu pause-resume — 82 assertions) |
| `cli_smoke_test.py` | End-to-end exe command-line test (9 assertions) |
| `shellexec_probe.py` | Real context-menu invocation check via ShellExecuteW + multi-process merging (7 assertions) |
| `gui_smoke_test.py` | GUI smoke test (four languages, live language switch, undo page — 39 assertions) |
| `exe_gui_test.py` | Built exe four-language window check (8 assertions) |
| `make_icon.py` | Icon generator |
| `app_icon.ico` | Program icon |

Running from source (Python 3.8+ and wxPython required):

```bat
pip install wxPython
python rename_time.py            :: settings window
python rename_time.py --register :: register the context menu (points to pythonw + script)
```

Building the exe yourself (`pip install pyinstaller`, produces the ready-to-run `RenameTime` folder):

```bat
python make_icon.py
python -m PyInstaller --onedir --windowed --name RenameTime --icon app_icon.ico ^
    --distpath build\dist --workpath build\onedir --specpath build ^
    --exclude-module hashlib --exclude-module _hashlib --exclude-module _ssl ^
    --exclude-module ssl --exclude-module wx.html --exclude-module email ^
    --exclude-module tarfile rename_time.py
copy relay.vbs install.bat uninstall.bat build\dist\RenameTime\
```

> You can also build with `RenameTime.spec` (onedir config), then copy `relay.vbs`,
> `install.bat` and `uninstall.bat` into the output folder. Never exclude `gettext` (argparse imports it on
> Python 3.13; the app crashes on launch without it). `i18n.py` is picked up automatically by
> PyInstaller as a dependency.

Running all tests:

```bat
python test_i18n.py
python test_engine.py
python test_queue.py
python test_hotkey.py        :: requires wxPython (starts the hotkey background and sends a real keypress)
python gui_smoke_test.py     :: requires wxPython
python cli_smoke_test.py     :: requires the built exe
python test_relay.py         :: requires the built exe + relay.vbs
python shellexec_probe.py    :: requires the context menu to be registered
```

Settings and undo history live in `%APPDATA%\RenameTime\`
(config.json / history.json / launch.log / rename_time.log).