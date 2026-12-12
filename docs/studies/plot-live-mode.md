# Feasibility study: a Live mode for the Plot page (databases, growing CSV files)

Status: study, nothing implemented. December 2026.

## 1. The ask

The Plot page of the exploit mode (`Exploit/Plot`, `src/testsuit/exploit/editor/plots.py` and
`ui/src/plot/PlotPage.tsx`) should be able to follow data while it is being written, when its input is:

- a database source added with **Database…** (InfluxDB 3, InfluxDB 2, ClickHouse);
- also, if the processing cost stays reasonable, a local CSV file that is appended to, rows strictly in
  chronological order.

Some delay and buffering is acceptable to keep the view fluid without querying the database too often. The
refresh rate is 2 Hz by default, and its maximum is set in `testsuit.toml`.

**Verdict: feasible, with a moderate effort (about 7 to 9 days for databases and CSV, or about 2 days for a
rough first version).** The current code has most of the pieces (database loaders that filter on a time range,
a page that redraws with `Plotly.react` while keeping the zoom). What is missing is an incremental path:
today every redraw reloads each field from the start of time, and the cache of loaded fields never sees new
rows of a database.

## 2. How the Plot page works today

1. The page posts the whole plot spec (`sources`, `traces`, options) to `POST /plot/figure`, debounced
   250 ms after each change (`PlotPage.tsx`, the `specText` effect).
2. `PlotData._build` opens the sources (`FolderParamMgr` on each path; for a database, the path is the
   temporary description file `*.influxdbV3.yml` / `*.influxdbV2.yml` / `*.clickhouse.yml` written by
   `ExtractJobs.database`), loads each field with `loadParams` **without a time range**, decimates each
   series to `maxPoints` (100k by default, min/max per bucket), builds a plotly figure and returns it as
   JSON.
3. Loaded fields are cached in memory (`_params`, 2 GB at most), keyed by `(path, mtime)` of the sources.
   - For a database the key is the description file, whose mtime never changes, so **new rows are never
     seen** until the input is picked again.
   - For a CSV file the mtime changes at each append, so the next redraw **reopens and reparses the whole
     file**.
4. The page applies the answer with `Plotly.react(..., layout with uirevision)`, so zoom and pan survive a
   redraw. The page has no timer: it redraws only when the spec changes.

What each database loader does per `loadParams` call (`InfluxDbFileMgr.py`, `ClickhouseFileMgr.py`):

| Loader | Queries per field | Time range in the query | Connection |
|---|---|---|---|
| InfluxDB 3 | one `COUNT(*)`, then `LIMIT 200000 OFFSET n` pages (one field per batch) | yes, to the µs (`time >= / <=`) | opened, then `close()` at the end of the call |
| InfluxDB 2 | one Flux `count()`, then pages of 10 000 (all fields in one filter) | yes (`range(start, stop)`) | kept by the manager |
| ClickHouse | one `count()`, then pages of 1M rows, one field at a time | yes, on the raw timestamp column (uses the ordering key) | opened, then `close()` at the end of the call |

So a time cursor can already be passed as `minDateSec`. But each call costs a count query plus at least one
fetch query per field, and for InfluxDB 3 and ClickHouse a new connection. That is fine for a one-off
extraction, and too much at 2 Hz.

## 3. Proposed design

### 3.1 Polling, with a shared live buffer on the server

The page polls a new route at its refresh rate. The server keeps a **live buffer** per live field and
answers with only the points added since the page's last cursor.

```
page  ──POST /plot/live {spec, window, cursors}──▶  LiveBuffers ──(at most max_rate per source)──▶ DB / CSV
page  ◀── {traces: [{id, x[], y[], reset?}], cursors, lag, throttled} ──
page: Plotly.extendTraces(gd, {x, y}, indices, maxPointsInWindow)
```

I recommend polling over a server push (SSE or websocket):

- It fits the rest of the Plot page and of `server.py`, which are request and answer (there are no
  websockets; SSE is only used by the sequencer's event stream).
- Back pressure comes for free: a slow page or a slow database just polls less often, and a hidden tab
  stops polling.
- The work of the server is bounded by the throttle below, whatever the number of open pages.

### 3.2 Incremental fetching with a time cursor

For each live field, the buffer keeps `cursor` = the latest timestamp received (the time of the data, never
the wall clock of the server: the clocks of the database and of testsuit may differ).

- Each fetch asks for `time > cursor - lateness`, where `lateness` is a small overlap (default 2 s) that
  catches rows written a little out of order, which InfluxDB and ClickHouse ingestion can do. Rows already
  held are dropped by timestamp when merged. No upper bound (`maxDateSec = None`).
- At start, or after a reset, the first fetch is `time >= now_db - window`, where `now_db` is the latest
  timestamp in the table (one cheap `max(time)` query), so a table with no new data still shows its last
  window.
- The buffer keeps only `window` of data (default 5 min, picked in the page) and trims the older rows. Its
  memory is bounded by window × rate of the data, and counts in the 2 GB of the Plot cache.
- A per-fetch row cap (`live_max_rows`, default 200 000) protects the server from a field that suddenly sends
  a burst. Past it, the fetch keeps the most recent rows and the trace is marked as truncated.

### 3.3 A lighter live path in the database loaders

To keep each poll small, add an optional fast path to `ADatabaseFileMgr`, for example
`loadSince(params, sinceSec, maxRows) -> dict[param, DataFrame]`, used only by the live buffer:

- **No count query** (only used for progress bars) and **no paging**: one `SELECT ... WHERE time > cursor ORDER BY time LIMIT maxRows`.
- **The connection is kept open** between polls (InfluxDB 3 and ClickHouse close it today), and closed when
  the live session ends or after it has been idle for 30 s.
- **One query for the fields of the same table**: InfluxDB 3 already builds `UNION ALL` (its batch size is
  forced to 1 today), InfluxDB 2 already filters every field in one Flux query, and ClickHouse can use
  `paramNamesKey IN (...)` for the long (name, value) layout, or several columns of one `SELECT` for the
  wide layout.
- The table list and schemas are fetched once per live session (InfluxDB 3 caches them already).

The existing `loadParams` stays as it is for the first load and for Extract.

### 3.4 Load on the database

With the throttle (§3.5) and the fast path, the load of one live page at 2 Hz is:

| | Today's `loadParams`, 8 fields | Fast path, 8 fields of one table |
|---|---|---|
| Queries per poll | 16 (count + fetch per field), plus 1 connection | 1 (or 1 per table) |
| Queries per second at 2 Hz | about 32 | 2 |
| Rows per poll | all of history (no range) | the rows of the last 0.5 s, plus the overlap |

Each poll is a range scan on the most recent rows, which both engines answer from their time index:
InfluxDB partitions by time, and ClickHouse prunes on its ordering key **if the timestamp column is in
it**. A ClickHouse table whose `ORDER BY` does not start with the time (or with the name, then the time)
makes every poll a full scan. The page should warn about it, using `system.tables.sorting_key`.

Several pages following the same field share one buffer. The key is the database identity (the content of
the description file: type, host, database, table), not the path of the temporary file, which differs per
user. Access is already checked when the description file is made, but the key should include the user's
access to the declared source anyway, so that sharing never shows a user data their roles do not allow.

### 3.5 Refresh rate and throttling

- The page offers rates up to the configured maximum (for example 0.2, 0.5, 1 and 2 Hz), defaulting to
  `min(2, max_rate)`.
- The server enforces the maximum whatever the page asks: one fetch at most every `1/max_rate` s per source.
  A poll that comes sooner gets the buffer as it is, marked `throttled`.
- Fetches never overlap: one in flight per source, and the polls that come meanwhile wait for its result.
- If a fetch takes longer than the period, the next one waits for the period after it ends (the rate adapts
  down). If the database fails, the buffer keeps its data, the page shows the error, and the retries back
  off (1, 2, 4… up to 30 s).
- The page stops polling while its tab is hidden (`document.visibilityState`), and resumes with its cursors.

The delay the user sees is about one period, plus the query time, plus the database's own ingestion delay.
At 2 Hz on a local network that is well under a second. The page shows it as "updated N s ago".

### 3.6 Live CSV files (appended, rows in chronological order)

This is feasible with a **byte cursor** instead of a time cursor, and the cost is then proportional to the new
rows, not to the file size:

- The buffer remembers the file's inode, size and byte offset after the last complete line. Each poll
  `stat`s the file. If it has not grown, there is nothing to read. If it has grown, it reads from the offset
  up to the last `\n` (a line being written is left for the next poll) and parses those bytes with
  `pd.read_csv(io.BytesIO(chunk), header=None, names=<the header>, usecols=…)`, using the same separator,
  date parser and float precision as `CsvFileMgr.loadParams`.
- The header, separator and date format are read once, when the source opens.
- If the file shrinks or its inode changes (truncated or rotated), the buffer resets: it reads again the end
  of the file that covers the window.
- If a row's time is earlier than the cursor, which breaks the chronological assumption, it is dropped and
  the trace shows a warning. Rows are never reordered.
- First load: to avoid parsing a large file only to keep its last minutes, the reader seeks back from the
  end in blocks until it holds `window` of data.
- Only the plain CSV loader (`CsvFileMgr`, the "Generic" variant) is supported. The variants that rewrite
  or skip lines (`CsvFileMgrInfluxDb` and the others, `prepareFile`) would declare `LIVE = False` and the
  Live toggle stays off for them.
- The `(path, mtime)` cache key of `PlotData._open` must not reopen a live CSV source at each append: live
  sources are keyed by path only, and their buffer handles growth.

Costs: one `stat` per poll (negligible), and parsing only the appended bytes. At 2 Hz this costs about the
same as the writer's own output rate. A file on a network or cloud-mounted folder (the `mounted_copy` case)
cannot be followed reliably and is refused in Live mode.

Other formats that grow while written (TDMS, MDF, HDF5) are out of scope: their loaders read indexes or
footers that are only complete once the file is closed.

### 3.7 Computed (derived) parameters in Live mode

The Plot page has no computed parameters today: only Extract has them (`compute_derived` in `extract.py`:
an expression on other parameters, on the times of the first one, the others interpolated linearly). If the
Plot page gets them, keeping them live is reasonable, on three conditions:

- **Computed on the new points only.** An expression evaluated point by point (`a * 2 + b`, `t`) gives the
  same values on a chunk as on the whole series. So each poll evaluates it on the new rows of its base
  parameter and appends the result to its own buffer. The cost is negligible next to the query.
- **Held back to a watermark.** The other parameters are interpolated at the base's times, which needs a point
  of each one *after* that time. A computed point is therefore produced only up to the oldest of the cursors
  of the parameters it reads. Points after that are computed at the next poll, once the slowest parameter has
  caught up. Without this, the latest points would be NaN, or extrapolated wrongly, and never corrected. The
  lag of a computed trace is the lag of its slowest input.
- **Stateless expressions only, at first.** Anything that depends on the past (filters, moving means,
  integrals, `autoz`, the downsampling of the steps chain) needs its state carried from poll to poll. Each one
  would need an incremental version: a filter keeps its `zi` (scipy `lfilter`), and a moving mean keeps its last
  window. Until then, a trace that needs one stays static in Live mode and says so.

The `lateness` overlap (§3.2) can rewrite a few points that were already computed. They are computed again
for that overlap and replace the old ones, as for the raw parameters.

Effort: about 1 day on top of option B, once the Plot page has computed parameters. Adding computed parameters
to the Plot page itself, reusing Extract's expression and checks, is a separate piece of work of about 1.5 to
2 days.

### 3.8 What the page shows

- A **Live** toggle in the figure toolbar, enabled when at least one source can be followed (a database, or
  a plain local CSV file). Traces from other sources stay static in the same figure.
- **Window** (1 min, 5 min, 15 min, 1 h) and **Rate** (capped by the configuration).
- **Follow**: the x axis slides with the newest data. Zooming or panning pauses following, and the data keeps
  coming in. A **Follow** button resumes it (the same idea as "follow running" on the run page). The zoom
  survives updates thanks to the existing `uirevision`.
- **Pause / Resume**, and a status line: the last update and lag, "throttled", an error with its retry delay,
  and the number of points per trace.
- Rendering: `Plotly.extendTraces` with a `maxPoints` per trace that matches the window keeps the cost
  constant. When a window holds more points than `maxPoints`, the server sends a decimated snapshot (`reset`)
  instead of a delta, about every 10 s, so peaks stay visible.
- Exports (PNG, HTML, CSV) use the current window as it is shown.
- **3D**: live 3D trajectories are possible with the same deltas, but I'd leave them for later. The first
  version would be 2D only.
- The vertical offset `autoz:XXs` takes the mean of the first XX s *of the window*, so it would drift as the
  window slides. In Live mode it should be computed once on the first data received, then frozen.
- The **time:** option (another field as the time) is not supported by the database loaders already, and for
  a live CSV file it stays the file's own time column.
- New strings go through i18n, for every language of `ui/src/locales`.

### 3.9 Configuration (`testsuit.toml`)

A new `[plot]` table (a `PlotSettings` model in `app/config.py`, next to `ToolsSettings`):

```toml
#[plot]
# The Live mode of the Plot page (databases, appended CSV files): false hides its toggle and the server refuses
# /plot/live (a lab that does not want the databases polled). Default: true.
#live = true
# The highest refresh rate the page may ask for, in
# refreshes per second (the server holds every source to it, whatever the number of pages). Default: 2.
#live_max_rate = 2.0
# The rate the page starts with (at most live_max_rate). Default: 2.
#live_rate = 2.0
# How far back rows are read again at each refresh, for rows written a little late or out of order. Default: 2s.
#live_lateness = "2s"
# The longest window the page may follow. Default: 1h.
#live_max_window = "1h"
# The most rows read at one refresh of a source (a burst past it keeps its latest rows). Default: 200000.
#live_max_rows = 200000
```

It would be documented in the commented sample `src/testsuit/app/samples/testsuit.toml` and in
`testsuit-local.toml`, which the Windows portable installer bundles (`installer/portable/build.sh`). Only
`live` and `live_max_rate` are strictly needed for the ask. The others can wait and use these defaults.

`live = false` turns the feature off entirely: the page reads it from the app info it already loads (the same
way the Tools tab reads `[tools] enabled`) and does not show the Live toggle, and `/plot/live` answers 403, so
an old page or a script cannot poll anyway. A per-source opt-out (`live = false` in a `[sources.<name>]`
table, for a production database that must not be polled) costs little more and could come with it.

### 3.10 Data model and documents

- The plot spec, which the page keeps in localStorage, gains `live: {on, window, rate}`. Specs saved before
  load with Live off.
- New routes: `POST /plot/live` (one poll), `POST /plot/live/stop` (releases the buffers and connections).
  The page also stops polling on unload, and buffers idle for 30 s are released anyway.
- To keep in step when it is implemented: the README (Plot page, configuration), `src/testsuit/exploit/README.md`
  (Plot page section), the `[plot]` rows and the `/plot/...` routes of `src/testsuit/sequencer/SPEC.md`, and
  both sample configurations. The testdef prompt (`docs/ai/testdef_prompt.txt`) is not affected: test
  definitions do not change.

## 4. Options and effort

| Option | What it gives | Effort |
|---|---|---|
| **A. Rough version** | A timer in the page re-posts `/plot/figure` with a `[now - window, ∞)` range and skips the cache for database sources. No incremental fetching, a full figure each time, and the existing loaders (count + fetch per field). | about 2 days. Load on the database grows with the number of fields and the window, and the whole figure is redrawn each time. Fine for a demo at 0.5 to 1 Hz. |
| **B. Recommended** | §3: live buffers with a time cursor, a fast path in the loaders, the throttle, deltas with `extendTraces`, Follow / Pause, `[plot]` configuration, live CSV. | about 7 to 9 days (below) |

Breakdown of B:

| Work | Days |
|---|---|
| Fast path in the loaders (`loadSince`: InfluxDB 3, InfluxDB 2, ClickHouse; one query per table, connection kept, no count) and tests | 2 |
| `LiveBuffers` in `plots.py`: cursors, overlap and deduplication, window trimming, throttling and one fetch in flight, error backoff, sharing, `/plot/live` routes | 2 |
| CSV tail reader (byte cursor, partial lines, truncation and rotation, reading back from the end) and tests | 1 |
| `[plot]` configuration (on/off switch, rates), validation, the two sample configurations | 0.5 |
| Page: Live toggle, window and rate, `extendTraces`, Follow / Pause, hidden tab, status, i18n | 2 |
| Tests against fake loaders, a smoke test with a CSV file being written, screenshots, README / exploit README / SPEC | 1 to 1.5 |

The main risk is ClickHouse tables whose ordering key does not include the time, which would make each poll a
full scan. The page detects and reports this, but cannot fix it. The rest is ordinary work on code that is
already well structured for it.

## 5. Recommendation

Go with option B, in two steps that can each be merged on their own:

1. Live databases: the loaders' fast path, live buffers, the page, and `[plot] live` and `live_max_rate`.
2. Live CSV files: the byte cursor reader, plugged into the same buffers and the same page.

Option A is worth doing only if a demo is needed within a day or two. It would be thrown away afterwards.
