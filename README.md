# testsuit

Toolbox for preparing and analysing test data: load measurement files (CSV, TDMS, MDF, Dewesoft DXD, UDBF, HDF5, InfluxDB, ClickHouse) into pandas, convert them to HDF5 or push them to a database, check results against YAML test runs, and package test inputs into datapacks.

## Installation

Python 3.10 or newer is required.

```bash
git clone https://github.com/laurentmldev/testsuit.git
cd testsuit
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
```

The plotly figures, the data file formats (InfluxDB, ClickHouse, TDMS, MDF) and the web UI (the `testsuit` command) come with
the default install. Optional features are installed as extras:

| Extra          | Adds                                                                 |
|----------------|----------------------------------------------------------------------|
| `dwdatareader` | DXD (Dewesoft) files                                                 |
| `sequencer`    | the test sequencer `tsq`/`tsqd` (the sequencer mode of the web UI)  |
| `test`         | what the test suite needs                                            |
| `dev`          | `test` plus build and lint tools                                     |

`plotly`, `file_formats`, `editor` and `jupyter` (the notebook GUIs, removed) still exist as empty extras, so older install commands keep working.

For example `pip install -e ".[sequencer,dwdatareader]"`.

The web UI is [the testsuit app](#the-testsuit-app): `testsuit`.

### Windows

For a Windows machine with no Python (or with another Python, or Anaconda, which it leaves alone), testsuit comes as
a **portable zip**. Windows 10 or later, 64-bit. There is nothing to install.

**What to download.** Two layers of one folder:

- the **app zip**, `testsuit-<version>-Windows-x86_64-app.zip` (about 4 MB): testsuit, its web UI and the launchers;
- the **libraries**, `testsuit-deps-<id1>-Windows-x86_64-part1-of-2.zip` and
  `testsuit-deps-<id2>-Windows-x86_64-part2-of-2.zip` (about 170 MB): its own Python and all the dependencies.
  - Two files, each under 115 MB, for the download limits of some companies.
  - Part 1 holds the data formats, part 2 the heavy libraries (scipy, matplotlib, plotly, boto3...).

Get them from the `portable` workflow: the three artifacts of a run. The library zips are attached to a release only
when their `<id>` differs from the previous one, on each `v*` tag or by hand from the Actions tab.

**Unzipping.**

1. If Windows warns about a downloaded zip: right-click it, *Properties*, *Unblock*.
2. Unzip the libraries (both parts), then the app zip, **in the same folder** (merge when Windows asks).
3. Recommended: unzip them **directly in `%APPDATA%`** (type it in the Explorer address bar; usually
   `C:\Users\<you>\AppData\Roaming`). Every zip holds the folder `testsuit\install`, so they give
   **`%APPDATA%\testsuit\install`**, the install folder.
   - It needs no administrator right.
   - It sits beside the logs (`testsuit.log`, `tsqd.log`) that testsuit keeps in `%APPDATA%\testsuit`.
   - The shortcut below can point to it.
   - Any other folder you can write to works as well (your Documents, not `C:\Program Files`): the install folder is
     then its `testsuit\install`, which may be moved anywhere.

Nothing is written outside that folder except the configuration below. So no administrator right is needed, and there
is no installer `.exe` for SmartScreen, Smart App Control, an antivirus or a company policy to block. Delete the folder
to remove it.

**Upgrading.** A new version of testsuit is the app zip alone:

- Delete the `app` folder and unzip the new one over it.
- Unzip it where the libraries were unzipped (`%APPDATA%` for the recommended folder): its files are under
  `testsuit\install` too. For a folder of an earlier version, which held no `testsuit\install`, copy the content of
  the zip's `testsuit\install` into it instead.
- Unzipping over the old `app` folder without deleting it also works, and keeps your `testsuit.toml`. The old files of
  modules that no longer exist just stay unused.
- Each part of the libraries has an `<id>` of its own, which changes only when what testsuit requires of that part
  does. A new boto3 or scipy is a new part 2 alone; part 2 also follows numpy and the Python, which its compiled
  libraries are built against.
- The app zip says which library parts it needs (`app\deps-needed.txt`). `testsuit.cmd` and `tsdata.cmd` (part 1 only)
  refuse to start when the folder lacks them, with a message naming the zips to unzip.

**Starting.** Run `testsuit.cmd`: it starts [the testsuit app](#the-testsuit-app) **in the background** and opens it in
the browser.

- Run with no argument (double-clicked, or from its shortcut), it starts the server as a process of its own with no
  console window (`testsuit --background`). Its own window closes once the server answers.
- Meanwhile that window shows how the start goes: the seconds so far, what it is loading, and how many Python modules,
  with a bar towards the count the portable build measured (then the one of your last start).
- The **first start from a new folder** (or after unzipping a new app zip) can take a minute: Python compiles its
  modules once and an antivirus scans each file it reads. The window says so; the next starts take a few seconds.
- Run again, it just opens a browser tab on the running one.
- With any argument (`testsuit.cmd --no-browser`, `--folder D`), it runs in its window instead, as before (Ctrl+C stops
  it).
- Stop it with **Stop testsuit…** on the Configuration tab, or `testsuit.cmd stop`.
- What the background server prints (an error at its start, a traceback) is in `testsuit-console.log`, beside
  `testsuit.log` in `%APPDATA%\testsuit`.

**Long paths.** Windows refuses a path of 260 characters or more unless long paths are enabled.

- exploit_runner copies the test runs and writes its results deep under its results folder, so a run under a deep
  folder can fail ("path not found", WinError 3). exploit_runner and `mxp` then say so, with the length of the path.
- Fix: enable long paths once, in a terminal run as administrator, then restart testsuit:
  `reg add HKLM\SYSTEM\CurrentControlSet\Control\FileSystem /v LongPathsEnabled /t REG_DWORD /d 1 /f`
- Or use a shorter results folder (`results` of the `[exploit]` section of `testsuit.toml`, such as `C:/xr`).

**Its configuration.** `testsuit.cmd` always reads the **`testsuit.toml` of its own folder** (the install folder): not
the one of the user's configuration folder, nor the one of the folder it is started from. `--config` or
`TESTSUIT_CONFIG` override that.

- The first run gives that folder a `testsuit.toml` for a **personal local use**, or a copy of the one an earlier
  version had in `%APPDATA%\testsuit`:
  - the exploit mode alone, its UI on `127.0.0.1:8650`;
  - its workspaces for this machine only (`exploit.remote = false`), no login;
  - every other setting there commented out with its explanation (the [sample](#the-testsuit-app)'s,
    [testsuit-local.toml](src/testsuit/app/samples/testsuit-local.toml)).
- A `testsuit.toml` already there is kept, and the app zip never contains one, so a new version leaves your own
  settings alone. The file is also in the unzipped folder, as `testsuit-local.toml`.

**Commands and shortcut.**

- Double-clicked (or started from a shortcut), `testsuit.cmd` keeps its window open on the error message when it
  fails, instead of closing at once.
- `testsuit.cmd status` and `testsuit.cmd stop` are the other commands of [the testsuit app](#the-testsuit-app);
  `tsdata.cmd` is [tsdata](#tsdata). To run them from any terminal, add the folder to your `PATH`.
- For a shortcut, run `create-shortcut.cmd` (no administrator right needed). It puts a **testsuit** shortcut, with the
  testsuit icon, on the Desktop and in the Start menu, pointing to the `testsuit.cmd` of the folder wherever it is.
  - `create-shortcut.cmd C:\somewhere` for another folder; run it again if you move the folder.
  - Pin it to the taskbar with right-click, *Pin to taskbar* (*Show more options* first on Windows 11).

Plugins (entry points of the `testsuit.plugins` group) are installed with the Python of the folder, from a terminal:

```bat
python.exe -m pip install <plugin, wheel or git URL>
```

(run in the unzipped folder).

- `testsuit` and the `mxp`, `exploit_runner` and `tsqd` processes it starts load them at each launch.
- A new folder starts without them: install them again.
- The embeddable Python of the zip ignores `PYTHONPATH`, so a plugin is installed with pip rather than declared by
  `TESTSUIT_PLUGINS` and a folder.
- The embeddable Python cannot build a package either (no setuptools; pip's isolated build fails with it: "Cannot
  import build backend 'setuptools.build_meta'"). For a plugin in a source folder:
  1. build its wheel with another Python (your usual one, a venv is fine);
  2. install the wheel with the `python.exe` of the install folder, by its full path, so that no other Python or venv
     gets it.

```bat
cd C:\path\to\myplugin
python -m pip wheel . --no-deps -w dist
"%APPDATA%\testsuit\install\python.exe" -m pip install dist\myplugin-1.0-py3-none-any.whl
```

To hand a **customized folder** to others (your `testsuit.toml`, your `testsuit.ico`, your plugins), zip the install
folder itself once it works. Plugins installed with pip are in its `Lib\site-packages`, so they travel with it.

1. Stop testsuit (`testsuit.cmd stop`).
2. Check that no plugin was installed in editable mode: `python.exe -m pip list --editable` lists none. An editable
   install points to the source folder of your machine, which the others lack; install the plugin's wheel or folder
   without `-e`.
3. Check that pip changed none of testsuit's libraries: `python.exe -m pip check`.
4. Zip the folder (`%APPDATA%\testsuit\install`), not `%APPDATA%\testsuit` (logs and personal state). The
   `__pycache__` folders may be left out.

The others unzip it anywhere and run `create-shortcut.cmd`, which takes your `testsuit.ico`. A later app zip unzipped
over it keeps the plugins; a new folder of libraries does not: install them again in it.

It is built by [installer/portable/build.sh](installer/portable/build.sh) (the embeddable Python of
python.org, the wheel of testsuit with its web UI and its dependencies), on Windows, by the `portable` workflow, which
unzips it elsewhere, runs `tsdata` on samples and starts the app before keeping it:

```bash
(cd ui && npm ci && npm run build)
bash installer/portable/build.sh      # installer-out/: the app zip, testsuit-deps-<id1>-...-part1-of-2.zip and testsuit-deps-<id2>-...-part2-of-2.zip
```

### tsdata

`tsdata` is the Inspect and Extract tools of [the Tools tab](#the-tools-tab) on the command line, without the web
server (and without a `testsuit.toml`, unless the job reads or writes a database declared there).

- It is part of every install of testsuit (`pip install testsuit`, the [Windows zip](#windows) as `tsdata.cmd`).
- It runs the jobs of the app: same loaders, same steps, same outputs.
- Loaders: CSV, HDF5, TDMS, MDF, Dewesoft, InfluxDB 3 and ClickHouse description files, and those of the
  [plugins](#the-testsuit-app), found as the other commands do.

```bat
tsdata fields  run12.csv lab\recordings                 REM the parameters: <input>::<parameter>, one per line
tsdata inspect run12.csv --match "Temp*"               REM a table: rows, gaps, rate, min, max, mean, std
tsdata inspect lab.influxdbV3.yml -p Speed --csv stats.csv
tsdata extract run12.csv lab\recordings -o out.h5      REM or out.csv; all the parameters unless -p / --match
tsdata extract run12.csv -o out.csv --from "2026-11-12 08:00" --to "2026-11-12 09:30" --step scale:1e-3 --step "downsample:method=bucket,period=1s"
```

**Options.**

- `--match GLOB` and `--match-re REGEX` pick parameters by name (any case, repeatable).
- `--from`, `--to` and `--date-unit` give the time range.
- `--rename MATCH REPLACE` renames parameters with a regex.
- `--step` repeats the steps of the app, in the order given: `toffset`, `voffset`, `scale`, `downsample` and
  `lowpass` / `highpass` (Butterworth and Bessel need scipy; `moving-average` does not).
- `--derived 'dT=p("T_out") - p("T_in")'` adds a derived parameter, as the app does (repeatable). With no `-p`,
  `--match` or `--match-re`, only the derived ones are written.
- `--append` adds to an existing HDF5 output (see *Adding to an HDF5 file* under the Tools tab).
- `--destination NAME` writes into a destination of `testsuit.toml` instead of a file, its blank fields given with
  `--db database=lab --db table=run12`.
- `--testsuit-toml FILE` says which `testsuit.toml` declares those databases (default: `$TESTSUIT_CONFIG`,
  `./testsuit.toml`, then the user's). Only its sources and destinations are read.

**Inputs.** `tsdata --help` explains the files it reads, among them the **description files of the databases**:

- `*.influxdbV3.yml`, with `host`, `token`, `database`, `table`, `paramNamesKey`... No organization: InfluxDB 3 reads
  without; an `org:` of an older file is ignored.
- `*.clickhouse.yml`, with `host`, `database`, `table`, `user`, `password`...
- In both, `table` is a regex on the table names, and a secret can be `env:<VARIABLE>` or `file:<path>`.
- It also explains the CSV and HDF5 it accepts.

**CSV output.** The CSV it writes is the generic one the loaders read back: comma separated, a `Timestamps` column in
seconds since 1970, then a column per parameter, merged in time.

**Config file.** Instead of all the arguments, `-c FILE` reads the options from a YAML, JSON or TOML file (`inputs`,
`match_re`, `from`, `to`, `rename`, `step`, `output`, `overwrite`...: the long option names, dashes or underscores).

- What the command line gives wins over the file.
- Relative paths are relative to the file.
- The keys a command does not use are ignored, so one file serves `fields`, `inspect` and `extract`.

```yaml
inputs: [lab/run12.csv, lab/pressure.influxdbV3.yml]
match_re: ['Temp_(in|out)_\d+', Speed]
from: 2026-11-12 08:00:00
step: ["scale:1e-3", {type: downsample, method: bucket, period: 1s, aggregate: mean}]
output: run12.csv
```

- An input can also be a database declared in `testsuit.toml`, by name, with the fields its declaration leaves
  blank: `{source: lab-influx, database: runs, table: "temp.*"}`. Its parameters are named
  `runs.influxdbV3.yml::<parameter>` (the database, else the source name), as in the app.
- `derived: [{name: dT, expression: 'p("T_out") - p("T_in")'}]`, `destination: lab-out` and `db: {database: copy}`
  are the file forms of `--derived`, `--destination` and `--db`.
- The **Save JSON** button of the Extract tool writes such a file (JSON) for the extraction set in the form, to run
  it with `tsdata extract -c run12_params.json`, or with others in its *From file* subtab. A token or password typed
  in the form is not written: add `token: env:<VARIABLE>` to the input, or declare it in `testsuit.toml`.

`tsdata sample-config job.yml` writes a commented sample with every option (also in [examples/config/tsdata-job.yml](examples/config/tsdata-job.yml)); then `tsdata extract -c job.yml`. In the web app, the Database dialog and the parameter filter of Extract and Inspect show the same
matching rules in their contextual help.

While it runs, `tsdata` draws two lines on the console, in plain ASCII, rewritten in place (a line per parameter done
when the output is redirected; `-q` and `--no-progress` turn it off):

```
[===================>------------------------------]  38%  12/31 params  00:01:12  ETA 00:01:58
 writing lab.influxdbV3.yml::Speed_axle3  step 63%  out 48.2 MB  1 error
```

Exit status: 0 done, 1 failed, 2 wrong arguments, 3 done but some parameters failed (listed at the end), 130 stopped
(Ctrl+C: the parameters already written stay in an HDF5 file, a CSV file is not written).

## The testsuit app

`testsuit` starts the web UI: one server on one port (`127.0.0.1:8650` by default), with the tabs of the modes
turned on in `testsuit.toml`, and the underlying apps it needs:

| Mode | Tabs | What runs |
|---|---|---|
| `exploit` (default) | **Criteria**, with its subtabs *Run* (exploit_runner, opened first) and *Edit* (the criteria editor), **Plot**, then each tool as a top-level tab of its own (**Extract**, **Inspect**, **Delete DB data**, **Grafana datasource**: no Tools tab); with the sequencer mode on too, every page of the exploit mode is a subtab of one **Tools** tab: **Criteria** (exploit_runner only: the criteria are edited in the datapack editor of the **Datapacks** tab), **Plot**, then the tools | the criteria editor, exploit_runner runs and their reports, data plotted or extracted by hand, on workspaces (folders) of this machine (in the testsuit process) |
| `sequencer` | **Runs**, **Datapacks**, **Infra** (and **Exploit** on the data of its runs, when the exploit mode is off) | `tsqd`, started by testsuit as a child process on `127.0.0.1:8640`, watched and restarted if it ends, stopped with testsuit; or a tsqd running elsewhere (`sequencer.url`) |

**Configuration** tab:

- the versions (see below);
- every setting of `testsuit.toml`, with where it comes from;
- the state and log of tsqd (with *Restart tsqd*), and its own settings (the `[sequencer]` table of `testsuit.toml`);
- the plugins of each process, with their version;
- *Stop testsuit…*.

**Languages and color themes.**

- The UI is in English, French, Italian, Spanish, German, Catalan or Breton. Each user picks theirs from the flag in
  the top bar, kept in their browser (no user profile).
- Only the tool is translated, its labels and contextual helps. What `testsuit.toml`, the lab and the test definitions
  name (titles, descriptions, tags...) shows as written, the same in every language.
- The color theme is the lab's choice, `ui.theme` in `testsuit.toml` (`blue`, `teal`, `forest`, `violet`, `copper` or
  `graphite`), the same for every user. Each has a light and a dark variant, following the system's setting.

**Versions.** They are on the Configuration tab, not in the top bar:

- the version of the app deployed with testsuit: the `TESTSUIT_APP_VERSION` environment variable of the testsuit
  process, such as your lab's or product's release or a container image tag (not set, the row says so).
  `testsuit status` prints it too;
- testsuit's own, and the testsuit of tsqd when it differs (a tsqd running elsewhere);
- the lab configuration in use (its tag or commit);
- Python;
- each plugin's version: the one of the package installing it, else the `__version__` of its module (or of its top
  package), for a module named in `TESTSUIT_PLUGINS` that is not installed.

```bash
testsuit                         # start (opens the browser); launched again, it opens the running one
testsuit --background            # the same, the server in a process of its own (no console window), returning once it answers
                                 # (meanwhile: its progress, the modules loaded and what it is loading)
testsuit --folder ~/tests        # the exploit mode on this folder (its default workspace)
testsuit status                  # running or not, its modes, the state of its tsqd (--json: all of it)
testsuit stop                    # stop it, and the tsqd it started
```

**Where `testsuit.toml` is read from**: `--config`, else `$TESTSUIT_CONFIG`, else `./testsuit.toml`, else
`testsuit.toml` in the user's configuration folder (`%APPDATA%\testsuit` on Windows, `~/.config/testsuit` elsewhere).

- Without any: the exploit mode alone, on the workspaces of the last launch (a folder picker the first time).
- Relative paths are relative to the file.

**A sample to start from**: [src/testsuit/app/samples/testsuit.toml](src/testsuit/app/samples/testsuit.toml), installed
with the package (`testsuit/app/samples/testsuit.toml` in its folder).

- It has every section and setting, commented out (`#key = value`, its default or an example), with a few lines of
  explanation each.
- It has an example of every type of data source and destination (InfluxDB 3, InfluxDB 2, ClickHouse, S3, Nextcloud),
  and the environment variables testsuit reads.
- Copy it (also in [examples/config/testsuit.toml](examples/config/testsuit.toml)), then remove the `#` of the
  settings to set, and of their `[section]` line.
- Its variant [testsuit-local.toml](src/testsuit/app/samples/testsuit-local.toml), for a personal local use (the
  exploit mode alone, for this machine only), is the one the [Windows zip](#windows) puts in place.
- A test keeps both in step with the settings of the code.

Any setting can take its value from an environment variable, written `"env:NAME"`: `title = "env:LAB_TITLE"`,
`[ui] listen = "env:TESTSUIT_LISTEN"`, a number or a `true`/`false` too (read from the text of the variable). A variable
that is not set is an error at the start. The `sources` and `destinations` keep their own `env:` references, read by
their credentials when they are used.

```toml
modes = ["sequencer", "exploit"]   # default ["exploit"]
title = "Rail lab"                 # the title of the UI (top bar and browser tab) and of the sequencer's reports; default "testsuit"
logo = "logo.svg"                  # an image before the title (UI and reports): a file, or an http(s) URL; default testsuit's icon
icon = "testsuit.ico"              # the icon of the browser tab: a .ico (or png, svg) file, or an http(s) URL; default testsuit's

[ui]
listen = "127.0.0.1:8650"          # the one port of the UI and of every API behind it
browser = true                     # open the browser at the start
theme = "teal"                     # the color theme: blue (default), teal, forest, violet, copper, graphite
remember_secrets = "10m"             # how long the page remembers a token or password typed in a form (memory of the tab only); "off": never
watch_config = "5s"                  # how often the page checks testsuit.toml for a change and offers to reload it; "off": never
# base_path, public_url, trusted_proxies: behind a reverse proxy, see below

[ui.splash]                        # the splash screen at the opening of the UI, on a blank background, faded in and out
enabled = true                     # shown once per login session with [auth], else once a day in a browser
duration = 1.0                     # seconds it stays; 0 turns it off
fade_in = 1.2                      # seconds its content takes to fade in, on a blank background (0 to 10)
fade_out = 0.8                     # seconds all of it takes to fade out, to the app (0 to 10)
image = "splash.png"               # instead of the logo and title: an image file (png, svg...) or an http(s) URL
text = "Lab bench 3"               # instead of the title of the app (default: the title)
font = "Verdana, Geneva, sans-serif"   # its CSS font-family (default: Verdana)
font_size = "48px"                 # its CSS size (default: fitted to 40% of the window's width)
color = "#1d4ed8"                  # its color (default: the text color of the theme)
color_dark = "#93c5fd"             # the one of the dark theme (default: color)

[ui.home]                          # the Home page: see "The Home page" below
enabled = true                     # default: on in the exploit mode alone, off with the sequencer
background = "home.svg"            # its background image (a file, or an http(s) URL), and the dark theme's
background_dark = "home-dark.svg"
label = "Production"               # a vertical text along the left edge, to tell the instances apart

[[ui.home.bullets]]                # its buttons (default: one for each top-level tab but Tools, and each tool)
title = "Grafana"
url = "https://grafana.example.org"   # another app (a new browser tab), or a route of the app as is: "exploit", "tools/extract"
color = "#a855f7"
icon = "chart"                    # a built-in icon, an http(s) URL of an image (an icon library), or a picture file
roles = ["lab-viewer", "editor"]   # with [auth]: who sees it (OIDC roles or app roles); default everybody

[exploit]
folder = "~/tests"                 # the default workspace (default: the one of the last launch)
folders = ["~/bench-a", "~/bench-b"]   # more shared workspaces; others are added from the top bar (see Workspaces)
results = "~/exploit_results"      # where the exploit_runner runs of shared workspaces are kept (default <folder>/exploit_results)
remote = false                     # true: also for other machines, through a reverse proxy (see below)

[cache]                            # the file sources (S3, Nextcloud) downloaded: see "File sources" below
folder = "/data/testsuit-cache"    # default: the user's cache folder
reserve = "1GB"                    # free space a sync must leave

[log]                              # tsqd.log rolls at midnight (tsqd.log.<date>); older than this are deleted
keep = "30d"                       # a duration, or "forever"; default 30d

[git]                              # the certificates git checks on an https git server: see "Git and certificates" below
ssl_ca_info = "company-ca.pem"     # a CA bundle (PEM) holding the server's certificate authority (default: git's own)
ssl_backend = "schannel"           # Windows only: check against the Windows certificate store (default: Git for Windows')

[sequencer]
listen = "127.0.0.1:8640"          # where the tsqd testsuit starts listens (keep it on 127.0.0.1)
restart = true                     # start tsqd again when it ends by itself
# url = "http://lab:8640"          # instead: a tsqd running elsewhere, used as it is (not started)
# tsqd's own settings are sub-tables, read by tsqd from this same file (sequencer README, section 4.1):
# [sequencer.lab] folder = "/srv/tsq/lab", [sequencer.storage] root = "/srv/tsq", [sequencer.server] editor = true...
```

**The Home page.** With `[ui.home]` on (by default in the exploit mode alone, not with the sequencer), the UI opens on
a Home page, also reached by a click on the title of the top bar. It takes the whole window:

- its background image (`background`, and `background_dark` for the dark theme), shown whole and centered whatever the
  shape of the window; an ultra-wide one gets bands of the theme's background on its sides;
- the user menu at the top right (with `[auth]`: a click on the name lists the app role, the OIDC roles, the sources
  and destinations, as in the top bar);
- an optional `label` written vertically along the left edge ("Production", "Dev"), in `label_color`, `label_font`
  and `label_font_size`;
- big round buttons;
- in small text at the bottom, the version of testsuit and, when `TESTSUIT_APP_VERSION` is set, the version of the app
  deployed with it.

Each `[[ui.home.bullets]]` button has:

- a `title`;
- a `color` (any CSS color; the text on it is black or white, whichever reads better);
- an `icon`: a built-in one (`home runs datapacks lab exploit config criteria criteria-edit plot tools extract inspect
  delete chart database file eye link book terminal gauge`) or an image URL; default the icon of the tab;
- a `url`: an http(s) URL, opened in a new browser tab, or a route of the app as the browser shows it after `#/`
  (`http://127.0.0.1:8650/ui/#/exploit`: `exploit`). For example `exploit`, `plot`, `tools/extract`, `lab`, `config`,
  `runs/42`; a leading `#/` or `/` is fine too. testsuit neither interprets nor checks it;
- `roles`: with login on, the OIDC roles, or the app roles (`guest`, `editor`, `admin`: that role or a higher one),
  that see the button. The server sends only those of the user's roles.

Without buttons, there is one for each top-level tab and each tool of the app (a tab this browser does not show, such
as Datapacks without the Editor, is left out). With the Home page and the sequencer, the Runs tab is `#/runs-home`
(its Queue or All runs subtab, as before).

**Data sources and destinations.** The databases the **Extract** and **Plot** tools read (*Database…*, shown only when
a source is declared) and write (*Output*) are the ones declared here, by a stable name. There is no ad-hoc database
form any more.

- A field given a value is fixed: the page shows it read-only (a secret only as set), and the server uses it as
  declared, whatever the browser sends.
- A field left blank (or not given) is filled in by the user. An entry with only its `type` is a database the user
  describes wholly.
- A secret is given as `<field>_file`, a file of the host (relative to `testsuit.toml`), or as `env:<VARIABLE>`. The
  Configuration tab lists only the names and types.
- tsqd, when testsuit starts it, reads the same file (`$TESTSUIT_CONFIG`).

```toml
[sources.lab-influx]               # source types: influxdbV3, influxdbV2, clickhouse (and those of plugins)
type = "influxdbV3"
label = "Lab InfluxDB"             # shown in the page (default: the name)
url = "http://influx:8181"
token_file = "/run/secrets/influx_token"
database = "bench"
table = ""                         # blank: the user fills it in (here a regex, empty meaning all tables)

[sources.any-clickhouse]
type = "clickhouse"                # everything left to the user (url, user, password, database, table)

[destinations.lab-clickhouse]      # destination types: influxdbV3, influxdbV2, clickhouse (the writers of data2db)
type = "clickhouse"
label = "Lab ClickHouse (extracts)" # shown in the page (default: the name)
url = "clickhouse:9000"
user = "writer"
password_file = "secrets/clickhouse_writer"
database = "extracts"
# table: blank, the user names it
```

**Fields** of each type (the address is `url` for every source and destination; `host` is refused):

| Type | Source | Destination |
|---|---|---|
| `influxdbV3` | `url, token, database, table` (an `org` of an older file is accepted and ignored) | `url, token, database, table` |
| `influxdbV2` | `url, token, org, bucket, measurement` | `url, token, org, database (bucket), table (measurement)` |
| `clickhouse` | `url, user, password, database, table` | `url, user, password, database, table, timestampColumn` |

**Access and extras:**

- `roles` (with login on, see below): the OIDC roles that may use the source or destination: see it, browse an S3 or
  Nextcloud one, plot or extract from it (extracting also needs the editor app role). Absent, everybody may.
- `roles_delete` (destinations only): the OIDC roles that may delete its data with the **Delete DB data** tool. An
  empty list: whoever may use it. Absent: nobody, and the destination is not offered for deletion.
- `[destinations.<name>.grafana]` (optional): what its Grafana datasources get (see **Grafana datasource** below):
  - `url`: how Grafana reaches the database (default: the destination's);
  - `user`: a read-only one (default: the destination's);
  - `password` or `token` (`password_file`, `token_file`, `env:VAR`).
- A plugin adds a type with `testsuit.datasources.register_source_type` / `register_destination_type` (kind
  `database` or `files`).

### Workspaces

Both modes work on a list of workspaces, picked in the UI, each browser on its own:

- the **sequencer mode** (the **Datapacks** tab): tests repositories.
  - Those of `server.workspaces` of `[sequencer]`.
  - Those added with *Add repository…*: cloned by git URL into `<storage.root>/workspaces`, listed in
    `<storage.root>/workspaces.yml`.
- the **exploit mode** (the folder button of the top bar, *Change workspace…* in the bar of the *Run* and *Edit*
  subtabs of Criteria, which share it): folders of this machine.
  - Those of `exploit.folder` and `exploit.folders` in `testsuit.toml`.
  - Those added from the UI, remembered in `exploit_workspaces.json` of the user's configuration folder.
  - Each browser keeps the one it picked. The routes `/x/w/<id>/criteria/...` and `/x/w/<id>/exploit/...` are those
    of workspace `<id>`; `/x/criteria` and `/x/exploit` those of the default one (the shared workspace opened last,
    `--folder`, or `exploit.folder`).

**Git in the exploit mode.** A workspace whose folder is in a git work tree shows its git state in that bar, as the
Datapacks tab does for the tests repositories:

- its branch and revision, the local changes not committed (*Show changes…*: file by file, as a patch, reverted), the
  commits not pushed and the new upstream ones;
- *Commit and push…* commits the changes of the workspace's folder in your name (files outside it are left alone), with
  an optional tag, and pushes them;
- *Pull…* fetches and fast-forwards the branch (the local changes stay, unless upstream changed one of those files);
- credentials are typed for one pull or push and never stored. With login off, *none* uses this machine's own git
  configuration (credential helper, SSH agent); with login on, a push needs your own. The method picked (user and
  token by default, SSH key passphrase, or none) and the user name are remembered in this browser for the next pull
  or push;
- branches stay with your own git tools.

**Git and certificates.** Pull, push and clone talk to the git server with the machine's own `git`. A company's git
server often has a certificate signed by the company's own certificate authority: the browsers trust it, git may not,
and fails with `SSL certificate problem: unable to get local issuer certificate`. The UI then says so, instead of
pointing at the credentials. Two fixes in `testsuit.toml`, applied to the git commands of testsuit only (git 2.31 or
later), the certificate always checked:

- `[git] ssl_backend = "schannel"` (Windows): Git for Windows checks against the Windows certificate store, as the
  browsers do; it usually holds the company's authority already. Git for Windows otherwise uses its own bundle of
  public authorities (OpenSSL), unless it was installed with "Use the native Windows Secure Channel library".
- `[git] ssl_ca_info = "<file>.pem"`: a CA bundle that holds the company's authority (and its intermediate ones),
  relative to `testsuit.toml`; it replaces git's own bundle. A missing file is an error at the start.

The same can be done once for every git tool of the machine: `git config --global http.sslBackend schannel`, or
`git config --global http.sslCAInfo <file>`.

**The left panel of the criteria editor** (*Edit*) lists, in their folder tree, a card for each test run, exploit_runner
configuration and dictionary (a folder folds; a chain of folders holding nothing else is one line).

- A folder is a row with a folder icon, its content indented along a guide line; a card is a box with a stripe of the
  color of its kind (*test run* for a test run, as in the report, *config*, *dictionary*). In a folder come its files first (configurations, then
  dictionaries), then its test runs, then its subfolders. A test run whose folder holds other things too (a
  configuration, a dictionary, subfolders) has its card in that folder, so that the folder is listed once.
- A card is two lines (its name, then a summary: testcases, configuration name, who names the dictionary), expanded
  when one of its files is open (the files of a test run, the sessions of a configuration, the keys of a dictionary);
  hovering it lists its details.
- The dictionaries are the YAML files of keys a test definition, a unit tests file or an exploit_runner configuration
  names (with who names it); in the exploit mode, also the other YAML mappings of the workspace outside the test
  definitions' folders (named by nothing yet: *unused*).
- An exploit_runner configuration is a YAML file with sessions, or any `*.runner.yml` file (the name new ones get):
  such a file stays one even with no session left. One that does not read as one any more stays listed, with
  its error, to be fixed (its form offers its YAML view when it does not parse).

- **⇥** next to *Quick search* makes the panel twice as wide, its folder levels indented deeper, to explore a big tree (**⇤** back; remembered in this
  browser).
- *Quick search* keeps the files whose name or text holds what is typed (case ignored), with the lines that do: a click
  opens the file at that line.
- Clicking a card (anywhere but on its file rows and buttons) opens the file you opened last in it (the first test suite file the first time), remembered in
  this browser per user and workspace.
- *add testcase* adds a test suite file to a test run, *add unit test* its unit tests file.
- The **+** of a folder (*New* for the root) creates in it: a subfolder of test runs with its first test suite file, a
  testcase (a test suite file in that folder), an exploit_runner configuration with a first session (see
  [exploit_runner configuration](src/testsuit/exploit/README.md#exploit_runner-configuration)), or a dictionary. The
  dialog shows where the file goes (and, for a configuration, the folder its paths are relative to).
- *Edit* and *Run* share the last browsed location: *Edit* opens on the test run the *Run* test run picker browsed last,
  and that picker opens on the test run last opened in *Edit*.

A workspace is **shared** or **personal**:

| | Shared | Personal (login on only) |
|---|---|---|
| added by | an admin (anyone with login off), or the configuration files | an editor, for themselves |
| seen by | everybody | its owner and the admins (marked *personal · owner*); the editing sessions on it too |
| removed (and its files downloaded) by | an admin; not those of the configuration files | its owner or an admin |
| exploit_runner runs kept in | `exploit.results`, else `<folder>/exploit_results` | `<folder>/exploit_results` |

Without login there are no users, so every workspace is shared, as before. A personal workspace keeps its name
for itself: two workspaces never share a name, whoever owns them. Removing one takes it off the list: in the
exploit mode its folder is not touched; a tests repository added by URL is removed only once clean, with its clone.

### The Plot page in Live mode

**Live** (on the axes bar of the Plot page, 2D and 3D) follows the newest data of a source:

- a database added with **Database…** (InfluxDB 3, InfluxDB 2, ClickHouse);
- or a CSV file being written (picked alone, in its plain format, rows appended in time order).

Fields of other inputs (a folder, other formats) stay as they are in the same figure.

**How it reads.**

- The figure is refreshed a few times a second over the time frame typed in **Last** (`10m` by default, `30s`, `2h`,
  `1d`), the x axis following the newest value.
- Each line is read as the min and the max of what one pixel of the plot shows, computed by the database in its query.
  So a fast source never floods the database, the server or the page.
- Each refresh reads only what is new. A database: from the newest value back by 2 s, for rows written late. A CSV
  file: the lines appended since, a line being written waiting for the next refresh.

**Controls.**

- Zooming or panning stops the following and reads the range shown again at its own resolution. The whole time frame
  keeps being read, so going back with **Follow** (or a double-click) shows no hole.
- **Smooth flow** (on by default) shows the points of each refresh as their time comes, the time axis sliding with the
  clock about one refresh behind the newest data, rather than a jump at each refresh.
- **Pause** stops the refreshes, as does hiding the browser tab.

**In 3D**, there is no time axis to fill pixel by pixel.

- The time frame is cut into buckets so that the points stay within the **Points** budget (up to 6 a bucket).
- Each bucket gives the min and the max of X, Y and Z where they happened. The other two coordinates of each of those
  points are interpolated in time (off by at most what they move within one bucket).
- A short excursion along any axis stays seen.
- Smooth flow makes the points appear as their time comes. There is no zoom detail (zooming in 3D moves the camera).

**The connection light**, at the start of the Live bar, tells a lost connection from a quiet source:

- **green**: new values come in;
- **blinking green**: connected, but nothing new for a while (10 refreshes, at least 5 s), or no value at all in the
  time frame. With reduced motion asked by the system, a dimmed green instead;
- **yellow**: connected, but the last query took longer than a refresh;
- **red**: no connection, with the reason and when it is tried again; the figure is faded, since what it shows is old.
  Reasons: access refused (user, password or token), the database cannot be reached, file not found, the query failed,
  testsuit itself not answering.

```toml
[plot]
live = true                 # false: no Live checkbox, and the server refuses to follow any source
live_max_rate = 2.0         # refreshes per second at most, per source, whatever the number of pages (default 2)
live_window = "10m"         # the time frame the page starts with
live_max_window = "24h"     # the longest one a user may follow
```

### The Tools tab

The tools turned on in `testsuit.toml` (all by default) are at `#/tools/<tool>`. Where they show depends on the modes:

- **exploit mode alone**: each one is a top-level tab of its own, after **Criteria** and **Plot**. There is no Tools
  tab; `#/tools` opens the first tool.
- **both modes**: they are subtabs of the **Tools** tab, after the exploit mode's **Criteria** (exploit_runner) and
  **Plot**. Every page of the exploit mode is under it.
- **sequencer alone**: they are the *Tools* subtab of **Exploit** (`#/exploit/tools/<tool>`).

```toml
[tools]
enabled = ["extract", "inspect", "delete", "grafana"]   # any of them, shown in this order
max_jobs = "auto"                            # Extract and Inspect jobs running at once, the others queued
memory_reserve = "1GB"                       # memory kept free: a job waits before a parameter that would take it
```

**Jobs and memory.** Extract and Inspect jobs run in the server.

- At most `max_jobs` run at once (per process: testsuit, and tsqd for its Exploit tab). The others are queued, with
  their place shown, so a few heavy extractions do not slow the server down for everyone. `"auto"` (the default) is
  half the CPU cores of the machine.
- Before loading a parameter, a job waits while it would leave less than `memory_reserve` available (the machine's
  memory, or its container's limit: cgroup v2). It fails after 5 minutes, rather than have the server killed.

- **Extract** writes parameters of data files or databases to HDF5, CSV or a database destination.
  - Its *Range and names* keeps the min and max dates and the renaming (a regex and its replacement).
    - The dates apply to the times of the source, as stored, so a database source applies them in its query. To the
      microsecond, the nanosecond for a database.
    - The names show as they will be written, on the parameters picked; names given twice are flagged.
  - Its *Steps* are a chain applied in order to every parameter:
    - **Time offset**: by a value (seconds, a duration such as `2h30m`, or `now`), or by a **parameter**. Its instant
      value is added to the times, on the times both cover (a clock drift, as `apply_clock_correction` does;
      *inverted* subtracts it).
    - **Vertical offset** (a value, or `autoz` / `autoz:<N>s`: the first value, or the mean of the first N seconds,
      set to 0) and **Scale**.
    - **Downsample**: `bucket` (a value per period: mean, median, min, max, first or last), `minmax` (the min and the
      max of each period, keeping the peaks for a plot) or `lttb` (Largest-Triangle-Three-Buckets, to a number of
      points).
    - **Low-pass** and **High-pass** filters: `butterworth` or `bessel` (order 1 to 8, a cutoff frequency in Hz), or
      `moving-average` (a window); zero-phase (forward and backward) or causal.
      - Each continuous segment is filtered apart (a gap longer than 5 times the median period splits them).
      - An irregularly sampled parameter is refused (downsample it with `bucket` first).
  - The server checks the chain as it is edited: a wrong value, or an order to reconsider, such as a filter after a
    downsampling. The former *date offset* and *vertical offset* modifiers are still read, as first steps.

  **Output metadata.**

  - An HDF5 output records what was done from the original data:
    - its root has `ExtractedBy` (testsuit version, date, user), `ExtractInputs`, `ExtractRange`, `ExtractSteps` (the
      chain in order, with its parameters), `ExtractRename` and `ExtractDerived`;
    - each dataset has `ExtractSource` (the parameter read, or the expression of a derived one), and those of
      `ExtractRange`, `ExtractSteps` and `ExtractRenamed` that apply to it.
  - A CSV output keeps its header on line 1 and records the same from line 2, as comment lines starting with `#`: who
    made it and when, the inputs, the dates kept, the steps, the renaming, the derived parameters, then the origin of
    each column. Read it back with `pandas.read_csv(..., comment="#")`; the testsuit loaders skip those lines.

  **In the page.**

  - Local files go to your Downloads folder by default. A finished extraction offers *See in folder* (opens the file
    manager on the machine of the server) instead of a download. With a server-side folder (tsqd), the file is
    downloaded as before.
  - Each step has a **?** button that explains it and its parameters.
  - The left panel (inputs and parameters) of Extract and Inspect folds away with the arrow on its edge, and is 20 %
    wider on screens of 1920 px and more.
  - A token or password typed in a database form is remembered for `ui.remember_secrets` (10 minutes by default), in
    that browser tab only.
  - When testsuit.toml changes on disk (checked every `ui.watch_config`, 5 s by default), a banner offers to reload it.
    The sources, destinations and Grafana settings apply at once, the other settings at the next start. A file that
    does not load keeps the previous settings and shows its error.

  **Derived parameters** are computed from others: a name and an expression such as `sqrt(p("ax")**2 + p("ay")**2)`.

  - `p("<parameter>")` reads a parameter; `p("<source>::<name>")` names its source. A name found in several sources
    gives a derived parameter per source.
  - `t` is the times in seconds.
  - Available: the numbers, the operators, the comparisons, `& | ~`, `pi`, `e`, `nan`, `inf`, and the functions `abs
    sqrt exp log log10 log2 sin cos tan arcsin arccos arctan arctan2 sinh cosh tanh hypot degrees radians floor ceil
    round sign minimum maximum clip where isnan isfinite mean median std min max diff integral`.
  - The expression is parsed by the server and walked by its own evaluator (`testsuit.misc.safeexpr`): no attribute,
    subscript, import, keyword or any other Python, so a user cannot run code through it.
  - A derived parameter is computed on the times of the first parameter it reads (the others interpolated), then goes
    through the steps.
- **Heavy inputs** (thousands of parameters, files of gigabytes):
  - Extract and Inspect load one parameter at a time, so memory follows the largest parameter, not the input (10 HDF5
    files of 1 GB and 500 parameters each: about 1 minute and 200 MB to HDF5).
  - A parameter that fails (unreadable, or a step that does not fit it) is listed, and the others go on. If the first
    10 all fail, the job stops there (a cause common to all, such as a cutoff above half the sample rate).
  - The progress shows the parameters done, the time spent and an estimate of what is left, the current step with how
    long it has lasted, and the percentage done (within the parameter being read or written too).
  - A table shows each parameter (the last 200): its state, rows, time to read and to write, and a progress bar for
    the one being read or written.
  - Stop turns into *Stopping…* until the current step ends. A database is read 200,000 rows and written 5,000 rows
    (InfluxDB 3) or 20,000 rows (InfluxDB 2, ClickHouse) at a time, so a Stop acts within a moment.
  - InfluxDB 3 is written through its HTTP API (`/api/v3/write_lp`); a server that does not answer fails the chunk
    after 2 minutes.
  - A database at `http://localhost:...` is reached on the loopback address that answers (127.0.0.1 or ::1, tried once
    per port). On Windows, localhost is tried as ::1 first, and a server listening on IPv4 only (often in Docker) would
    make each connection wait seconds.
  - The database form of a destination has *List* buttons for its databases and tables, as that of a source (a name
    not listed is created when written).
  - A CSV input is read in batches (its loader parses the whole file for any parameter). A CSV output is meant for
    modest volumes; prefer HDF5 for large ones.
  - **Save JSON** downloads the extraction set in the form as a job file, the one `tsdata extract -c FILE` runs (see
    [tsdata](#tsdata)). The databases picked with *Database…* are written by their name in `testsuit.toml` with the
    fields typed, without a secret typed (a note says what to add). The Grafana datasource option is not part of it.
  - The **From file** subtab (next to *Manually*, the form) runs job files, several at once: *Open…* picks them on
    the machine of the server, *Upload…* sends them from the browser (their paths should be absolute, as Save JSON
    writes them). Each file is listed with its inputs, parameters and output, or why it cannot run.
  - The files that read or write the same database run one after the other, the others side by side, at most
    `[tools] max_jobs` at once. When several files write the same output file, pick what becomes of them (else they
    are refused before anything runs): *add to it, one after the other* (HDF5, in the order of the list), or
    *rename the outputs to unique names* (`name_2.h5`, `name_3.h5`…, names no other file has). An extraction of a
    file that another one is writing is refused too.
  - An output file there already, whose job file says neither `overwrite` nor `append`, is refused unless you pick
    *replace them* or *add to them* (HDF5).
  - **Replacing a file** (*Overwrite if it exists*, `overwrite: true`, `tsdata --overwrite`, *replace them*): the file
    there is first renamed `<name>.old` (so that nobody takes it for the new one), deleted once the new one is
    written, and put back if the extraction fails or is stopped.
  - **Adding to an HDF5 file** (*Add to it if it exists* in the form, `append: true` in a job file, `tsdata
    --append`) never changes what the file holds: a parameter already there gets only data after its own last
    time; one whose times overlap it, or come before, or whose columns or kind of values differ, is refused (listed
    in the errors, the others go on). The writing goes to a copy of the file, which replaces it only once the
    extraction ends, so a failure or a crash leaves the file as it was. The root attributes of each extraction
    are kept (`ExtractedBy`, then `ExtractedBy_2`…). An overall bar (each file counting the same) sits above a bar per file, with under
    it a thinner bar for the parameter being read; a file folds open to the progress of its extraction, its errors
    and the parameters without data. *Stop* stops the files running after their current parameter, and the others
    never start.
- **Inspect** shows, for each parameter picked and the same steps: its rows, missing values, first and last times,
  period and rate, gaps (and the largest), min, max, mean and standard deviation.
  - Copied as CSV in one click.
  - *Extract these…* opens Extract with the same inputs, parameters, derived parameters and dates.
- **Delete DB data** deletes data of a destination declaring `roles_delete`, for a user with one of those roles and the
  editor app role.
  - It lists the databases, tables and parameters. A spinner shows while a *List* request runs, and a small log under
    it shows the calls made to the database as they happen, their token and password hidden.
  - It deletes the parameters ticked, a whole table or a whole database, within an optional time range (both bounds
    included, to the microsecond, the nanosecond where the database stores it).
  - Dropping a database or a table (without a time range) needs the admin app role and its name typed again.
  - What can be deleted depends on the database:
    - ClickHouse: everything (a column dropped, or its values in the range set to NULL and the rows left empty
      deleted);
    - InfluxDB 2: a bucket, a measurement, or a measurement within a time range (its delete API cannot delete a single
      field);
    - InfluxDB 3: a database or a table only (row deletes are not in its API).
  - A database or table set in `testsuit.toml` cannot be dropped through another name.
  - Every deletion is logged with its user.
- **Grafana datasource** (only with a `[grafana]` section) creates, for the editor app role, a Grafana datasource of a
  database of a destination.
  - InfluxDB 2 and 3 go through Grafana's InfluxDB plugin, ClickHouse through grafana-clickhouse-datasource.
  - It goes in an organization of `[grafana.orgs]` open to the user (its `roles`).
  - Its name is `<project> - <title>`, with an optional ` - <YYYY_MM_DD>`. The projects, titles and dates already in
    the organization are offered (read from its datasource names), and a new project is confirmed.
  - **One datasource per database**: its uid comes from what it reads (type, server as Grafana reaches it, database).
    A datasource reading that database already in the organization (by that uid, or one made by hand) is shown with
    its link instead of creating another one.
  - Grafana gets the read-only credential of `[destinations.<name>.grafana]`. Without one, it gets the destination's
    own when `testsuit.toml` declares it (a secret typed in the page is never given to Grafana), and the admins see a
    warning: it may write, and whoever edits dashboards of the organization can use it.
  - **Extract** to a database offers *Create a Grafana datasource* (ticked by default): checked before the extraction
    starts, created once the data is written. Its failure leaves the extraction done and says why.
  - Every creation is logged.

```toml
[grafana]
url = "http://grafana.lab:3000"           # as testsuit reaches it; public_url: as the browsers do (the links)
user = "testsuit"                         # a Grafana server admin: datasources in any organization below...
password_file = "/run/secrets/grafana"
# token_file = "/run/secrets/grafana_sa"  # ...or, without user, a service account: its own organization only
[grafana.orgs.lab]                        # name (in Grafana; default: the key) or id, label, roles
name = "Lab"
roles = ["lab-data"]
```

**Picking files**: the folder picker of Plot, Extract and Exploit finds the files of a name pattern (`*toto.h5`, case
ignored) in the folders picked and all their subfolders, local or of an S3 or Nextcloud source, and adds them all
(at most 2000).

### Login and app roles

Off by default: without an `[auth]` section, nobody logs in and everything is open, as on a lab machine. With one,
testsuit logs the users in with an OpenID Connect provider (Keycloak, or any OIDC one), and every request, to the UI,
to the exploit mode or to tsqd, is checked on the server by the user's **app role**:

| App role | What it may do (each role may do what the ones above it may) |
|---|---|
| `guest` | see the runs, campaigns, the lab and the workspaces (read only); plot data, inspect it and check criteria (exploit_runner); read run files and reports in the browser. No data file (HDF5, CSV, TDMS, MDF..., archives), no download, no export, no extraction, no change |
| `editor` | edit the workspaces' files, commit and push, pull, revert; add and remove their own personal workspaces (see Workspaces); generate and post datapacks and campaigns, cancel, kill, retry; reviews and issues; extract, download data, reports and exports; delete parameters of a destination (with its `roles_delete`); create Grafana datasources (in the organizations of `[grafana.orgs]` open to them); probe the lab, put components on hold or in maintenance, run their commands by hand, self-test |
| `admin` | drop a database or a table (Delete DB data); add and remove shared workspaces (tests repositories, folders of the exploit mode), download their files, see every personal one; edit the lab (its Editor session, its layout), reload it; the Configuration tab's logs (launch log, tsqd log) and tsqd restart, stop testsuit, change the default exploit workspace |

```toml
[auth]
issuer = "https://sso.example.org/realms/LAB"   # its <issuer>/.well-known/openid-configuration is read
client_id = "testsuit"                          # a confidential client of the provider
client_secret_file = "/run/secrets/testsuit-oidc"   # a file of the host (or client_secret = "env:VAR")
# ca_file = "/etc/ssl/certs/company-ca.pem"     # the provider's CA, when not a public one (TLS is always checked)
# roles_claims = ["resource_access.testsuit.roles", "realm_access.roles"]   # the default: client, then realm roles
# audience = "testsuit"                         # what tokens' aud must hold (default: client_id)
# session_idle = "8h"                           # a session unused this long ends

[auth.roles]                                    # the OIDC roles giving each app role: the highest one matched wins
guest = ["lab-viewer"]
editor = ["lab-editor"]
admin = ["lab-admin"]

[sources.zoneL-influx]
type = "influxdbV3"
roles = ["zoneL-data"]                          # only users with this OIDC role see it, plot and extract from it
```

- **The login**: the testsuit server logs the user in itself (Authorization Code flow with PKCE) and keeps the tokens.
  - The browser only gets an HttpOnly session cookie, so a script injected in a page cannot steal a token. The
    downloads, the event stream and the plots work as before.
  - The access token is refreshed on the server.
  - Sessions live in memory: restarting testsuit logs everybody out.
  - A user the provider knows but who has none of the mapped roles sees a "No access" page with their roles.
- **The user menu**, at the right of the top bar, shows the user's name and app role.
  - A click shows the app role, the OIDC roles received (those that gave the app role highlighted), the data sources
    and destinations they may use, and *Log out*.
  - What the role does not allow is greyed out, with the role it needs; the server refuses it anyway.
- **On the server, every route** of testsuit, of the exploit mode and of tsqd has a rule: the lowest role allowed
  (`testsuit/auth/guard.py`). A route without one is refused to everybody.
  - testsuit passes the user's access token on to tsqd, which checks it again itself: its signature against the
    provider's keys (fetched once, again for a new key), its issuer, audience and expiry. No call to the provider per
    request.
  - So tsqd cannot be reached around testsuit, even when its port can be.
  - A change made with the session cookie needs the `X-Testsuit: 1` header the UI sends (CSRF).
  - Reviews and comments record the logged-in user.
- **Scripts and CI** (`tsq`, the GitLab runner) use a service account of the provider: a client with the client
  credentials grant, its service-account roles mapped like a person's.
  - For `tsq`: its access token in `$TSQ_TOKEN` (or the file `$TSQ_TOKEN_FILE`).
  - For any other client: as `Authorization: Bearer`, to testsuit's `/seq/...` or to tsqd.
- **The exploit mode** still answers only this machine unless `exploit.remote`. With login on, `exploit.remote = true`
  is the way to open it to the other users, by role.

**Keycloak** setup:

- a confidential client `testsuit` with the standard flow only (no implicit flow, no direct access grants), PKCE
  `S256`;
- the redirect URI `<public_url>/app/auth/callback` exactly (no wildcard);
- an audience mapper putting `testsuit` in the access tokens' `aud`;
- the app roles as client roles (`lab-viewer`, `lab-editor`, `lab-admin`), the data roles apart (`zoneL-data`...),
  both given to groups.

A realm to start from, with test users, is [examples/keycloak/testsuit-realm.json](examples/keycloak/testsuit-realm.json).
Without a Keycloak at hand, `python tests/fake_oidc.py 8655` runs a fake provider for `issuer = "http://127.0.0.1:8655"`,
client secret `s3cret` (never in production: anybody logs in as anybody).

**File sources: S3 and Nextcloud.** A source of type `s3` or `nextcloud` is a store of data files. The file pickers of
**Plot**, the **Tools** and the data of **Exploit** list it under *Top*, after the folders of the server.

- **Browsing**: it opens on its `root` and lists one folder at a time, when that folder is opened (one S3
  `ListObjectsV2` with a delimiter, one WebDAV `PROPFIND` of depth 1). So a bucket of millions of files is never listed
  whole.
- **Downloading**: adding a file, or a folder (the data files directly in it, not its subfolders), downloads them into
  the cache folder of the server first, with a progress bar.
  - A file already there with the same size and ETag (else modification time) is not downloaded again (*cached* in the
    picker).
  - The pickers then hand over the local copy, read as any other file by the data loaders.
  - Downloads are written under a temporary name, renamed once complete, and locked per file. Two users (or testsuit
    and tsqd) picking the same file download it once, the second following the first one's progress.
- **Cache space**: a sync that would leave less than `cache.reserve` free in the cache folder is refused before
  downloading anything. A cached file not used (synced, plotted, extracted, run on) within its source's `retention`
  (default `90d`) is removed, at the start and then daily.
- All their fields are declared in `testsuit.toml` (nothing is asked to the user); the browser only names the source.

**Folders mounted by a cloud client.** A file of such a folder (Nextcloud's virtual files on Windows, a file not yet
downloaded) may fail at its first read with `[Errno 22] Invalid argument`.

- It is then copied into the same cache folder (under `_mounted`, with the same lock, partial file, and size and
  modification check; removed once unused for 90 days) and read from there.
- Plot shows such a file as a *local copy*. Plot and Extract warn once the copies of the inputs pass 500 MB.
- Then keep that folder on the device (Nextcloud: *Always keep on this device*), or declare it as a file source.

```toml
[cache]
folder = "/data/testsuit-cache"    # default: ~/.cache/testsuit/sources (%LOCALAPPDATA%\testsuit\sources)
reserve = "2GB"                    # free space kept (default 1GB)

[sources.lab-s3]
type = "s3"
label = "Lab S3"
endpoint = "https://s3.lab.example.org"   # empty: AWS
region = "eu-west-1"
bucket = "recordings"
root = "campaigns/2026"            # the prefix the picker opens on (default: the whole bucket)
access_key_file = "/run/secrets/s3_access"
secret_key_file = "/run/secrets/s3_secret"
retention = "30d"                  # 90d by default; m, h, d or w

[sources.team-cloud]
type = "nextcloud"
url = "https://cloud.example.org"  # or a WebDAV folder URL (…/remote.php/dav/files/<user>)
root = "/Shared/recordings"
user_file = "secrets/nc_user"
password_file = "secrets/nc_app_password"
verify_tls = true                  # default true
```

Fields: `s3` `endpoint, region, bucket, root, access_key, secret_key, verify_tls, retention`; `nextcloud` `url, root,
user, password, verify_tls, retention`.

**Behind the one port:**

- the UI under `/ui/`, the app's own API under `/app/`, the exploit mode under `/x/`;
- the REST API of tsqd under `/seq/` (passed through, its event stream included). tsqd itself listens on `127.0.0.1`
  only.

The exploit mode runs the user's own code and reads any file of the machine. So it (and *Stop*) answers only requests
made on that machine, never one through a reverse proxy (`X-Forwarded-For`, `Forwarded` or `X-Real-IP`), unless
`exploit.remote`. Other browsers get the sequencer's tabs only. With the exploit mode on too, its pickers also offer the
data of the sequencer's runs.

### Behind a reverse proxy

Only the one port of `ui.listen` is put behind the proxy (keep it on `127.0.0.1` when the proxy runs on the same
machine). The proxy brings TLS, and the authentication of the users when testsuit's own login is off (without
`[auth]`, testsuit has none; with it, give `ui.public_url`: the login comes back to `<public_url>/app/auth/callback`).
What to know:

- **Sub-path**: every URL the UI uses is relative, so it works under any sub-path. Either the proxy strips it (nginx
  `proxy_pass http://127.0.0.1:8650/;` with the trailing slash), and nothing is to set; or the proxy passes it on, and
  `ui.base_path` names it (`"/testsuit"`: testsuit then answers under `/testsuit/...`, and redirects anything else to
  `/testsuit/ui/`).
- **Live updates** are Server-Sent Events (`/seq/events`), no websocket: no `Upgrade` to pass on. The proxy must not
  buffer them: testsuit sends them with `X-Accel-Buffering: no` (nginx honours it); for others, turn buffering off
  for that path, and give it a read timeout above 15 s (tsqd sends a keep-alive every 15 s).
- **Uploads**: a datapack or campaign posted from the UI can be large: raise the proxy's limit (`client_max_body_size`
  of nginx, 1 MB by default).
- `ui.public_url`: the URL users open (`"https://lab.example.org/testsuit"`), which `testsuit` and `testsuit status`
  print and the Configuration tab shows.
- `ui.trusted_proxies`: the addresses of the proxies (`["127.0.0.1"]`) whose `X-Forwarded-For` and
  `X-Forwarded-Proto` testsuit believes (the client's address and `https` in its logs and redirects).
- `exploit.remote = true`: the exploit mode (and *Stop*) for the users of the proxy too, not only on the machine
  itself. It runs code as the user testsuit runs as, on that machine: only behind a proxy that authenticates them.
- **The `tsq` command line** reaches tsqd through the same URL: `tsq --server https://lab.example.org/testsuit/seq`
  (with the credentials the proxy asks, in the URL or a `.netrc`; with testsuit's login on, an access token in
  `$TSQ_TOKEN`).

nginx, the proxy passing the sub-path on:

```nginx
location /testsuit/ {
    proxy_pass http://127.0.0.1:8650;          # no trailing slash: /testsuit/... reaches testsuit as is
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 1h;                     # event streams stay open
    client_max_body_size 2g;                   # datapacks posted from the UI
    auth_basic "testsuit";                     # or your SSO; or nothing, with testsuit's own login ([auth])
    auth_basic_user_file /etc/nginx/testsuit.htpasswd;
}
```

```toml
[ui]
listen = "127.0.0.1:8650"
browser = false
base_path = "/testsuit"
public_url = "https://lab.example.org/testsuit"
trusted_proxies = ["127.0.0.1"]
```

Apache (`mod_proxy_http`): `ProxyPass /testsuit/ http://127.0.0.1:8650/testsuit/ flushpackets=on` and
`ProxyPassReverse` alike, `RequestHeader set X-Forwarded-Proto https`, with the same `testsuit.toml`. To serve it at the
root of a host instead, leave `base_path` out and proxy `/` to `http://127.0.0.1:8650/`.

**Logs.** Both are in the user's configuration folder, and never fill the disk:

- `testsuit.log`: what each launch did. It stays under 256 kB.
- `tsqd.log`: what tsqd printed. It rolls at midnight and keeps `[log] keep` (30 days by default) of old ones. The logs
  of a run go with its run folder (`sequencer.storage.retention`).
- Read them when a launch from a shortcut, which shows no console, seems to do nothing.
- The Configuration tab lists both (`tsqd.log` with the sequencer mode): a click on one shows its end, live, to admins.

**When tsqd ends by itself**, `testsuit.log` and the banner of the UI say why: its exit code and its error. Exit code 2
means tsqd could not use its configuration, for instance a storage folder it cannot create. The banner links to
`tsqd.log`.

**A lab that does not load** (its inventory missing, a class lacking a command of its role...) does not stop tsqd:

- a banner shows the error;
- no run starts until the lab is fixed and reloaded (its **Reload the lab** button);
- the lab's Editor stays usable to fix it.

**Opening the browser on Linux.** `testsuit` (and `tsq view`) open the browser with the desktop's own openers
(`$BROWSER`, `xdg-open`, `gio open`, then the usual browsers).

- They run without the conda environment's folders on their `PATH`: the `gio` of a conda environment has no handler for
  web pages (it printed `gio: <url>: Operation not supported` and no browser opened).
- What the openers print goes to the log. When none opens a browser, the command says to open the address by hand.

To use testsuit without cloning it, install straight from GitHub (add `@<tag>` to pin a version):

```bash
pip install "testsuit @ git+https://github.com/laurentmldev/testsuit.git"
```

## Loading data in Python

The data loaders (the file managers of `testsuit.datatools.DataFileMgrs`) give the parameters of a data file as
pandas objects indexed by dates in seconds since epoch, for a script or a notebook of your own. `FolderParamMgr`
opens a file of any format (HDF5, CSV, TDMS, MDF, DXD, UDBF, the formats of plugins...), a folder of them (read as a
whole) or a list of those:

```python
import pandas as pd
from testsuit.datatools.DataFileMgrs.FolderParamMgr import FolderParamMgr
from testsuit.misc.MonitorProgress import MonitorProgress

mgr = FolderParamMgr("recording.h5")
print(mgr.getFieldNames())                     # the parameters found, as "<file>::<parameter>"
params = mgr.findParams("Motor.*Temp", monitorProgress=MonitorProgress(name="load"))  # a regex of the parameters
df = pd.concat(params, axis=1)                 # one DataFrame, a column per parameter
df.index = pd.to_datetime(df.index, unit="s")  # optional: datetimes instead of seconds
```

`testsuit.datatools.datatoolbox.loadDataframeFromFile("recording.h5", "Motor.*Temp")` does the same in one call (and
merges a parameter found in several files of a folder). To plot data by hand, use the Plot page of
[the testsuit app](#the-testsuit-app).

## Plots

Figures (the Plot page, mexploit `plot*` checks, sequence timelines) are drawn by a plot backend:

| Backend | mexploit / exploit_runner report |
|---|---|
| `plotly` (default) | interactive figure (zoom, hover, 3D rotation), or `svg`/`png` with kaleido |
| `matplotlib` | SVG (`figure_format: png` also works) |

Pick the backend:

- **Per check**: `rendering_engine: matplotlib` in the test suite YAML.
- **Per run**: `mxp --plot-backend matplotlib` / `exploit_runner --plot-backend matplotlib`, or the
  `PLOT_RENDERING_BACKEND` environment variable.
- **The figure format** works the same way: `figure_format`, `--figure-format`, `PLOT_FIGURE_FORMAT`.
- The Plot page always draws with plotly.

**Reports with plotly figures:**

- The exploit_runner HTML report stays a single file that works offline. Plotly figures are stored as gzipped plotly
  JSON and drawn by plotly.js, which the report then embeds once (about 2 MB). Reports made with matplotlib only don't
  embed it.
- In mxp's own `pytest_report.html`, each plotly figure is drawn in a frame by a page of `pytest_report_files/`, which
  shares one copy of plotly.js.

Another library can add its own backend with `testsuit.datatools.plotBackends.register_plot_backend()`.

## Writing criteria

The checks run on test results are mexploit test suites: YAML files of entries, each running a criterion (a `crit_*` function, built in or from a plugin) with its fields. Each criterion declares its fields (a Pydantic model), so the tools know what a test run may contain:

| Tool | What it does |
|---|---|
| `mxp describe` | every criterion a test run can use, with its help and the JSON Schema of its fields; the helpers of expressions |
| `mxp lint` | checks a test run without running it: fields, expressions, computed parameters, parameter names against data (`--auto`: with the keys of its test definition) |
| `mxp utest` | unit tests of a test run: small data cases (`criteria_utests/<scenario>/utests.yml`), each with the status every check must give, and the coverage of each check |
| `testsuit` | [the testsuit app](#the-testsuit-app), its exploit mode, on a folder (`--folder`, `exploit.folder`, else the folder opened last; *Change folder…* opens another one). See below. |
| `mxp vscode` | sets up VSCode with no extension of its own: schemas for completion and validation, unit tests in the Testing view, tasks for lint (Problems view), utest and edit |

**In the testsuit app**, the exploit mode gives:

- the **criteria editor** in the browser (the *Edit* subtab of **Criteria**): completion of the criteria, fields,
  helpers, parameters and keys; problems as you type; the unit tests with their matrix and coverage; the data of the
  cases as tables and plots; the exploit_runner configurations, as a form (the path of each session picked in the tree of the
  workspace folders: a test run, or a folder holding test runs; the optional settings offered) or as YAML;
- its *Run* subtab, which runs exploit_runner on:
  - test runs: folders, single `*.mexploit.yml` files or exploit_runner configurations, summed up in the page with
    their sessions to pick, their full details in a dialog;
  - dictionaries, and keys explored and set by hand (those the test runs read and no dictionary gives a value, defining
    them nowhere or leaving them empty, are required);
  - data picked in the page, for every session or specialized per session;

  each run then downloads whole as a zip (logs, results, computed params HDF5 files), and its folder opens in the file
  manager when the page runs on the machine of the workspace;
- **Plot**, to plot the parameters of data files by hand (2D or 3D, a style per trace, exports to PNG, HTML and CSV);
- the tools, each a top-level tab of its own:
  - Extract, to write parameters of data files or databases to HDF5, CSV or a database (InfluxDB, ClickHouse), through
    a chain of offsets, downsampling and filters, with derived parameters;
  - Inspect, their statistics;
  - Delete DB data;
  - Grafana datasource, a datasource of a database in Grafana.

It is also in the sequencer mode: criteria on the Datapacks tab and, with the exploit mode off, an Exploit tab with its
subtabs Criteria (exploit_runner), Plot and Tools, on the data of its runs.

**Test suite files are Jinja templates**, rendered before they run:

- a value can be a key of the test's dictionaries (`max: "{{ train.speed_limit_mps }}"`);
- a shared part can be included (`{% include "limits.inc.yml" %}`);
- a loop can apply the same checks to several parameters (`{% for p in train.monitored %}`).

The tools above render them too, and report each problem on the line where it is written
([examples](src/testsuit/exploit/README.md#templating-with-jinja-keys-includes-and-loops)).

- An unknown field in a test run is a warning when it runs, in its log and in the exploit_runner report. It will be an
  error in a next version.
- The [exploit README](src/testsuit/exploit/README.md#writing-test-runs-describe-lint-and-unit-tests) tells more.
- [examples/toytrain](examples/toytrain) has unit tests for its criteria, every check covered.

## Datapacks

The `datapack` command builds the input files of every slot of a test setup and packs them in a zip.

- A **test definition** names a setup and its configuration.
- The **setup** declares:
  - data repositories (datasets imported by importers such as `git`);
  - slot classes, with their input files;
  - configurations listing the slots, each bound at run time to a lab component by the test sequencer.

```yaml
# testdef.yml
id: toytrain_max_speed
name: Max speed
setup_file: ../../setup/toytrain_setup.yml
setup_config: sim_bench
dictionaries: [scenario.yml]
```

**Input files** are Jinja2 templates (`{{ train.speed_limit_mps }}`, `{% include "x" %}`, loops, filters), rendered with
keys from YAML dictionaries.

- Order: setup dictionaries first, then imported datasets, then test definition dictionaries, each overriding the
  previous ones.
- A key can reference other keys (`output_dir: "{{ testdef.path }}/../datapacks"`).
- An undefined key is an error.

**The zip** follows the BagIt layout:

- `data/<slot>/input/` holds the generated files;
- `datapack.yml` records what they were built from, and which keys each file used;
- `context.yml` holds every resolved key, so a datapack can be used without its dictionaries.

**Options:**

- `datapack --setup-config <name>` uses another configuration of the setup than the test definition's, for example to
  build the same test for another platform.
- `datapack --verify <zip>` checks its checksums.

**Beyond one test definition:**

- **Campaigns**: a file `<name>.campaign.yml` lists test definitions to generate with the same version of every dataset
  and to run together. `datapack <name>.campaign.yml` builds all their datapacks, and the sequencer runs them as one
  campaign run with a synthetic report.
- **Requirements**: test definitions and checks can list the requirements they verify (`reqs`), from a YAML file of the
  tests repository or any requirements tool through a plugin. `reqs matrix` builds the coverage matrices of tests,
  results and campaigns; `reqs uncovered` lists what no test covers
  ([sequencer README, section 10.3](src/testsuit/sequencer/README.md#103-requirements-coverage)).
- **Description document** (`description_file`): a Markdown file rendered with the keys. Its pictures, linked files and
  includes (Markdown, text, PDF, Word, Excel, PowerPoint, local or on the web) travel in the datapack, and are shown on
  the Datapacks and Run pages and in the run report
  ([datapack README](src/testsuit/datatools/datapack/README.md#description-document)).
- **Test plan**: before generating anything, **Test plan…** on the Datapacks page gives the test plan of a test
  definition, an HTML page to review or send (its SHA-256 shown on download). It holds its description, logical
  configuration, inputs, pipeline, criteria with their checks, requirements and baseline
  ([sequencer README, section 10.5](src/testsuit/sequencer/README.md#105-reviews-and-exported-reports)).

**More:**

- `examples/toytrain/datapack` is a complete example.
- To have an AI write a test definition from a test specification, give it
  [docs/ai/testdef_prompt.txt](docs/ai/testdef_prompt.txt), followed by the specification, the lab roles and, when there
  is one, the setup to reuse (the prompt lists its inputs).
- The [datapack README](src/testsuit/datatools/datapack/README.md) gives the usage, the file formats and the
  architecture.

## Repository layout

```
ui/                     the web UI (React, TypeScript): npm run build writes it into src/testsuit/app/ui
src/testsuit/           the installable package
  datatools/            load data files into pandas, convert to HDF5, push to a DB
    plotBackends/       matplotlib and plotly drawing of plotHelpers' figures
    DataFileMgrs/       one reader per file format (Csv, Tdms, Mdf, Dxd, Udbf, H5, InfluxDb, Clickhouse)
    datapack/           datapack generation: YAML dictionaries, Jinja2 templates, BagIt zip
  reqs/                 requirements coverage: sources and their backends (plugins), links, snapshots, matrices
  exploit/              checks of recorded data, see its README
    mexploit/           YAML scenario checks (corridors, sequences, computed params, plots) run through pytest
    runner/             runs mexploit over test sessions and builds HTML reports
  app/                  the testsuit app: testsuit command, testsuit.toml, its server (one port, the web UI built from ui/), the tsqd it starts
  sequencer/            test sequencer: tsqd daemon, REST API, run engine, Editor (tsq command line in cli/)
  misc/                 logging, progress reporting, file helpers
  cli/                  command-line tools (see below)
docs/diagrams/          PlantUML figures of the READMEs (sources and rendered SVG)
docs/ai/                prompts for AI tools: testdef_prompt.txt writes a test definition from a specification
examples/toytrain/      the example project: a toy train's test environment (library extending testsuit, sequencer configuration)
tests/                  pytest suite (*_t.py)
  etc/                  input data, scenarios and configs used by the tests
  ref/                  reference outputs the tests compare against
```

## Command-line tools

Installing the package puts these commands on your `PATH`. Each prints its full usage with `--help`, for example `data2h5 --help`. They can also be run as `python -m testsuit.cli.<name>`.

| Command                  | Purpose                                                           |
|--------------------------|-------------------------------------------------------------------|
| `data2h5`                | extract parameters from data files or folders into an HDF5 file   |
| `data2db`                | push parameters from data files into a database (InfluxDB, ClickHouse); also the Extract tool of the app, which writes HDF5, CSV or a database |
| `extract_data_any`       | decode raw bit fields into parameters from a JSON/YAML config (example: `examples/config_extract_data_any.json`) |
| `extract_data_flags`     | extract flag values described in a YAML file                      |
| `apply_clock_correction` | shift timestamps of a folder of data files                        |
| `testsuit`               | [the testsuit app](#the-testsuit-app): the web UI, with its exploit and sequencer modes (`testsuit status`, `testsuit stop`) |
| `mxp`                    | run a mexploit test run folder against data folders; `mxp describe`, `mxp lint`, `mxp utest`, `mxp vscode` help to write and test test runs ([Writing criteria](#writing-criteria)) |
| `exploit_runner`         | run mexploit over whole test sessions from a YAML config          |
| `tsdata`                 | [Inspect and Extract](#tsdata) of the app, from the command line: parameters of files and databases, statistics, HDF5 or CSV output |
| `datapack`               | generate a datapack from a test definition file                   |
| `reqs`                   | requirements coverage: browse the requirements sources, coverage matrices of tests, results and campaigns, uncovered requirements |
| `tsq`                    | test sequencer client: submit datapacks, follow runs, manage the lab (`pip install "testsuit[sequencer]"`) |
| `tsqd`                   | test sequencer daemon: queue, lab locks, runs, REST API (its web UI: the sequencer mode of `testsuit`, which starts it) ([sequencer README](src/testsuit/sequencer/README.md)) |
| `evalfile`               | render a Jinja2 template file with keys from YAML dictionaries    |

**HDF5 files written** (`data2h5`, `apply_clock_correction`, `extract_data_any`, `extract_data_flags`, the Extract of
the Exploit pages):

- Each parameter is a dataset of its group, whose `TimestampRef` attribute names its timestamp (index) dataset.
- The parameters of a group whose timestamps are exactly the same (same values, same type) share one timestamp
  dataset. A timestamp that differs gets its own (`<name>`, else `<name>_2`, `_3`…).
- The comparison hashes and reads the data by chunks, so it holds for files of several GB.
- Appending rows to a parameter keeps it on a shared timestamp only while its other parameters get the same rows.
- The group keeps the list of its timestamp datasets (`IndexDatasets`), and each timestamp dataset its user count and
  hash (`IndexUsers`, `IndexDigest`).

**Secrets.** Wherever a password or a token is given (the `token` of an InfluxDB config file, the `password` of a
ClickHouse one, `data2db --token`, the credentials of a requirements source), it can be a reference rather than the
secret itself:

- `env:<VARIABLE>` reads an environment variable;
- `file:<path>` reads the content of a file, such as a Docker or Kubernetes secret (`token: file:/run/secrets/influx_token`).
  Trailing white space is dropped. A relative path is relative to the config file, or to the current folder on the
  command line.

The sources file of the requirements accepts references only.

## Using the library

```python
from testsuit.datatools.datatoolbox import loadDataframeFromFile
from testsuit.exploit.mexploit.mexploit import mexploit

# run the checks of a scenario folder on a data folder, results written to out/
dfs = loadDataframeFromFile("tests/etc/data/csv/flags.csv", ".*")  # one DataFrame per parameter

rc = mexploit("tests/etc/mexploit/scenarii/mxp_OK_main_functions", "tests/etc/data", "out/", force=True)
```

The test runs under `tests/etc/mexploit/scenarii/` are working examples of every check type. The [exploit README](src/testsuit/exploit/README.md) gives the usage of `mxp` and `exploit_runner`, the test run and configuration formats, and the architecture.

## Running the tests

```bash
pip install -e ".[dev]"
pytest          # runs tests/*_t.py
pytest -n auto --dist loadfile   # the same on every core (pytest-xdist), as CI does: about 4x faster
ruff check .    # catches runtime errors such as undefined names
```

CI (`.github/workflows/tests.yml`) runs the same lint, the tests on Python 3.10 and 3.12, and a package build, on every pull request.

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to add a file format, a mexploit check or a script, and how another library can register its own formats, criteria and report logo.

## License

Copyright (C) 2026 Laurent Millet-Lacombe.

testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version. It is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See [LICENSE](LICENSE) for the full text.

The AGPL also covers network use: if you run a modified tsqd for other people, you must offer them its source code. The web UI links to the source from its top bar; point that link at your own copy if you change the code.

Every source file starts with the license notice (see [CONTRIBUTING.md](CONTRIBUTING.md#license-notice)). The vendored libraries under `src/testsuit/exploit/runner/report_libs/` keep their own licenses.
