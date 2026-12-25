# VNRename

Renames visual novel folders to one consistent format, using data from
[VNDB](https://vndb.org):

```
[Producer][YYMMDD][L5] Title {Flags} (Tags)

[040428] [Key] CLANNAD (iso+mds)   ->   [Key][040428][L5] Clannad
```

There are two programs, which share the same naming, search, rename and undo code:

- `main_GUI.py`: a window with covers, step by step from left to right
- `main_CLI.py`: the same in a terminal

Both plan first and rename last: nothing changes until you confirm the full list.
They also share one history, so either can undo what the other did.

## Install and run

You need Python 3.10 or newer and an internet connection (`api.vndb.org`, and
`t.vndb.org` for covers in the graphical version).
No VNDB account or key is needed.

**Windows** (PowerShell, in the project folder)

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main_GUI.py
.venv\Scripts\python main_CLI.py
```

**Linux and macOS**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python main_GUI.py
.venv/bin/python main_CLI.py
```

The last two lines start the graphical and the terminal version; use either.
Nothing needs to be built to run it this way. If you only want the terminal version, install the much
smaller `requirements-cli.txt` instead.

On Windows, use Windows Terminal for the best look of the terminal version. For
Japanese titles, the terminal font must contain Japanese characters. On Linux,
the graphical version may need system packages; on Ubuntu:
`sudo apt install libegl1 libxkbcommon0 libxcb-cursor0`.

### Build the .exe files

`VNRename.exe` is the graphical version and `VNRename-CLI.exe` the terminal
version, each in a single file. They run on 64-bit Windows 10 and 11 without
Python. To build them on Windows, in the project folder:

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -r requirements-build.txt
.venv\Scripts\python -m PyInstaller --noconfirm packaging\VNRename.spec
```

Both files end up in `dist`. PyInstaller builds for the system it runs on, so
this has to be done on Windows. The version number comes from
`vnrename\__init__.py`.

The files are not signed. Windows SmartScreen may therefore say it protected your
PC: *More info*, then *Run anyway*. They unpack themselves to a temporary folder
at each start, so they need a moment longer than the scripts. The terminal
version takes the options listed below, for example
`VNRename-CLI.exe "D:\Visual Novels" --dry-run`.

PyQt6 is licensed under the GPL (version 3) unless you buy a commercial license.
If you give `VNRename.exe` to others, the GPL's terms apply to it, including access to
the source code.

## Using the graphical version

Choose the folder that *contains* your visual novel folders, then go from left
to right:

1. **Choose a folder.** The first one is chosen for you. A circle means not
   looked at yet, a filled tick means in the plan, a dash means skipped.
2. **Pick the visual novel.** VNDB is searched automatically, and a strong, clear
   match is picked for you. Otherwise pick one, or search for another title or a
   VNDB ID such as `v4`. *Details* helps to tell similar titles apart.
3. **Check the new name.** Change anything in the fields. The line below the
   release tells its language, platform, age rating and voices. The buttons add
   flags, and the genres below *Tags* add tags. Then use *Add to plan*
   (Ctrl+Enter). The next folder opens by itself.
4. **Review and rename.** Shows the whole plan. Uncheck what you want to leave
   out. Only the *Rename* button here changes anything.

*History and undo* brings old names back, the newest session first. F5 reads the
library again. Right-click a folder to open it or copy its name.

**Details** shows rating, length, languages, platforms, genres, story, related
titles and screenshots. Text and pictures grow with the window. *Previous* and
*Next* (Alt+Left, Alt+Right) go through the search results, the arrow keys
through the pictures. Spoilers are left out.

**Pictures**: right-click any cover or screenshot to save it in full size, copy
it, or open it in the browser. A flagged picture can be shown once from there.

**Sizes and colors**: the *View* menu sets the text size, the cover size, and
light or dark colors. Ctrl and + or - changes the text size, Ctrl+0 resets both
sizes, and Ctrl with the mouse wheel over the results changes the cover size.

Under *Options* you can set:

- the order of the parts of a name, and which parts to leave out
- the VNDB ID as an extra part, such as `[VNDB-v4]`. It is off by default. A
  folder with an ID is found again without a search by title.
- original instead of romanized titles
- your own flag buttons
- whether pictures that VNDB flags as sexual or violent are blurred, hidden or shown
- whether each renamed folder gets a link to its VNDB page (`VN Shortcut.url`).
  This is off by default.

Your options are used by the graphical version only. The terminal version always
uses the standard format.

## Using the terminal version

Run it and enter the folder that *contains* your visual novel folders. For a
first try, use `--dry-run`.

| Command | What it does |
|---|---|
| `main_CLI.py` | Asks for the folder. Also offers `u` undo, `h` history, `q` quit. |
| `main_CLI.py "D:\Visual Novels"` | Starts with that folder. |
| `main_CLI.py "D:\Visual Novels" --dry-run` | Goes through everything but renames nothing. |
| `main_CLI.py --undo` | Brings back the names from before the last session. Repeat to go further back. |
| `main_CLI.py --history` | Lists the renames that can be undone. |

For each folder you:

1. **Pick the visual novel.** Results are ranked by how well title, date and
   producer match. `f` searches for another title or a VNDB ID such as `v4`.
   Enter picks the first result only if it is a strong and clear match;
   otherwise Enter skips the folder.
2. **Check the new name.** Enter adds it to the plan. `e` edits producer, date,
   title, flags and tags. `r` picks another release, which changes the date
   and producer. "Left out" lists text from the old name that the new one drops.

`s` skips a folder, `b` returns to the previous one, and `q` finishes early.
At the end you see the whole plan. **Only typing `yes` there renames anything.**

### Parts of the name

| Part | Meaning |
|---|---|
| `[Producer]` | Developer of the chosen release. With several, the one already in the folder name is preferred. |
| `[YYMMDD]` | Release date, or `Unknown` if VNDB has no full date |
| `[L1]` to `[L5]` | Length, from very short to very long. Omitted if unknown. |
| `{Flags}` | Anything you like. Flags already in the name are kept. |
| `{18+}` | Adult content. Set automatically only if it is certain, see below. |
| `{Uncensored}` | Without mosaics |
| `{EN}` / `{MTL}` | Playable in English / the translation is machine-made |
| `{ISO}` | Disc images or an installer, not ready to play. Never added automatically. |
| `{♫}` | A soundtrack was found in the folder name, release title or file names |
| `{★}` | A fandisc was found in the file names, or the old name said `+ Fandisc` |
| `(Romance)` | Your own tags. Kept if the folder already follows this format. |
| `[G1125261]` | Product number, only if the old name had one |

`18+`, `Uncensored`, `EN` and `MTL` are added automatically if the old name says so
in brackets, for example `[English]` or `(uncensored)`.

`18+` is only set automatically if there is no doubt:

- **The folder says so**: a note such as `(R18)` in its name, or an adult patch in
  the first three levels of the folder. The patch must have a clear name, such as
  `adult.xp3`, `adultsonly.xp3`, `MyGame_adult_patch.rpa` or a folder `MyGame_R18DLC`.
  Many patches are just called `patch.xp3` and can't be recognized.
- **VNDB says so**: every version for computers is 18+, or the folder's Getchu
  number belongs to an 18+ release.

If a title exists both ways, the flag stays off until you turn it on. A note such
as `[All Ages]` always keeps it off.

The other flags are never taken from VNDB, because it doesn't know which edition
is in your folder.

### Getchu numbers

Many Japanese releases are named like `[210625][1125261][SMEE] Title`. The second
number is the product number of the shop getchu.com. If VNDB knows it, the exact
release is found without comparing titles. A bare number of 5 to 7 digits counts
as a Getchu number only if the name also has a date in brackets.

The number is kept at the end of the new name as `[G1125261]`. It is never
added to a folder that had none. Under *Options* you can move this part or leave it
out. You can also search for `G1125261` yourself. Version 2.4.0 wrote
`[Getchu-1125261]`. Such folders are offered again, with the short form.

The release date is that of the first official, complete release in the original
language. If the old name contains the Getchu number or the date of another
release, that release is used instead.

## What protects your files

- The programs only ever rename a folder in place. They have no code that deletes,
  moves, copies or merges your folders. They write nothing inside them, except
  the VNDB link if you turn it on, which never replaces an existing file.
  Pictures are saved only where you choose to.
- Nothing changes before the final confirmation. Closing the program before that
  changes nothing.
- An existing file or folder is never overwritten. Every rename is checked when
  you plan it and again just before it happens.
- Characters that Windows forbids are replaced, so `Fate/stay night` becomes
  `Fate-stay night`.
- Every rename is recorded before it happens. If that is not possible, the
  folder is not renamed.
- System folders are refused. You get a warning if you choose your home folder
  or the inside of a game. Hidden, system and linked folders are not listed.

The history is stored in `%LOCALAPPDATA%\VNRename` on Windows and in
`~/.local/state/vnrename` elsewhere. Set `VNRENAME_STATE_DIR` to use another
folder. Deleting the history removes the ability to undo.

## Limitations

- Shortcuts, launchers and save files that contain the old path stop working
  after a rename. Undo fixes them again.
- The plan is kept in memory. Closing the program before the final confirmation
  discards your choices.
- Undo leaves an added `VN Shortcut.url` in the folder.
- The old flag `☆` (a fandisc exists, but is not included) is no longer used. It
  is left out when a folder gets a new name.
- Folders named by the graphical version before 2.0, such as
  `[Key] [040428] [L5] Clannad ♫`, are offered for renaming to the current
  format. Their flags and tags are kept.
- Undo is refused for a folder that was renamed or moved by something else.
- Text in parentheses or square brackets that belongs to a title is ignored
  when searching.
- On Linux and macOS, if another program creates an *empty* folder with the
  same name in the instant between the last check and the rename, the system
  replaces that empty folder. Folders with content are never replaced.

## How the code fits together

| File | Job |
|---|---|
| `main_GUI.py` | Starts the graphical version |
| `main_CLI.py` | The terminal version: which question comes next |
| `vnrename/naming.py` | Reads old names, detects flags, composes and checks new names |
| `vnrename/vndb.py` | Searches VNDB, ranks results, picks a release, loads the next folder ahead |
| `vnrename/facts.py` | Turns VNDB's codes, tags and markup into words |
| `vnrename/renamer.py` | Lists, renames, records and undoes. The only module that changes the disk. |
| `vnrename/ui.py` | Terminal: draws tables, panels and prompts |
| `vnrename/ui_text.py` | Wording shared by both versions |
| `vnrename/gui/window.py` | The main window and its four steps |
| `vnrename/gui/details.py` | The details window |
| `vnrename/gui/dialogs.py` | Review, history and options |
| `vnrename/gui/widgets.py`, `covers.py`, `style.py` | Building blocks, loading and showing covers, sizes and colors |
| `packaging/` | The recipe for the .exe files, and the script that draws its icon |
| `tests/` | Tests, with a local stand-in for VNDB |

Run the tests with `python -m unittest`. They use temporary folders only and
need no internet connection. The tests of the graphical version run without
opening a window, and are skipped if PyQt6 is not installed.
