# TSQ-1: Test sequencer, technical specification

```
Category:   Standards Track (project-internal)
Status:     Describes the implemented system (tsqd, tsq, REST API, the testsuit app's sequencer mode, Editor)
Companion:  README.md (architecture overview, user manual, rationale, examples)
```

## Status of this memo

This document is the condensed, normative description of the testsuit sequencer: its concepts, data model, execution semantics and interfaces. It omits tutorials, rationale, UI detail and examples; those are in [README.md](README.md), referenced as `[R §n]`. Where the two differ, the code is authoritative and the difference is a defect of one of the documents.

## Table of contents

1. Introduction
2. Architecture
3. Configuration
4. Lab model
5. Datapack model
6. Pipeline
7. Template keys
8. Binding, scheduling and locking
9. Run execution
10. Abort and recovery
11. Results
12. Interfaces
13. Extension points
14. Security considerations
15. Known deviations

---

## 1. Introduction

### 1.1 Scope

The sequencer (`tsqd`) accepts **datapacks**, queues them by priority, binds the resources each one needs to free resources of one **lab**, runs the datapack's **pipeline** on them and returns a **results datapack** with a **verdict**. One sequencer instance manages exactly one lab.

### 1.2 Conventions

The key words MUST, MUST NOT, REQUIRED, SHALL, SHOULD, SHOULD NOT, MAY and OPTIONAL are to be interpreted as described in RFC 2119.

`<x>` is a placeholder. `a | b` is an alternative. Durations are written `30s`, `2m`, `15m`, `1h`; sizes `200MB`, `20GB`.

### 1.3 Terminology

The datapack side and the lab side use disjoint vocabularies; a term of one never denotes an entity of the other.

| Datapack side (what a test needs) | Lab side (what exists) |
|---|---|
| **slot**: one resource needed, typed by a role | **component**: one managed element (host, instrument, emulation) |
| **stage slot**: a group of slots to be bound inside one stage, typed by a stage type | **stage**: a named set of components, unit of locking; typed by a **stage type** |
| **ad hoc slot**: a slot in no stage slot | **ad hoc component**: a component in no stage |
| **slot class**: the inputs of a slot, per configuration | **lab role**: abstract set of named commands |
| **setup configuration**: the named set of slots and stage slots | **component class**: implementation of the commands of some roles |
| **test definition**: setup + dictionaries + pipeline | **lab inventory**: stages, components, variables |

Other terms:

- **Run**: one activation of one datapack. Identified by a run id.
- **Campaign**: a list of test definitions generated with the same dataset versions and run together (§5.4). Its runs, submitted together, form a **campaign run** (§9.6).
- **Binding**: the mapping slot → component and stage slot → stage of a run.
- **Phase / step**: units of the pipeline (§6).
- **Verdict**: `succeeded | failed | error` (§9.4).
- **Baseline**: provenance record of a datapack, checked for **conformity** (§5.3).
- **Test plan**: what a test definition will do, as written, before generation (§5.2.2); the run report (§11.2) says what a run did.
- **Sequencer component**: the sequencer host, modelled as an ad hoc component with `transport: local` and `tsq_lock: none`.

---

## 2. Architecture

- A single process, `tsqd`, runs one asyncio event loop. There is no broker and no worker pool; all remote work is I/O-bound.
- State (queue, locks, resource states, history, events) is held in one SQLite database in WAL mode.
- `tsq run --local` executes one datapack in the foreground against the same store and locks as `tsqd`.
- All functionality MUST be reachable from the CLI and the REST API. The web UI is a client of the REST API and the kernel MUST NOT depend on it.
- The web UI is served by the **testsuit app** (`testsuit`, §12.5), not by `tsqd`: its sequencer mode starts `tsqd` as a supervised child process (or uses one at `sequencer.url`) and passes the REST API through under `/seq/`.
- The lab definition and the test definitions are YAML files in git repositories. The sequencer reads them; only the optional Editor (§12.4) writes them.

Modules (`src/testsuit/sequencer/`): `config` (the [sequencer] settings of testsuit.toml), `inventory`, `library` (roles, classes, command resolution), `lab` (git state, reload), `model` (pipeline), `intake`, `store`, `scheduler`, `monitor` (probes, self-test), `engine` (steps, DAG), `sequencer` (run lifecycle), `results`, `transports/`, `api`, `editor*`, `daemon`.

---

## 3. Configuration

The `[sequencer]` table of `testsuit.toml` (the file of the testsuit app: §3 of the app's configuration), located by `--config` of `testsuit`, `tsq` and `tsqd`, else `$TESTSUIT_CONFIG`, else `./testsuit.toml`, else the user's configuration folder; no separate sequencer file nor `$TSQ_CONFIG` exists. The keys below are written by their place in that table, without the `[sequencer]` prefix (`storage.root` is `root` of `[sequencer.storage]`; `listen`, `url` and `restart` are keys of `[sequencer]` itself). An unknown key MUST be refused. Every key has a default; the minimal file sets `lab.folder`. `storage.*` paths are relative to `storage.root`; other relative paths are relative to the file.

| Key | Default | Meaning |
|---|---|---|
| `lab.folder` | REQUIRED | git clone of the lab repository |
| `lab.inventory` | `lab.yml` | inventory file in `lab.folder` |
| `lab.require_tag` | `true` | warn unless the clone is on a clean tag |
| `storage.root` | | base of the storage paths |
| `storage.{incoming, runs, results}` | | queued datapacks, run folders, results zips |
| `storage.database` | `tsq.sqlite` | state store |
| `storage.min_free_space` | | a run MUST NOT be activated below it |
| `storage.max_run_output` | | collected outputs above it end the run in `error` |
| `storage.large_files` | `{threshold: 200MB, mode: zip}` | `mode: zip \| external` (§11) |
| `storage.retention` | `{runs: 30d, results: forever}` | `{runs: <duration>, results: <duration> \| forever}`; `runs` counts from the end of the run, or from when its folder was unpacked again (§11) |
| `listen` (`[sequencer]`; read as `server.listen`) | `127.0.0.1:8640` | REST API: where tsqd listens, and the testsuit app reaches it (`--listen` overrides it) |
| `server.editor` | `true` | enable the Editor |
| `server.workspaces` | `[]` | tests repositories offered by the Editor |
| `queue.default_priority` | `50` | |
| `queue.priority_aging` | `off` | e.g. `+1 per 30 min` |
| `selftest.before_each_run` | `true` | §4.7 |
| `selftest.when_idle` | `true` | §4.7 |
| `selftest.timeout`, `selftest.max_attempts` | `60s`, `3` | |
| `monitor.interval` | `30s` | default probe period |
| `breakpoints.timeout` | `3600s` | how long a pause (§9.7) waits for the operator's answer; then the run ends in `error`. `0` or `off`: no limit |
| `plugins` | `[]` | plugin modules in addition to installed entry points |

`tsq config` MUST print every effective setting with its source (file or default).

---

## 4. Lab model

### 4.1 Inventory

The inventory is an Ansible YAML inventory, read by the sequencer's own loader (Ansible is not a dependency).

- Each group with `tsq_stage_type` is a **stage**; its hosts are the stage's components.
- A host in several stage groups is **shared** by them. A host under `all.hosts` only is **ad hoc**.
- Variable precedence: host > stage group > `all.vars`. A component shared by stages receives only group values its stages agree on.
- Variables MAY be nested or written with dotted names (`a.b: v` ≡ `a: {b: v}`); levels merge key by key. `tsq_*` variables MUST be given whole.

Sequencer variables (prefix `tsq_`, plus the standard `ansible_host`, `ansible_user`, `ansible_port`, `ansible_ssh_private_key_file`):

| Variable | Level | Semantics |
|---|---|---|
| `tsq_stage_type` | group | makes the group a stage of that type |
| `tsq_extends` | host | the component class (or another host) it extends. Default `linux_system` |
| `tsq_role` | host | its role, when the class supports several roles or none |
| `tsq_commands`, `tsq_status`, `tsq_selftest`, `tsq_collect` | host, group | overrides (§4.4) |
| `tsq_transport` | any | `ssh` (default), `local`, or a plugin's |
| `tsq_remote_root` | any | folder of the component's inputs, outputs and pid files |
| `tsq_lock` | host | `exclusive` (default) \| `shared` \| `none` |
| `tsq_tags` | host, group | tags matched by slot `tags` (§8.1). A component's or stage's id is implicitly one of its tags |
| `tsq_hosts` | `all.vars` | name → address table. Addresses equal to a name are translated by the sequencer (SSH, HTTP, `component.host`); nothing is written to `/etc/hosts`. Names MUST NOT chain |
| `tsq_shell` | any | shell for commands. Default: `/bin/sh` for steps and commands, login shell for probes and self-tests. MUST be POSIX |
| `tsq_ssh_host_key` | any | pinned host key(s), `SHA256:` fingerprint(s), or `file:<absolute path>` of a public key file (one key per line, read at each login; a private key MUST be refused). When set, `known_hosts` is not consulted. A malformed value MUST fail the load |
| `tsq_file_transfer` | any | `auto` (default): SFTP, else scp when the host has no SFTP subsystem; `sftp` \| `scp` force one. Used by `deploy`, `collect`, `push`, `pull` |
| `tsq_ssh_jump` | any | host id the SSH login goes through (ProxyJump): the connection is tunnelled (`direct-tcpip`) in the SSH connection to that host, made with that host's own settings (the component's login keeps its own credentials), so commands, probes, self-tests, `deploy`, `collect`, `push` and `pull` behave as for a host reached directly. It applies to the built-in commands and custom SSH (`run`) commands only: `http` commands and probes are not tunnelled. Ignored on the host it names (a stage group value). The jump host MAY have its own (chained hops). An unknown host or a loop MUST fail the load. The Lab view gives the matching `ssh -J` and `scp -J` commands |
| `tsq_python` | any | interpreter for `python` steps |
| `tsq_library` | `all.vars` | folders of the lab library (§4.2) |
| `tsq_serial` | host | the component's serial number (OPTIONAL; a group's MUST NOT be inherited), given as `component.serial` and in run reports |
| `tsq_description`, `tsq_label`, `tsq_icon`, `tsq_links`, `tsq_serial` | | documentation and diagram only; MUST NOT affect execution, locking or binding. A `tsq_links` target absent from the inventory MUST fail the load |

Removed names (`tsq_type`, `tsq_types`; library keys `components:` and `models:`) MUST be refused with the replacement named.

### 4.2 Library: roles and classes

Library files (in `tsq_library` folders) hold `roles:`, `component_classes:` or both. Plugins MAY register roles and classes in Python.

A **lab role** is abstract:

```yaml
roles:
  <role>:
    extends: <role>                 # inherits its commands, inputs and outputs
    description: <text>
    commands:
      <name>: <description>
      <name>: {description: <text>, params: {<param>: <description>, ...}}   # parameters: no value here
    inputs:                         # expected in the input folder
      - {name: <path>[/], type: file|folder, optional: <bool>, description: <markdown>}
    outputs:                        # foreseen in the output folder, once collected
      - {name: <path or glob>[/], type: file|folder, optional: <bool>, description: <markdown>}
```

Every input of a slot's role that is not `optional` MUST be generated by the configuration of its slot class: an input whose `target` is that name, or a folder containing it. The Editor reports one missing as an error before any generation: on the setup (per slot class configuration), on the test definition, and in the Datapacks overview and the checks of **Generate…** (per slot of the setup configuration in use).

`outputs` MUST stay in the output folder (no `..`). After a `do: collect` step succeeds on a slot, every output of its role not `optional` MUST be present in `data/<slot>/output/` (a pattern: at least one match of its type), else the step is `failed` naming the missing ones; an optional one missing is only noted in the log. The Editor proposes the outputs of each slot's role as `exploit` data (§6.8).

A **component class** is concrete:

```yaml
component_classes:
  <class>:
    extends: <class>                # inherits implementations, status, self-test, roles
    roles: [<role>, ...]            # roles it supports; inherited unless redefined; none for a base class
    transport: <name>
    commands: {<name>: <implementation>, ...}   # an implementation MAY hold params: {<param>: <default template>}
    status: {probe: <implementation>, states: {<state>: <rule>, ...}, via: <ref>, interval: <duration>}
    selftest: [{id: <id>, run: <cmd>, timeout: <duration>}, ...]
```

Constraints (checked at load; a violation MUST fail the load unless marked *warning*):

- A class MUST implement every command of every role it lists.
- A host MUST implement every command of its role. Implementing a command its role does not list is a *warning*.
- A host's role is: the single role its class supports; else `tsq_role`, which MUST be one of the class's roles when the class lists any.
- `extends` chains MUST be acyclic.
- Command parameters: a role declares them by name per command; a sub-role MAY add parameters to an inherited command. A role MUST NOT give them values. An implementation of a command its roles list MUST read (`params.<name>`) and give defaults to only the parameters they declare.

### 4.3 Built-ins

| Name | As role | As class |
|---|---|---|
| `component` | root, no commands | state `unknown` unless a `status` probe is defined |
| `linux_system` (extends `component`) | `deploy`, `collect`, `kill` | `deploy`: SFTP `data/<slot>/input/` → `<input_dir>`; `collect`: `<output_dir>` → `data/<slot>/output/`; `kill`: §10.2. State: `offline` if SSH fails, `running` while a process group of the sequencer is alive, else `idle` |

### 4.4 Command resolution

The set of commands of a component is the command set of its role and all its ancestor roles. The implementation of each is resolved in this order, the later entry winning:

1. the class chain, root first;
2. `tsq_commands` of the component's stage group;
3. `tsq_commands` of the host;
4. an inline action in a pipeline step (§6.3).

The default parameter values (`params`) of an overriding implementation are merged over those of the one it overrides, its own winning.

A datapack MUST NOT define commands. `commands` or `extends` in a slot class, and `commands` in a slot, MUST be refused.

### 4.5 Command implementations

An implementation is exactly one of:

| Kind | Form | Semantics |
|---|---|---|
| `run` | `{run: <script>, detach, timeout, via, env}` | §4.5.1 |
| `http` | `{http: {...}, via}` | §4.5.2 |
| `python` | `{python: {...}}` | §6.4 |
| `signal` | `{signal: <SIG>}` | sent to the process groups the run started on the component |
| `wait_for` | `{wait_for: {...}}` | §6.5 |
| plugin | `{<step type>: ...}` | §13 |

Every implementation MAY carry `comments` (Markdown). Comments MUST NOT be executed or rendered.

#### 4.5.1 `run`

- The script MUST be executed as one shell script with `set -e`: lines share one shell, and the first failing line ends it with its status.
- Steps and commands run by hand MUST be traced (`set -x`, prefix `+tsq$ `). Standalone comment lines are emitted as no-op commands so they appear in the trace. `expect.stdout/stderr` MUST be matched against output excluding trace lines.
- `detach: true` starts the process and returns; it stays tracked by its pid file (§10.2).
- `via: <ref>` runs the shell on another component (`<ref>` is a role of the component's stage, an ad hoc role, or a host id). Pid files are on the `via` component. Inputs are NOT copied to it: `deploy`/`collect` always target the component itself, and `component.input_dir` names the folder on the component. For a component only reachable through another host, `tsq_ssh_jump` (§4.1) makes `deploy`/`collect` reach it through that host.

#### 4.5.2 `http`

```yaml
http:
  url: <url>                         # a plain string ≡ GET of that URL
  method: GET|PUT|POST|...           # default GET
  headers: {...}
  params: {...}
  json: <value> | body: <text> | body_file: <path>   # at most one
  extract: <jq expression>           # a path (., .a.b, .a[0], .a[-1], .a[].id: a list, ."k", .["k"]) or any jq
                                     # filter, MAY span several lines; several values: their list, none: null
  expect: {status: [<int>...], regex: <re>, json: <subset>}   # default: status < 400
  save: <file>                       # whole answer to data/<slot>/http/
  timeout: <duration>
  verify: <bool>
```

- Expected answer → success; unexpected answer → `failed`; no answer (refused, timeout, unreadable `body_file`) → `error`.
- Sent from the sequencer host, or with `curl` from the `via` component.
- `body_file` relative paths resolve in the run folder on the sequencer host.
- Header values whose name matches a secret pattern (`Authorization`, `*token*`, `*key*`, `cookie`...) MUST be masked in logs and UI.

### 4.6 State monitoring

States: `offline` (unreachable), `idle`, `configured` (deployed, not started), `running`, `broken` (reachable, faulty), `unknown`.

- The probe runs every `status.interval` (default `monitor.interval`), more often for components held by an active run.
- `states` rules are evaluated in order on the probe output; the first match wins. Rules are `{regex: <re>}` or `{exit: 0 | nonzero | <int>}`.
- A probe `run: [<check>, ...]` runs every check, whatever the others gave; a check is a shell command (`<cmd>` or `{run: <cmd>, timeout}`, each in its own shell, OK on exit 0), `{http: <request>}` (OK when the answer is the expected one) or `{<plugin probe>: <spec>}`, mixed freely. Regex rules see the outputs in order (a request: its body), `exit` sees the first non-zero status (a request not as expected: its HTTP status; 0 if none). The state is `offline` only when no check answered.
- The sequencer tracks an **expected** state (`configured` after `deploy`, `running` after `start`, `idle` after `stop`). A mismatch raises an event and, per `on_state_mismatch: warn | fail` (default `warn`), fails the step.
- `broken` and `offline` components MUST NOT be bound by new runs.
- **Lock state** (free / held, holder) is independent of the monitored state.

### 4.7 Self-test

Before deploying anything, once its resources are locked, a run MUST self-test every bound component in parallel (when `selftest.before_each_run`).

- Checks are cumulative along the class chain: `component`: probe answers and state ∉ {`broken`, `offline`}; `linux_system`: + SSH login, `<remote_root>/<component>/` writable, free disk ≥ `min_free_space`, clock offset ≤ `max_clock_offset` (default 1s); classes and hosts add `selftest` entries.
- Under `status.via`, the `linux_system` checks are `skipped`, and `run` checks execute on the `via` component.
- **Pass**: results are written to `selftest.yml`; the run proceeds.
- **Fail**: nothing is deployed; failing components are marked `broken` or `offline`; the run's locks are released and the run returns to the head of its priority in the queue. After `selftest.max_attempts` failures the run ends with verdict `error`.
- A component marked by a failed self-test MUST stay unavailable until a self-test passes, regardless of its probe. With `selftest.when_idle`, a component that becomes `idle` and is not held is re-tested (at most once a minute when held back by a failed self-test).

**Bypass.** A check other than `login` and `status` MAY be bypassed for ≤ 72 h with a mandatory reason (`POST /components/<id>/bypass {check, hours, reason, by}`; `hours: 0` ends it). A bypassed check still runs and is reported. A run whose self-test sees a bypassed check fail MUST be flagged non-conform (§5.3) with the check, its failure, the bypass end, author and reason.

### 4.8 Maintenance, hold and manual commands

- `maintenance` (repair) and `hold` (personal use) take a stage or component out of scheduling, with an optional note, until `resume` / `release`.
- A component in maintenance (or in a stage in maintenance) and not held by a run MAY have its `run`, `signal`, built-in `kill` and `http` commands executed by hand. `deploy`, `collect`, `wait_for` and `python` require a run and MUST NOT be offered.
- Manual commands render with lab keys only (§7), the defaults of their parameters as `params.*`, plus keys set by hand. Detached processes go under `<remote_root>/.tsq/manual/<component>/`.
- A component none of whose `run` commands runs on itself (each has a `via`) MUST NOT be reached directly to list or run its manual commands: its remote root is used as configured (`~` not expanded), with no note. Running by hand a command that does not run on its component (a `run` command with `via`, an `http` command) MUST NOT reach that component either, whatever its other commands: the root is used as configured, with no warning.
- Each manual command MUST be recorded as an auditable `manual_command` event, including the keys set by hand and the values they overrode.

### 4.9 Lab folder and reload

- `lab.folder` SHOULD be a git work tree on a clean tag. Otherwise a warning MUST be shown (startup, `tsq lab status`, UI banner, and every run activated meanwhile); it MUST NOT stop the sequencer. The git state (commit, tag, clean) is recorded in each results baseline.
- The inventory is loaded at startup and reloaded ONLY on demand: `tsq lab reload` (folder as is) or `tsq lab reload --pull [<rev>]` (fetch, then a fast-forward of the folder's branch when <rev> is further on it, else a checkout; without <rev>: the latest commit of the branch, or for a detached HEAD of the branch it pushes to, §12 Sessions). A reload MUST be validated first and refused if invalid, leaving the previous revision in place.
- Running runs keep their binding; a reload applies to subsequent activations.
- A lab that does not load at startup (inventory missing or invalid, a class lacking a command of its role...) MUST NOT stop tsqd: the lab is read as far as it goes (as the Editor reads it), else left empty, and flagged with its error, first of the lab's `warnings` (`the lab cannot be used, runs are held until it is fixed and reloaded: <error>`). While flagged, no run is activated: queued runs wait (`waiting_resources`, that text as `waiting_for`), and submissions are still accepted. A reload that loads clears the flag; one that fails keeps it, with its own error.

---

## 5. Datapack model

A datapack is the BagIt zip built by the `datapack` tool from a test definition. It MUST be self-sufficient: a run uses its contents only (inputs, `context.yml` with every resolved key, `definition/` with the test definition, setup, included sub-pipeline files and the criteria its exploit steps name (§6.8) and the pictures its manual steps show (§6.9) and its description document (§5.2.1), `datapack.yml`, `baseline.yml`).

### 5.1 Setup

```yaml
slot_classes:
  <slot class>:
    role: <role>                       # OPTIONAL; Editor uses the role's `inputs`
    configurations:
      <name>:
        inputs:
          - {source: <path>, target: <path>, method: template|copy|generate,
             generator: <name>, options: {...}, postprocess: [...]}
configurations:                        # setup configurations
  <name>:
    stage_slots:
      <id>: {type: <stage type>, tags: [...]}
    slots:
      <id>: {slot_class: <slot class>, configuration: <name>, role: <role>,
             stage_slot: <id>, tags: [...], needs: [<slot>...]}
```

- `method: generate` calls a registered generator `fn(source, target, keys, options, slot)`; an unregistered name is executed as a script relative to the setup folder with `source target keys.json`.
- `needs` orders slot generation topologically (cycles MUST be rejected). A dependent slot sees `slots.<id>.input_dir` and `read_input('<id>/<file>')`.
- Templates are rendered at **generation**, before binding: a run-time key (§7) in an input template MUST be an error that says so.
- Legacy names (`component_types`, `slot_types`, a slot's `type`, `components`, `stages`, `realms`, `stage`, `realm`, step `component`, `for_each: components`) MUST be refused with the replacement.

### 5.2 Test definition

```yaml
id: <id>                                          # part of the datapack name
name: <text>
description: <text>                               # OPTIONAL
description_file: <Markdown file>                 # OPTIONAL, relative to the test definition (§5.2.1)
setup_file: <setup file>                          # relative to the test definition
setup_config: <name>                              # a configuration of the setup; `datapack --setup-config` MAY replace it
dictionaries: [<file>...]
user_keys: {<key>: {description: <text>, choices: [<value>...]}}   # asked at each generation; no choices: free text
reqs: [<requirement>...]                          # OPTIONAL, §5.5
pipeline: {...}                                   # §6
```

Unknown fields MUST be refused. Every field but `pipeline` is rendered with the dictionary keys at generation; `pipeline` is kept as written and rendered at run time (§7). A key of `user_keys` MUST be set by hand at each generation, to one of its `choices` when it lists some.

`docs/ai/testdef_prompt.txt` (repository root) is a prompt that lets an AI write a test definition from a test specification. It condenses §5.1, §5.2, §6, §7 and the scenario format, and MUST be kept consistent with them.

#### 5.2.1 Description document

`description_file` names a Markdown file describing the test (module `testsuit.sequencer.description`).

- Generation MUST render it with the keys of the generation (as the test definition's fields, with the datasets imported), then scan it, outside code blocks and code spans, for pictures `![alt](<target>)`, links `[text](<target>)` and includes `@include{<target>}` (alone on a line, up to 3 spaces before it). A `<target>` is **remote** (`http(s)://`), an anchor or another scheme (left as written), else **local**: relative to the file that names it, absolute, `file://`, or `workspace:<path>` (relative to the root of the git work tree of the test definition, else its folder). A dataset of the baseline is reached by its key, `{{ <dataset>.path }}/<path>`.
- Each local target MUST be copied to `definition/description/files/<name>` (one name per source file, made unique) and its reference rewritten to the copy, the main file being `definition/description/description.md`. An included Markdown file (`.md`, `.markdown`) MUST be rendered with the keys and scanned likewise (its targets relative to it), at most 10 levels deep; an include of itself, directly or not, MUST fail. A local target missing, a folder, a file that is not UTF-8 (Markdown), or a key that does not render MUST fail the generation. Remote targets are kept as written. `datapack.yml` records `description: {file, main, files: [{path, from, sha256}], remote}`.
- Rendering (`render_description(<datapack folder>, inline_remote)`, used by the Run page and the run report): one HTML fragment, every local content embedded as a `data:` URI: an include of Markdown inlined, of text as a code block (its first 2 MB), of a picture as a figure, of a PDF as its pages rendered as pictures (at most 40; with pypdfium2, else the PDF embedded), of an Office document (Word, Excel, PowerPoint, OpenDocument) converted to PDF by LibreOffice when installed, else to HTML by mammoth (`.docx`), openpyxl (`.xlsx`) or python-pptx (`.pptx`) when installed, else linked; with a link to download the original; any other file linked. Remote contents are linked (pictures loaded by the page, Markdown and text includes fetched by its script when it opens), or with `inline_remote` fetched by the server (at most 50 MB each, §5.5 for a server down) and embedded, a relative target of a remote Markdown file being relative to its URL; one that cannot be fetched is noted and linked. Raw HTML in the Markdown MUST be shown as text; converted documents MUST carry no script, event handler nor `javascript:` link.
- The Editor reports the description's problems on the test definition (errors) and in its synthesis (`description_doc: {file, problems, warnings, files, remote}`); a target in a dataset folder (not imported before generation) is a warning. `POST /edit/sessions/{id}/description` `{testdef, setup_config?, inline_remote?}` gives `{file, html, problems, warnings, files, remote, refs}` as the next generation would ship it. `GET /runs/{id}/description[?inline_remote=true]` gives the page of a run (404 when it has none); `GET /runs/{id}` gives `has_description`.

#### 5.2.2 Test plan

The **test plan** of a test definition (module `testsuit.sequencer.testplan`) is what the test will do, read from the test definition as written in a workspace (local changes included), before any datapack is generated or run: one self-contained HTML page, the counterpart before the run of the run report (§11.2).

- `GET /edit/sessions/{id}/testplan?testdef=<path>[&setup_config=][&sections=][&download=true]` MUST give it with the **sections** asked, in this order: `description` (the description document as §5.2.1 renders it; option `inline_remote`), `configuration` (stage slots and slots of the setup configuration with role and its description, slot class, configuration, stage slot, needs: a diagram and a table, linked on hover), `inputs` (each input of each slot: target, method, dataset or files; those its role requires and it lacks), `pipeline` (each phase: needs, stage slots, slots, inputs from earlier phases, timeout; each step, sub-pipelines expanded: target, action, steps it waits for (a whole sub-pipeline by its name), `if` and options, its comment cards (§6.7); option `commands`: how the lab implements each command now, on the components it would bind now), `criteria` (per exploit step its data and, per scenario file of its criteria, each check as written: name, type, description, `reqs`; a file that is not YAML before rendering is noted), `requirements` (as the synthesis gives them, §12.4), `baseline` (git state of the workspace, datasets with the versions the next generation would take and where they are written, testsuit and plugin versions), `keys` (the dictionaries and their keys, lowest precedence first; collapsed by default). `sections` is written as for a run report (§11.2); an unknown id or option MUST be refused; none: every section. `GET /edit/testplan/sections` lists them.
- The plan MUST say at its top that nothing was generated nor run, list the problems that would block generation (the synthesis's), and warn of local changes. Its response MUST carry its SHA-256 (`X-Content-SHA256`, of the page as served), which the Download of the UI shows, to send with the file.
- The Datapacks page has **Test plan…** beside **Generate…**: the section picker of the run report (remembered in the browser apart from it), **Open** (a new tab) and **Download**.

### 5.3 Baseline and conformity

`baseline.yml` (covered by the BagIt tag manifest) records:

- `datapack`: `{name, format, conform}`;
- `sources`: each original input with `{role, path, repo, commit, tag, clean}`, and each dataset with `{id, importer, source, version}`;
- `tools`: name and version of testsuit, plugins and processing libraries;
- `files`: each generated file with its sources, method, generator and sha256;
- `keys_set_by_hand`, `versions_set_by_hand`;
- `requirements` (§5.5): `{sources_file, sources: [{name, backend, revision}], linked, problems}`;
- for results only, `run`: sequencer and plugin versions, lab inventory and library git state, the binding, each component's `version` command output (read before the first phase), `configuration` (the stages and components bound, as the lab describes them: `{stages: [{slot, id, type, description}], components: [{slot, id, label, role, role_description, class, description, serial, stages}]}`), and for a run of a campaign its `campaign_run` and `routing`.

A source with local changes at generation gets `diff: definition/workspace.diff`, the unified difference of its folder (untracked files as added), kept in the datapack. A lab folder with local changes when a run ends (changes elsewhere in its repository do not count) MUST make the run non-conform; its difference is kept as `data/_sequencer/lab.diff` and named by `run.lab.diff`.

A datapack is **conform** iff every source is a clean tagged git state, every dataset version is confirmed, no defined key is overridden by hand, every dataset version set by hand is a tag of its source, and it links no unknown, deleted or rejected requirement (§5.5). `--nocheck` produces `conform: false`.

An **expected baseline** is a partial baseline (values MAY be glob patterns) checked by `datapack --check-baseline`, at build (`--baseline`), at submission (`tsq submit --baseline` or `pipeline.baseline`), and before the first phase for the `run` part.

A non-conform datapack or run MUST be accepted, never rejected. It MUST be flagged in every interface, its mismatches recorded in the run record and in the results baseline (`run.conform: false`), and its results zip suffixed `_NONCONFORM`. The verdict is unaffected.

### 5.4 Campaign

A campaign file (`<name>.campaign.yml`, not templated):

```yaml
id: <id>
name: <text>
description: <markdown>
priority: <0..100>                   # OPTIONAL, of its runs
testdefs:                            # relative to the file; at least one; (testdef, setup_config) unique
  - <testdef file> | {testdef: <file>, setup_config: <name>, priority: <0..100>, keys: {<dotted.key>: <value>}}
routing:                             # OPTIONAL (§8.1)
  stage_tags: [<tag>...] | {<stage type>: [<tag>...]}
  component_tags: {<role>: [<tag>...]}
datasets: {<dataset id>: <version>}  # every dataset its test definitions import
baseline: <expected baseline file>   # OPTIONAL, replaces the test definitions' own
keys: {<dotted.key>: <value>}        # OPTIONAL, pinned for every entry (an entry's own keys over them)
```

- `datapack <file>.campaign.yml` MUST generate the datapack of every entry into one folder with a `campaign.yml` manifest (`id`, `git`, `conform`, `priority`, `routing`, `datasets`, `keys`, `given_keys`, `expected_baseline`, `datapacks: [{testdef, setup_config, priority, zip, conform, keys}]`), or none: a failure MUST leave no folder.
- Keys are shared by name: a key given at generation (`--set`) applies to every entry. The keys a campaign pins (`keys`, then the entry's `keys`) are set like keys set by hand, recorded in `keys_set_by_hand` with `pinned_by_campaign: true` (§5.3: overriding a defined key makes the datapack non-conform). A key the campaign pins in `keys` given at generation MUST be refused; an entry's own `keys` are kept over those given. Each entry MUST satisfy its test definition's `user_keys` (given, one of its choices).
- Every dataset a setup imports MUST be in `datasets`, else the generation MUST fail naming it. Its version replaces the written one. Versions set by hand MUST be refused. A dataset pinned and imported by no entry is a warning.
- Each datapack records `versions_pinned_by_campaign` (`{dataset, version, overrides, was, tag}`), `pinned_by: campaign` on its dataset sources, `campaign: {id, name, file}`, and the campaign file as a source of role `campaign` (§5.3). It is conform iff the §5.3 conditions hold, the campaign source included, and each pinned version that overrides the written one is a tag of its source. Keys `campaign.{id, name, file}` are available at generation.

### 5.5 Requirements coverage

A **requirement** is `{id, path, title, description, rationale, tags, comments, version, status, url}`, read from a **source** by a **backend** (§13). Its `path` is node ids joined by `/`. `status` `deleted` or `rejected` makes it **inactive**.

Sources file: `requirements.yml`, the nearest one from the test definition's folder up to the git root of its repository.

```yaml
default: <source>                    # OPTIONAL, default: the first source
sources:
  <source>: {backend: <name>, options: {...}, credentials: {<name>: env:<VARIABLE> | file:<path>},
             vars: {<name>: <value> | {value, mandatory}}}
```

Variables: a value MAY be a Jinja2 expression of the datapack keys (none outside generation; a fallback is a Jinja2 `default` filter); a mandatory variable without a value MUST fail. A backend whose factory takes a `vars` keyword argument gets them; another gets its options with `{{ <name> }}` replaced. The snapshot records each source's variables as resolved (`vars`) and its mandatory ones (`context`).

Credentials MUST come from the environment (`env:<VARIABLE>`) or a file (`file:<path>`, its content with trailing white space dropped; relative to the sources file), such as a Docker secret; a literal value MUST be refused. A file with `requirements` and no `sources` is the single source `reqs` of the built-in `yaml` backend, whose file is `{nodes: {<path>: <label>}, requirements: {<id>: {path, title, ...}}}` (option `file`: another file; `url`: a link template with `{id}`; default `version`: a hash of the content). The built-in `reqif` backend reads a ReqIF file (`file`: `.reqif`, or `.reqifz`: a zip of them): specifications are top nodes, heading objects (type named like heading, chapter, section or folder, or `heading_types`; else a heading attribute and no text) nodes under them, other objects requirements in the node of their headings; id, title, description (XHTML as text), rationale, status, comments and tags come from the attributes the options name, else the usual ones; enumeration values are their names; version: `version_attribute` (`LAST-CHANGE`), else a hash of the content. The built-in `rest` backend reads a JSON REST API: `base`, `auth` (`bearer`, `basic`, `header`, `query`, naming credentials), `headers`, `steps: [{url, extract: {<name>: <jq> | {jq, mandatory}}, cache, method, body}]` (run first, in order; each variable one value at most), `list: {url, items, next, method, body}` (`items`, `next`: jq; pagination by `next`, else `{{ page }}` from `first_page` or `{{ offset }}` until a page has no item, at most 1000 pages), optional `get: {url, items}` (`{{ ids }}`, or `{{ id }}` with 404 meaning unknown); optional `item_vars: {<name>: <jq>}` (on each list item) and `details: [{url, fields, cache, method, body}]` (per requirement, `{{ id }}` and the item variables in the URL; fields by jq on the answer, added to the list's, a later call winning, never `id`, `path`, `version`; a 404 leaves them out; cached by request and the requirement's version; at most 8 at once), made only by `get` (generation, one requirement opened), never by `tree`, `list` or the coverage's version check (`brief(ids)`, default `get`); `{{ <name> }}` in URLs (URL-encoded), headers and bodies, `$<name>` in jq (an expression MAY span several lines), `fields` (jq per field, `id` required; default `.<field>?`, none for `url`), `url`, `timeout`, `verify`; the tree is the paths of the requirements. An error of a call MUST name the call (`step <N>`, `list, page <N>`, `get`), its method and its full URL (query parameters of `auth` included), with every credential value masked (`***`).

- **Links in input files.** Generation MUST scan the text files of `data/*/input/` once generated for `@uid{<id>[, <title>]}`, `@code_uid{...}` or `@code_alias{...}` (a test case, until the next one of the file, an `@enduid` or an `@endcode_uid`) and `@tr{<reference>[, ...]}` (references verified by the run verdict, of the test case above, else of the file), record them in the snapshot (`cases: [{uid, file, line}]`, `inputs: [{file, line, uid, reqs}]`, files relative to the datapack root) and resolve them like the others. A test case id defined twice is a problem. Binary files and files over 10 MB are not scanned.
- **Links.** A test definition's `reqs` and any check's `reqs` (a mexploit scenario entry, beside `description`) list references `[<source>:]<id>[@<version>]`. A prefix that names no source is part of the id. `@<version>` pins the version the link was written against.
- **Snapshot.** Generation MUST resolve every link of the test definition and of the checks of the criteria its exploit steps name (§6.8), and write `definition/requirements.yml`: `{format, default_source, sources, testdef: [<key>], checks: [{step, criteria, scenario, file, check, reqs}], requirements: {<key>: {..., pinned, changed}}, problems, warnings}`. A key is the id, prefixed by its source unless the default one. Scenarios are rendered with the datapack keys, unknown keys empty.
- An unknown or inactive requirement, a missing sources file, or a source that cannot be read MUST fail the generation; with `--nocheck` the snapshot and the baseline record them and the datapack is not conform. A pinned version that is not the current one is a warning (`changed: true`).
- **Server down** (a connection refused or timed out, HTTP 502, 503 or 504): a requirement or issue server down MUST NOT be called again for a while (30 s, doubling at each new failure, at most 5 min; its calls then fail at once), except by the Editor's tests. The requirements a remote source answered are kept on the host (`$TSQ_CACHE`, else `$XDG_CACHE_HOME/testsuit`, else `~/.cache/testsuit`); its server down, generation MUST use them when every one it needs was read before: each gets `stale: <when it was read>` in the snapshot, and a warning names the source (not a problem: the datapack stays conform). A requirement never read is a problem as above. Issue lists and issues MUST be shown as last read by the sequencer when their server is down, the list saying so (`errors`); bindings keep their issues as last seen (§11.3).
- **Status of a link** in a run, as reviewed (§11.1; a link whose status a review changed is marked `reviewed`): a check link from its check (`SUCCESS`/`ACCEPTED` → `passed`, `FAILED`/`REJECTED` → `failed`, `ERROR` → `error`), `skipped` when its exploit step was, `error` when the step failed or errored without reporting the check, `not run` otherwise; a test definition link from the verdict (`succeeded` → `passed`, `failed`, `error`).
- **Status of a requirement** over a set of links (one test, or several runs of a campaign): `failed` if one is, else `error` if one is, `passed` if all are, `partial` if one passed, `skipped` if one was skipped, else `not run`; `uncovered` without links. Inactive requirements are never `uncovered`. A link whose tested version differs from the current one is **changed since**.
- **Coverage** (`reqs matrix | uncovered <targets> [--paths P... [-r]]`): targets are test definitions, campaign files (their test definitions), datapack and results zips, and folders of zips (a campaign's results). It MUST give both a requirements × tests matrix, rolled up per path node, each requirement listing the tests that cover it (`covered_by`: their keys; **Covered by**, each with its status for it and its run), and a tests × requirements view (each test, its test definition and each check with the requirements it verifies), as text, YAML, CSV or one self-contained HTML page linking to the requirements (`url`), and with `--sequencer` to the runs and their exploit reports. `--paths` adds the requirements under those nodes (with `-r`, their descendants) as rows, `uncovered` when not linked.

---

## 6. Pipeline

### 6.1 Structure

```yaml
pipeline:
  timeout: <duration>
  reserve: phase | all                 # default phase (§8.4)
  baseline: <expected baseline file>
  include: [<file>...]                 # shared sub-pipeline files, copied into the datapack
  subpipelines: {<name>: {params: {...}, steps: [...], comments: [...]}}
  phases:
    - id: <id>
      needs: [<phase>...]
      stage_slots: [<stage slot>...]   # locked for this phase
      slots: [<ad hoc slot>...]        # locked for this phase
      inputs: [{from: "<phase>:<slot|*>/output/<path>", to: "<slot>/input/<path>"}]
      steps: [<step>...]
      finally: [<step>...]
      timeout: <duration>
      comments: [<card>...]
```

### 6.2 Steps

```yaml
- id: <id>
  # target (at most one)
  slot: <slot>
  for_each: [<slot>...] | slots | <role> | "{{ params.x }}"
  # action (exactly one)
  do: <command> | run: <script> | python: {...} | http: {...} | exploit: {...} | manual: {...}
  | push: ... | pull: ... | delay: <duration> | wait_for: {...} | uses: <sub-pipeline> | <plugin type>: ...
  # options
  needs: [<step>...]
  if: <jinja expression>
  expect: {exit: [<int>...], stdout: <re>, stderr: <re>}   # default exit [0]
  timeout: <duration>
  retries: <int>
  detach: <bool>
  continue_on_error: <bool>
  breakpoint: manual | always | on_error   # default manual; pause the run after the step (§9.7)
  env: {<name>: <template>}
  with: {<name>: <template>}           # for uses, do (§6.2.1) and exploit (§6.8); refused on other actions
```

- A step targets the components bound to its slot(s), within its phase. `for_each` fans out in parallel. A step without a target runs on the sequencer host, in the run folder.
- `do: <name>` runs the resolved implementation (§4.4) of that command of the slot's role.
- `if` sees `succeeded('<step>')`, `failed(...)`, `errored(...)`, `skipped(...)`, `verdict`. A false `if` makes the step `skipped`.
- Validation at submission (and by `tsq validate`) MUST reject: cycles in `needs` (steps and phases), unknown ids, and steps on slots not held by their phase.

#### 6.2.1 Command parameters

- `with` on a `do` step gives the command's parameters by plain name; a name the role (§4.2) does not declare for the command MUST be rejected at intake. A step MUST NOT override any other key for a command: names are never dotted.
- At run time each parameter takes the step's value, else the default of the bound implementation, each rendered with the step's keys (run-time keys included). A parameter with neither MUST make the step `error`, naming it.
- The command is rendered with `params` = its parameters only (an enclosing sub-pipeline's `params` are not visible). The values MUST be logged and recorded in the step record (`lab_command.params`).

### 6.3 Ordering

- Within a phase, steps form a DAG over `needs`; every step whose `needs` are complete is started. At most one non-detached command runs at a time per component.
- `finally` steps MUST run after the phase's steps end, whatever their outcome, including on abort (§10). `finally` steps without `needs` run in written order, except that a step already awaited (through `needs`) by an earlier one runs first.
- Phases are ordered by `needs`.

### 6.4 `python` action

```yaml
python:
  script: <path on target> | code: <inline source>
  args: [<template>...]
  interpreter: <path>                  # default: tsq_python, else python3; on the sequencer host, tsqd's interpreter
```

- Before execution, every key visible to the step MUST be written as JSON under `<remote_root>/.tsq/<run>/<component>/python/<step>/`, path in `$TSQ_KEYS`, preloaded as `keys`.
- `script`, `args`, `env`, `interpreter` are templates; inline `code` is not.
- An uncaught exception MUST exit with status 70 and the traceback on stderr, giving `error`.
- On the sequencer host the script runs as a separate process, never inside `tsqd`. The target requires only a Python 3 interpreter.

### 6.5 `wait_for`

Kinds: `state` (§4.6), `tcp`, `http` (§4.5.2 `expect`), `file`, `log` (`{file, regex}`), `cmd` (exit 0), plus plugin ready checks. Each takes `timeout` and `interval`; expiry gives `error`.

### 6.6 Sub-pipelines

- `uses: <name>` expands to the named group; `with` sets `params.*` over declared defaults.
- The `uses` step's `needs` apply to the group's entry steps; dependants of the `uses` step wait for all of its steps. Its result is the worst of its steps' results.
- Expanded step ids are namespaced `<uses id>.<step id>`.
- Sub-pipelines MAY nest; cycles and unknown names MUST be rejected. Definitions in `subpipelines` are private to the test definition; `include` files are shared.

### 6.7 Comment cards

`comments` on phases and sub-pipelines: `<text>` or `{text, step, x, y, width, color}`. `color` is one of `yellow` (default), `orange`, `red`, `pink`, `purple`, `blue`, `green`, `grey`, or `#rgb`/`#rrggbb`; anything else MUST be rejected. They MUST NOT be executed or rendered; a card pinned to a missing step is shown free with a warning, never an error. `GET /runs/{id}/pipeline` gives each phase's non-empty cards and those of every sub-pipeline it uses (at any depth, once per `uses` step) as `{text, step, color, group, part}` (`group`: the namespaced `uses` step id, empty for the phase's own); the run graph shows each in its group, a pinned one linked to its step by a line.

### 6.8 `exploit` action

Binds criteria (mexploit scenarios) to the run contents they check.

```yaml
- id: speed_criteria
  needs: [...]
  exploit:
    criteria: [<scenario folder>...]   # relative to the test definition; a folder of scenario folders allowed
    config: <runner config>            # OR, in place of criteria: an exploit_runner configuration (*.runner.yml)
    data: ["[<phase>:]<slot|*>/<path>"...]   # files or folders of the run folder, globs allowed
    name: <report title>               # OPTIONAL
    description: <text>                # OPTIONAL
```

- The step has no `slot` nor `for_each`; it runs on the sequencer host. It MUST give `criteria` (non-empty) or `config`, not both; `data` MUST be non-empty. `criteria` and `config` MUST NOT be templates, so the binding is known without running: tools read it from the pipeline as written (phases, `finally`, sub-pipelines, included files).
- `config`: an exploit_runner configuration (relative to the test definition). Its sessions (top-level mappings but its settings) name the criteria (their `testruns_path`, relative to the configuration); its `dictionaries`/`dico_files`, `keys` and dates (`minDate`, `maxDate`, `shiftDateSec`, `shiftDateRegex`, top-level or of a session) are used; its `defaultDataPath` (top-level or of a session) and `results_path` are not. The paths it names MUST be plain and relative to it (no absolute path, no `testrun_path(...)`, no template), else the step is refused (by the Editor, at generation and at run time). Tools read the criteria of its sessions as the step's.
- Validation (§6.2) MUST reject a `data` entry naming an unknown phase or slot. The phase is informative: the entry reads `data/<slot>/<path>` of the run folder, once collected.
- Generation MUST copy each named criteria entry into `definition/<path>` (`definition/criteria/<name>` for a path outside the test definition), and only those; with `config`, the configuration, its dictionaries and the criteria of its sessions, at the same paths; a missing one, or a configuration that cannot be read, MUST fail the generation. The Editor reports it as a problem of the test definition.
- `with` gives keys the criteria read: `params.<name>` keys (merged into `params`), or plain keys. A plain key the test's keys define MUST be rejected (at intake, by the Editor, and at run time); any plain key is a *warning*. Values are templates rendered with the step's keys.
- A key the scenarios read that neither the step's keys nor `with` define MUST make the step `error` before exploit_runner runs, naming it; the Editor MUST report it before generation.
- At run time the step writes, under `data/_sequencer/exploit/<step>/`: `keys.yml` (the step's keys with its `with`, §7), `exploit.yml` (one exploit_runner session per criteria entry, on every matched data path; with `config`: its settings and sessions, each on every matched data path, its dictionaries then its `keys` (`config_keys.yml`) then `keys.yml`, so the step's keys win; its `name` and `description` unless the step gives them), then runs `exploit_runner` in a separate process with tsqd's interpreter, with `--progress-file progress.json` there; its results go to `results/` there. Scenario templates are rendered with those keys.
- Result: `succeeded` on exit 0 (every check met), `failed` on exit 1 (a check not met), `error` otherwise, or when no data entry matches a file (an entry matching nothing is noted in the log), or when a criteria entry (with `config`: the configuration, one of its dictionaries) is absent from the datapack. `timeout`, `retries`, `env` apply; `expect` and `detach` do not. Without `continue_on_error`, the steps that need an exploit step MUST run even when it does not succeed, and its result MUST still count in the verdict (§9.4); `continue_on_error: false` makes them skipped, `true` leaves it out of the verdict as for any step.
- Parameters (mexploit): each is loaded once per test run and kept for the next checks, per name or regex as written. A check's window (`get_param`/`get_params` `{minDate, maxDate}`, relative to the time origin) MUST be put in the query of a database source (within the global `minDate`/`maxDate`), and reused by any later window it holds; files are read whole and cut. The kept parameters MUST stay within `exploit.param_cache` of `testsuit.toml` (`mxp --param-cache`): a share of the machine's memory in use (`"90%"`, the default), a size per run, or `"none"`; past it the least recently used are dropped and loaded again when needed. A `time_origin` check empties it.
- Criteria runs (mexploit processes, one per test run, whoever started them) MUST be at most `exploit.max_runs` at once on a machine (`mxp --max-runs`: a number, `"auto"` the default: half the CPU cores, or `"none"`), the others queued (progress phase `queued`); a run MUST also wait while less than `exploit.memory_reserve` (default `2GB`; the machine's or its cgroup's) is available and another run is running (phase `waiting`). A slot is an exclusive OS lock (fcntl, msvcrt) on a file of `exploit.run_slots` (default the user's cache folder), held until the process ends, so that a dead process frees it.
- The step record (§9.3) carries `exploit: {folder, sessions, sessions_status, report, status, checks: [{criteria, scenario, check, status}], progress, testruns: [{session, testrun, report}]}`: the report, status, checks and each session's status read from `exploit_synthesis.yml`; `progress` the progress file as last read (read each second while it runs, a `step` event when it changed, kept once it ended); `testruns` the mxp report of each test run once written (relative to the run folder). A review MAY accept or reject a check after the run (§11.1); `GET /runs/{id}/exploit/{step}/report` serves the exploit report with the checks as reviewed (a banner, statuses changed, the raw ones kept); the review an exploit report offers itself (made offline in the file: journal, sign off, SHA-256 of the final report beside it, never in it, as in §11.2) MUST NOT be offered there.

### 6.9 `manual` action

An operation a person does on the bench (plug a cable, press a button) that the run waits for.

```yaml
- id: plug_cable
  needs: [...]
  manual:
    title: <text>                      # OPTIONAL, the step id by default
    text: <Markdown>                   # what to do; templates allowed
    checks: [<text>...]                # OPTIONAL: acknowledged one by one before done
    redo_from: [<step id>...]          # OPTIONAL: earlier steps the operator may run again from
  timeout: <duration>                  # OPTIONAL: no answer by then is an error
```

- The step has no `slot` nor `for_each`; it waits on the sequencer host. `text` or `checks` MUST be given; `title`, `text` and `checks` are rendered with the step's keys.
- A picture of `text` (`![alt](<path>)`) that is not a web address is a path relative to the test definition, inside its folder (an absolute path or `..` MUST be rejected). Generation MUST copy each into `definition/<path>`; a missing one MUST fail the generation. Pictures of steps in included sub-pipeline files are relative to the test definition too.
- At run time the step record (§9.3) carries `manual: {title, text, checks: [{text, done, bypassed, nonconform, comment, by, at}], base, since, note, outcome, by, at}` (`base`: the folder of the run its pictures are in, `definition/`) while the step is `running`, and the run is listed with `awaiting_manual: [{step, title, since}]` (`GET /runs`, `GET /runs/{id}`).
- The operator answers with `POST /runs/{id}/manual/{step}` (`tsq manual`). On one check (`check: <index>`): `done: <bool>` ticks it or not; `comment` sets its comment; `bypass: true` bypasses it and MUST be refused without a comment (its reason), with `nonconform: <bool>` saying whether going on without it makes the run non-conform (the operator's choice, `false` by default); `bypass: false` undoes it. `note` sets the global comment. `outcome: done` ends it `succeeded` and MUST be refused while a check is neither ticked nor bypassed; its reason names the bypassed checks with their comments, and each one bypassed with `nonconform: true` makes the run non-conform (a non-conformity naming the check, who and why) and is recorded as an intervention `bypass` (§9.7). `outcome: failed` ends it `failed` and the global comment is its reason. `outcome: redo` with `from: <step id>` (one of `redo_from`) runs that step and every step that needs it again (§9.7), this operation included, which is asked again; the global comment is the reason. `by` names who answered. Each answer is an event (`step`), so every viewer sees ticks, bypasses and comments. No answer within `timeout`: `error`. Cancel and kill end the wait like any step. The step log records each check (`[x]`, `[ ]` or `[bypassed]`, who, its comment) and the global comment; the campaign view and report list the bypassed checks of each run.
- Each `redo_from` id MUST name a step of the same phase (or of the same sub-pipeline) that this step needs, directly or not; validation (intake, `tsq validate`, the Editor) MUST reject any other.
- `retries` asks again after a failed answer; `expect`, `detach` and `with` do not apply. A run executed by another process (`tsq run --local`) cannot be answered through tsqd.

---

## 7. Template keys

All templates are Jinja2 (the `datapack` tool's environment, `StrictUndefined`). Datapack names (`slot`, `stage_slot`) give the datapack's view; lab names (`component`, `stage`) give the lab's.

| Key | Generation | Steps (run time) | Lab only (probe, self-test, manual) |
|---|---|---|---|
| dictionary keys, `<dataset>.{path,version}`, `testdef.*`, `setup.*`, `datapack.*` | ✓ | ✓ (frozen in `context.yml`) | |
| `slot.{id,name,slot_class,configuration,input_dir}` | ✓ | | |
| `slots.<id>.{id,input_dir}`, `read_input()` | needed slots | | |
| `slot.{id,name,slot_class,role,stage_slot,component,input_dir,output_dir,remote_root}`, `slots.<id>.*` | | ✓ | |
| `stage_slots.<id>.stage` | | ✓ | |
| `component.{id,host,host_alias,label,serial,role,extends,stage,vars,input_dir,output_dir,remote_root,state}` | | bound component | the component |
| `remote_root` | | ✓ | ✓ |
| `stage.{id,type,vars,components.<host>,roles.<role>}` | | ✓ | ✓ |
| `lab.components.<host>`, `lab.stages.<stage>`, `lab.hosts.<name>` | | ✓ | ✓ |
| `via.{id,host,vars}` | | | under `via` |
| `run.{id,dir,priority}`, `phase.id` | | ✓ | |
| `params.<name>` | | in a sub-pipeline; in a lab command, its parameters only (§6.2.1); in exploit criteria, plus the step's `with` | defaults of the command's parameters |
| `succeeded()`, `failed()`, `errored()`, `skipped()`, `verdict` | | in `if` | |

`input_dir` = `<remote_root>/<slot>/input`, `output_dir` = `<remote_root>/<slot>/output`, prefixed by `.tsq/<run>/` for `shared` and `none` lock modes.

---

## 8. Binding, scheduling and locking

### 8.1 Binding

For the phase being activated:

- each stage slot binds to a free stage whose `tsq_stage_type` equals its `type` and that carries all its `tags`;
- each slot of a stage slot binds to a distinct component of that stage whose role equals or extends the slot's role and that carries all its `tags`;
- each ad hoc slot binds to a free ad hoc component under the same rule.

A run of a campaign (§9.6) carries **routing tags**: `stage_tags` are added to the tags of every stage slot (a mapping: of the stage slots of that stage type), `component_tags.<role>` to those of every slot of that role. They apply to intake checks, binding and the resource overview, and MUST NOT change the datapack.

Within a stage, slots with the fewest candidates are assigned first; each slot prefers, in inventory order, an exact-role component over one of a derived role; the assignment backtracks when a choice starves a later slot. A stage binds only if every slot gets a distinct component.

Components of a candidate stage that are in maintenance, on hold, `broken` or `offline` are **left out** (recorded as `left_out`): not locked, not self-tested, not bound. The stage remains a candidate while its other components can take every slot.

Tie-break among candidates: the stage last used by the same test definition, then the least used.

### 8.2 Freeness

A resource is free iff it is not `broken`, `offline`, in maintenance or on hold, and each of its components is free for its lock mode: `exclusive` — no other run holds it; `shared` — no other run holds it exclusively; `none` — always.

### 8.3 Queue

- Priority is an integer in [0, 100], default `queue.default_priority`, mutable while queued. Order: priority descending, then submission time ascending. Optional aging raises priority with waiting time.
- The scheduler walks the queue whenever a resource is released, a run is queued or a component recovers.
- **Backfilling**: a lower-priority run MAY start while a higher-priority run waits only on resources the waiting run cannot use.
- **No preemption**: a running run is never interrupted for priority.

### 8.4 Locking

- Granularity: the stage for staged components, the component for ad hoc ones.
- All locks a phase needs MUST be taken in one database transaction (`BEGIN IMMEDIATE`), all or nothing. Hence no partial holds and no deadlock.
- A component shared by two stages of the same run is locked once.
- Locks are recorded per run with holder and timestamp, and released only by the kernel (or the audited `tsq release`).
- `reserve: phase` (default): at the end of a phase, resources not used by the next phase are released. `reserve: all`: all phases' resources are taken at activation.
- A later phase that cannot bind keeps what the run holds and waits: re-checked every 2s for resources; after a failed self-test, re-checked after 60s, up to `selftest.max_attempts`, then the run ends `error`. `POST /runs/<id>/retry` forces the check.

---

## 9. Run execution

### 9.1 Intake

On submission (`POST /runs` or `tsq submit`), the sequencer MUST verify the BagIt checksums, unpack into `runs/<run>/`, load the pipeline, resources and `context.yml` from the zip only, validate them against the current lab (stage types, roles, commands, the `with` of `do` and `exploit` steps), check the expected baseline if any, and queue the run. Invalid datapacks are rejected; non-conform ones are flagged (§5.3).

### 9.2 Activation

Binding and locking (§8), free-space check (`min_free_space`), self-test (§4.7), then the first phase.

### 9.3 Phase execution

1. Bind and lock what the phase adds (§8.4).
2. Copy `inputs` within the run folder. Nothing is copied host to host.
3. Run `steps` as a DAG (§6.3) under the phase `timeout`.
4. Run `finally` with its own timeout.
5. Release resources the next phase does not use.

Logs: each step (stdout and stderr merged) to `logs/<phase>/<step>[<component>].log` and the event bus; at the end of the run, after the last step and before packing, the log of each step with a slot MUST be moved to `data/<slot>/output/steps/<index>_<step>.log` (`<index>_<phase>.<step>.log` when that step id ran on the slot in more than one phase), `<index>` its rank among the logged steps of that slot in execution order (start time, then the order the steps were reached), from 1, zero-padded to max(3, digits of their count) so the names sort in execution order; a file already at that path MUST NOT be overwritten (that log stays in `logs/` only), its `logs/` path a relative symbolic link to it (a copy where links cannot be made); the results zip MUST hold the content under both paths; sequencer actions on the run to `logs/sequencer.log`, written incrementally. A `do` step's log MUST first name the lab command, its component, slot, role and source, then the rendered command. Each step records `lab_command {name, component, source}` in `run.yml`, and `continue_on_error: true` when it has it (so a review can recompute the verdict, §11.1). A built-in `deploy` or `collect` records `files {action, dir, remote, count, bytes, list, more}` for its slot: the files it deployed from `data/<slot>/input/`, or kept in `data/<slot>/output/` after the component's `collect` filters, `dir` their folder in the run folder and `remote` `<host>:<folder>` on the component, `count` and `bytes` over all of them, `list` the first 500 by path as `{path, size, sha256}` (size in bytes, SHA-256 in hex) and `more` the number left out; its log ends with their count and size. While it runs only (live run and `step` events, never in `run.yml`), a step tells `progress` during a transfer, `{sent, total}` for an upload (`http` `body_file`) or `{received, total}` for a download (`collect`, `pull`: the transport's `get(remote, local, progress)` told the total first, then the bytes copied; a transport without `progress` copies without), its log a line at each tenth; and a `delay` step `delay {seconds, since}`, the UI's countdown.

Input check: a built-in `collect` on a slot whose inputs a built-in `deploy` sent in the same run MUST also read the slot's input folder back from the component (`<input_dir>`, into a scratch folder outside the run folder) and compare it, file by file (size and SHA-256), with `data/<slot>/input/`, unless the component's `collect` (or the host's `tsq_collect`) has `check_inputs: false`. Each file is `unchanged`, `modified`, `added` (only on the component) or `removed` (only deployed). The collected version of each modified or added file MUST be kept in `data/<slot>/input_modified/<path>`, the original staying in `data/<slot>/input/` (that folder is replaced at each check). The step's `files` gets `inputs {checked, conform, dir, modified_dir, remote, count, changed, list, more}`: `list` holds `{path, state, size, sha256, collected_size, collected_sha256}` (null on the side the file is missing from), the changed files first, 500 at most; `modified_dir` is null when no collected version was kept. A changed file MUST make the run non-conform (`nonconform` gets `inputs of slot <slot> modified on the target <component> during the run: ...`), its log naming each change; the step's own result is unchanged. When the input folder cannot be read, `inputs` is `{checked: false, conform: null, remote, error}` and the run's conformity is unchanged. The run record and `run.yml` carry `inputs {conform, checked, modified}`: `conform` true when every slot checked was unchanged, false when one was not, null when none was checked; `checked` the slots checked; `modified` each changed file as `{slot, path, state, size, sha256, collected_size, collected_sha256, collected_path}` (`collected_path` in the run folder, null when removed), the last check of each slot counting.

### 9.4 Results and verdict

Step result:

| Result | Condition |
|---|---|
| `succeeded` | ran and met `expect` |
| `failed` | ran and did not meet `expect` |
| `error` | crash (signal), timeout, transport failure, unreachable or broken component, internal error, exit 70 of a `python` step, unanswered `http` |
| `skipped` | `if` false, or not reached |

Run verdict, over steps without `continue_on_error`: `error` if any step is `error` or the run was cancelled or killed; else `failed` if any step is `failed`; else `succeeded`. `error` means the test outcome is unknown, not negative.

### 9.5 State machines

```
run:   queued ─► waiting_resources ─► reserved ─► selftest ─► running ─► cleaning ─► done(verdict)
          │                 ▲                        │
          └─► cancelled     └──── self-test failed ──┘   (until max_attempts, then done(error))

step:  pending ─► ready ─► running ─► succeeded | failed | error | skipped
```

The reason of a step `error` (crash, timeout, killed, transport) MUST be kept.

### 9.6 Campaign runs

- `POST /campaigns` (`tsq submit-campaign`) takes a generated campaign (§5.4). Each datapack MUST pass intake (§9.1) with the campaign's routing tags and expected baseline; if one fails, none is queued. Runs get the entry's priority, else the campaign's (a priority given at submission overrides both), and record `campaign_run` and `routing`.
- The campaign run is `queued` while every run is queued, `running` while one has not ended, `done` once all ended. Its verdict is the worst of its runs' (`error` > `failed` > `succeeded`, a cancelled run counting as `error`). It is conform iff the manifest and every run are.
- When it becomes `done`, its report MUST be written to `storage.results/campaigns/<id>/report.html`, and again whenever a review of it or of one of its runs changes (§11.1). A repost of one of its runs reopens it.
- `POST /runs/{id}/rerun` (`tsq rerun`) runs a datapack of a campaign run again, when the bench was not set up right for example: a new run of the same zip, unchanged (intake again, same routing, priority and expected baseline), recording `rerun_of`. It takes the place of the ended run in its entry, which keeps the earlier ones in `attempts`; only the last attempt of an entry can be run again, and only once it ended. The campaign run reopens; its state, verdict and counts are those of each entry's last attempt, and the view and the report list the earlier attempts with their verdicts. Changing the datapack of a re-run is not supported.
- `POST /campaigns/{id}/cancel|kill` aborts each of its runs that has not ended (§10.1).
- Its verdict, counts and report are those of its runs as reviewed (§11.1), the raw verdict kept beside them. The report gives, per run: test definition, verdict (raw verdict and review notes when a review changed it), duration, stages or components bound, exploit checks met and not met, first `failed` or `error` step with its reason, non-conformities, and links to the run, that step's log, the exploit reports and the results zip; and the campaign's git state, conformity, pinned versions and routing tags; its review state (a `DRAFT` banner while a review is open, `Final` once signed off), the counts of accepted and rejected items, and the campaign run's comments and sign-off.

### 9.7 Operator controls

A test with a person in the loop may need a step run again, or the run taken on past a step, while its phase runs. These act on the phase whose steps run now (not on `finally` steps, nor on another phase), and only through the process executing the run (not a `tsq run --local` one).

- **Run again** (`POST /runs/{id}/steps/{step}/run_again`, `tsq step <run> <step> run-again`): the step, ended or running, and every step that needs it, directly or not, run anew. Those still running are stopped first. Their earlier records are kept in `replaced_steps` of `run.yml` (a stopped one as `cancelled`, "stopped by an operator, to run again"), and each new record counts its `passes` (2, 3...). The step log goes on with "run again by an operator: pass N".
- **Continue anyway** (`.../continue`, `tsq step ... continue --reason R`; **Accept** in the UI (formerly Accept and go on), apart from **Continue** (formerly Next), which keeps the failure): a reason MUST be given. A running step is stopped and ends `succeeded` ("continued anyway: R"); a `failed` or `error` step becomes `succeeded` with the same reason (its earlier state kept in it), and the steps it held back run. The run is no longer conform: its non-conformities name the step, who and why.
- **Step-by-step mode** (`POST /runs/{id}/control {mode, breakpoints, cleared}`, `tsq step-mode <run> off|each|breakpoints [--breakpoint S]... [--clear S]...`), on a queued or running run: `each` pauses after every step of the main steps of a phase, `breakpoints` after the steps listed (`<phase>:<step>` or `<step>`) and after the steps whose pipeline writes a breakpoint (`breakpoint: always`; `on_error`: only when the step itself ended `failed` or `error`, before `continue_on_error` counts it as succeeded) but those in `cleared` (`<phase>:<step>`), `off` pauses no more. `breakpoint: manual`, the default, pauses only when listed. A skipped step never pauses, nor a `finally` step. A run whose step mode was never set starts in `breakpoints` when its pipeline writes a breakpoint `always` or `on_error`, else `off`. A paused step has ended; the steps that need it wait until the operator answers **Continue** (`.../next`), **Run again** or **Continue anyway** (**Accept** in the UI). Turning a mode off, or a breakpoint away, lets the steps paused for it go on. Cancel and kill end the pauses. A pause waits at most `breakpoints.timeout` (§3, default `3600s`): without an answer by then (a **breakpoint timeout**), the steps of the phase still to run MUST be skipped (reason `breakpoint timeout after step <step>`), its `finally` steps run, the later phases do not, the paused step keeps its own verdict, and the run ends in `error` with the reason `breakpoint timeout: nobody pressed Continue within <timeout> at the breakpoint after step <phase>:<step> (paused since <time>)`; a `pause` event with `state: timed_out` is sent. The time paused counts in the phase and pipeline timeouts: a run whose phase or pipeline timeout is reached ends in `error` with the reason `timeout: phase <phase> did not end within its phase timeout (<t>)` (or `the pipeline timeout (<t>)`), followed by `while paused at the breakpoint after step <step> (the time paused counts)` when a step was paused then. The run lists `paused: [{step, verdict, since, until?}]` (`until`: when the pause times out) and `control: {mode, breakpoints, cleared, timed_out?}` (`GET /runs`, `GET /runs/{id}`; `timed_out: {step, verdict, since, at, after}`, the pause that timed out, also `breakpoint_timeout` in `run.yml`).
- Every action, Redo from of a manual operation (§6.9) included, is recorded in the run's `interventions: [{at, action, step, by, reason, target?, steps?}]` (`action`: `next`, `run_again`, `continue`, `redo_from`, `bypass`; `steps`: the steps run again), kept in `run.yml`, and sent as an `intervention` event; a pause is a `pause` event. The campaign view and report list the interventions of each run but `next` (Continue). The run report MUST show a breakpoint timeout as a **BREAKPOINT TIMEOUT** banner in its header (the step, the timeout, when it paused and ended, what it did) in place of the plain reason, and mark the step's rows **⏱ breakpoint timed out**.
- A repost forgets the interventions; the step mode stays.

---

## 10. Abort and recovery

### 10.1 Commands

- `cancel`: a queued run leaves the queue (`cancelled`). A running run: pending steps are cancelled, `stop` is run on every component with a live process of the run, then after a grace period `kill`, then the current phase's `finally`.
- `kill`: `kill` at once on every component with a live process, then `finally`, then lock release.
- An abort MUST answer at once; its `stop` and `kill` commands are time-bounded. A cancel lets running `finally` steps continue; a kill stops them. A second kill of a run that has not ended stops its execution immediately (results are still packed). A run whose execution is lost is ended by cancel or kill with its locks released.
- An aborted run's verdict is `error`.
- `repost`: an ended run is re-queued under the same id and priority, its outputs removed and its datapack re-unpacked and re-validated.

### 10.2 Remote process control

On `linux_system` components every started command MUST run in its own process group (`setsid -w sh -c ...` over SSH, a new session locally), with the group id in `<remote_root>/.tsq/<run>/<component>/<step>.pid`. `kill` sends `SIGKILL` to `-<pgid>` for each pid file; a group is alive while `ps` lists a non-zombie member. Target requirements: a POSIX shell, `setsid`, `ps`. A host without `setsid -w` (BusyBox, embedded images) MUST still be supported: the command then runs as is and its pid file holds `t<pid>`; `kill` and the other signals collect that process and its descendants (by parent, `/proc/*/status`) before signalling them all, and it is alive while that pid is. Other classes override `kill`.

### 10.3 Daemon restart

Runs found `running` MUST be marked `error`, then their `kill` and `finally` steps run in the background (bounded by the phase timeout, 10 min by default), then their locks are released. `tsqd` serves requests meanwhile.

---

## 11. Results

The results datapack is the run folder packed with the input layout:

```
data/<slot>/input/      inputs, unchanged
data/<slot>/input_modified/   the inputs found modified or added on the component at a collect (§9.3)
data/<slot>/output/     everything collected, and steps/<index>_<step>.log: the log of each step of that slot, in execution order (§9.3)
data/<slot>/http/       saved HTTP answers
data/_sequencer/exploit/<step>/   an exploit step's configuration, keys and exploit_runner results (§6.8)
logs/                   step logs, sequencer.log
run.yml                 states, binding, verdict, step results, lab_command, files, inputs, non-conformities, campaign_run, routing,
                        replaced_steps and interventions (§9.7)
selftest.yml            self-test results, bypasses
baseline.yml            completed with the run part (§5.3)
```

- BagIt manifests MUST be recomputed over all contents. Output: `storage.results/<run>/<datapack>_results[_NONCONFORM].zip`.
- `collect` streams over SFTP (tunnelled through `tsq_ssh_jump` when set) and honours `tsq_collect: {include, exclude, max_size, check_inputs}` (`check_inputs`, default true: §9.3).
- Zip64; files over `large_files.threshold` and already compressed formats are stored uncompressed. With `mode: external`, such files stay in `<datapack>_results.data/` and are listed in BagIt `fetch.txt` with size and checksum.
- Outputs over `max_run_output` end the run in `error` after `finally`.
- Outputs are readable in the run folder while the run is in progress.
- After `retention.runs`, the run folder MUST be removed and the results zip kept. Browsing the files of a run whose folder is gone (`GET /runs/{id}/files/...`, the UI's Files tab, `tsq files`) MUST unpack the zip back into it, kept another `retention.runs` from then (marker `storage.runs/<run>/.restored`); files left out by `mode: external` are linked from `<datapack>_results.data/` and listed with `external: true`. When unpacking would leave less than `min_free_space`, files are read from the zip. `?results=true` reads the zip itself (the bare path downloads it).

### 11.1 Reviews

Results are immutable: `run.yml` and the results zip MUST NOT change after the run. A **review** is an overlay on them, an append-only journal in `storage.results/<run>/review.yml` (a campaign run's own in `storage.results/campaigns/<id>/review.yml`):

```yaml
run: <run id>
entries:
  - {id: 1, action: review, at, by, target: {kind: check | step | run, step, criteria, scenario, check},
     status: accepted | rejected, reason, comment, ref, was, reapplied_from: {run, entry}}
  - {id: 2, action: revoke, at, by, revokes: 1, reason}
  - {id: 3, action: sign_off, at, by, comment}
  - {id: 4, action: reopen, at, by, reason}
```

- A `review` entry has a `status` and a `reason` (mandatory), or a `comment` alone. `accepted` applies only to a `failed` (`FAILED`) target, `rejected` to a `succeeded` or `failed` one; an `error` target MUST NOT be accepted (its outcome is unknown: run it again). `was` records the raw status. A campaign run's entries are comments only (`target: {kind: campaign}`): its verdict comes from its runs.
- Entries are never changed nor removed: `revoke` withdraws one, the latest entry in force on a target wins. Only an ended run can be reviewed. The review is `none` (no entry), `open`, or `signed_off`; after a `sign_off` only `reopen` is accepted. Signing off a campaign run signs off the open reviews of its runs.
- `by`: the user an authenticating reverse proxy names (`X-Remote-User`, `Remote-User`, `X-Forwarded-User`, `X-Auth-Request-User`), else the one the request gives.
- **Effect** (the run *as reviewed*): a check accepted is `ACCEPTED`, rejected `REJECTED` (`raw_status` kept); its exploit step's state is recomputed from its checks (§6.8); a step review overrides the step's state (`raw_state` kept); the verdict is recomputed over the steps that count (§9.4), unless the raw verdict was not the worst of the raw steps (a cancelled run, an error of the run itself): then it stays and a warning says so; a run review overrides the verdict (`raw_verdict` kept). Accepting a failure does not run the steps it held back: a warning lists them. The campaign view, its report, the requirements coverage (§5.5) and the reports of §11.2 MUST use the runs as reviewed.
- **Re-run** (§9.6): the entries in force of the earlier attempt whose target has, in the new run, the same raw status are offered (`reapplicable`); `{action: reapply}` copies them with `reapplied_from`. Nothing is reapplied by itself.
- **Repost** archives the review to `storage.results/reviews-archive/<run>-<stamp>.yml`; the new results start without one.

### 11.2 Reports and exports

- `GET /runs/{id}/report[?sections=]` is the report of a run as reviewed, made of **sections**, in this order: `review` (verdict, review state and comments, non-conformities, interventions; option `journal`), `description` (the test description; option `inline_remote`), `configuration` (diagram of the bound stages and components with slot, role and serial number, no arrow, and a table component, assigned role, role description, serial number, rows and diagram linked on hover; from `run.configuration` of the baseline, else the lab as it is now), `issues` (known issues of its failures, issues pinned to its components between its activation and end), `criteria` (exploit checks with their review notes; option `logs`), `steps` (option `logs`: its own `logs/sequencer.log`, then each step's: size, lines, error and warning lines, the first 40 listed, a link to each), `baseline` (tool versions at generation and run, lab and datapack workspace git states with their local changes and differences, keys and versions set by hand, mismatches, component versions), `files` (each input, output and `input_modified` file of each slot: size, SHA-256 from `manifest-sha256.txt`, else computed up to 200 MB, and for inputs `unchanged`, `modified`, `added`, `removed`, or `changed` when differing from `baseline.files`; option `contents`), `requirements` (counts, both matrices of §5.5, coverage by path). `sections` is `id[.option…][.collapsed]` comma-separated (`collapsed`: folded when it opens); an unknown id or option MUST be refused; none: every section with options `review.journal` and `steps.logs`. `GET /reports/sections` lists them.
- **Header**: a run report, a campaign report and a test plan MUST start as the exploit_runner report does: the `title` and `logo` of testsuit.toml (as the UI's top bar; when it sets neither, a logo a plugin set with `report_html.set_default_report_logo()`, else testsuit's icon and title), the title in a frame (with the verdict, as reviewed), the banners (draft review, non-conformity), then a table of what it is about (run: run, datapack, submitted, ran, campaign run, runs again, ran on, results; campaign run: campaign, run, submitted, ended, duration; test plan: test definition, configuration, workspace, issued). An open review adds a DRAFT watermark across the page.
- **Checksum**: a report MUST NOT carry a seal nor a signature. `GET /runs/{id}/report` MUST give the SHA-256 of the page served (`X-Content-SHA256`); a finished export job gives that of its file (`sha256`). The UI shows it beside each download (`tsq export` prints it), to be sent with the file and checked with `sha256sum` by whoever receives it.
- An **export** of a campaign run or of a run is built in the background (`POST /campaigns/{id}/export`, `{mode: synthetic | complete, include_results}`; `POST /runs/{id}/export`, `{sections, include_results}`: the pages written are those its options ask for, `steps.logs` every log, `criteria.logs` the exploit steps' logs and exploit reports, `files.contents` previews of the input and output files, else the report alone; `mode` alone stands for the default sections without options (synthetic) or with all of them (complete)): a job `{id, state: running | done | error | cancelled, stage, done, total, file, name, size, sha256, error}` whose progress is sent as `export_progress` events (a few a second at most, not stored) and given by `GET /exports/{id}`; `POST /exports/{id}/cancel` stops it; `GET /exports/{id}/download` gives the file. An export of the same target, mode, run states and reviews is given again, not built again; a newer one replaces the older ones under `storage.results/exports/`.
- `synthetic`: the campaign (or run) report alone, one self-contained HTML file, its links to the sequencer's absolute URL.
- `complete`: every page, linked from the campaign report down: per run (`runs/<test definition>/attempt-<n>/`) its report, its own log and its step logs, exploit reports as reviewed, previews of its input files (data files plotted with plotly, at most 12 parameters and 4000 points each; text files, their first 200 kB; files over 200 MB listed only), its requirements coverage and `review.yml`; the campaign's coverage. It is **one HTML file** that needs no unpacking: each page gzip-compressed and base64-encoded inside, opened on demand (`DecompressionStream`) in a frame, plotly embedded once. Over 300 MB, or with the results zips (`include_results`), it is a **zip** of the same pages as files (`README.txt`, `assets/plotly.min.js`), which `tsq view <zip>` serves on localhost without unpacking.
- Reports list the known issues of a run's failures (§11.3), as last seen.
- A log over 2 MB is trimmed: its first and last 2000 lines, and every line between that looks like an error or a warning (a word among `error`, `fail`, `failed`, `failure`, `fatal`, `critical`, `exception`, `traceback`, `panic`, `abort`, `warn`, `warning`, `denied`, `refused`, `timeout`, `timed out`, `not found`, `cannot`, `unable`, any case; at most 20000), the gaps marked.

### 11.3 Issues

**Issues file**: `issues.yml` (formerly `tickets.yml`, still read, as are datapacks and bindings written under that name), the nearest one from the test definition's folder up to the git root of its repository.

```yaml
default: <source>                    # OPTIONAL, default: the first source
classes:                             # OPTIONAL: what several sources share, with variables
  <class>: {backend, label, description, options, credentials, labels, requirements, filter,
            vars: {<name>: {mandatory: true | false, value: <default>, help}}}
sources:
  <source>: {backend: gitlab | github | jira | redmine | <plugin>, label, options: {...},
             credentials: {<name>: env:<VARIABLE> | file:<path>}, labels: [<label>...], requirements: {...},
             filter: {...}, vars: {<name>: <value>}}
  <source>: {class: <class>, label, vars: {<name>: <value>}}        # a source of a class
routes: [{source, testdef | step | criteria | check: <glob>}...]    # where a new issue goes: the first that matches
requirements: {labels: "req:{id}" | false, text: true, jira_links: true, add: true}
```

- Credentials MUST be references (§5.5); a literal value MUST be refused. A source signs in one way: its credentials MUST be those of one sign-in method of its backend (`auth_methods`, e.g. GitLab `token` or `oauth_token`; Jira `email`+`token`, `token`, or `user`+`password`; Redmine `api_key` or `user`+`password`), else the file MUST be refused. Every built-in backend takes `verify`: `false` (also written `"false"`/`no`) does not check the server's certificate, a path is the CA bundle that signs it (relative to the file's folder). Generation MUST copy the file, as written, to `definition/issues.yml` (it is not a source of the baseline); a file that does not read fails it, unless `--nocheck`. The sequencer reads a run's sources from it and resolves the credentials on its host (`file:` relative to the `[sequencer]` table of `testsuit.toml`'s folder).
- Built-in backends: `gitlab` (`url`, `project` or `group`; `token` sent as `PRIVATE-TOKEN`, or `oauth_token` as a bearer), `github` (`url` of the API, `repo` or `org`, `web`; `token`), `jira` (`url`, `project`, `issue_type`, `jql`, `cloud`; Cloud: `email` and `token`, basic; Server and Data Center: `token`, bearer, or `user` and `password`; REST API v2), `redmine` (`url`, `project` and its subprojects, `tracker` of new issues, `markup`: `textile` or `markdown`; `api_key` sent as `X-Redmine-API-Key`, or `user` and `password`, basic; REST API; no labels: an issue's labels are its tracker and category, and a new issue's are not sent; text search needs Redmine 5.0). A `group`/`org` source spans several projects: its ids are `<project>#<n>` and creation names the project.
- **Classes and variables** (as for requirement sources, §5.5): a source of a class gives only `class`, `label` and `vars`; it takes the class's keys. `{{ name }}` (Jinja2, sandboxed, an unknown variable an error) in the label, options, credentials, labels and filter is rendered with the source's variables: a class's, their value given by the source else their `value`; a mandatory one with no value, a key a source of a class MUST NOT set, or a variable the class does not declare, MUST be refused. A direct source MAY declare its own `vars`. Rendered credentials MUST still be references.
- **Filter** (`filter`, of a source or a class): the issues of its tool a source keeps, wherever it is read (listed, searched, matched to requirements, the draft's duplicates); every condition given MUST hold. `state`: `open`, `closed`, `all`; `labels` (all of them), `any_labels`, `not_labels` (case independent); `text`, `not_text` (a regular expression searched in the title and text), `title` (in the title), case independent; `projects` (globs on the project of a group source's issues); `authors`, `assignees`; `created_after`, `created_before`, `updated_after`, `updated_before`: an ISO date or date-time (UTC unless given), or a time ago `<n>d|w|m|y`. `state` and `labels` MUST be asked of the tool; the rest is applied to what it returns, at most 5,000 issues read for one search. An issue read by its reference is not filtered. A filter that does not read MUST refuse the file.
- **References**: `<source>#<id>`, `#<id>` or `<id>` (the default source), a Jira key (the Jira source of its project), or the issue's URL.
- **Target and fingerprint**: what failed in a run (as reviewed, §11.1): a check not met, a step `failed` or `error`, the verdict when not `succeeded`. Its fingerprint is a hash of the test definition and the target (a step's slot left out): the same in every run.
- **Binding**: an issue bound to a target of a test definition, by its fingerprint, in `storage.results/issues/bindings.yml` (`{id, fingerprint, testdef, target, issue: {source, id, key, title, state, url, type?, type_color?, type_icon?}, run, created, note, by, at, removed: {by, at, reason}}`). It is a **known issue** of every run of that test definition that fails there, until unbound (with a reason; the binding stays in the history). Binding the same issue to the same target twice MUST be refused.
- **New issue** (`POST /runs/{id}/issues/draft`, then `{action: create}`): source by the routes, else the default; title `[tsq] <testdef>: <target> <status>`; a body with the run (its verdict, raw verdict, end), datapack, campaign run, resources bound, links to the run, run report, exploit report and log (the sequencer's URL), the requirements the target verifies, the lines of its log that look like errors (else its last ones, at most 40), who reported it, and `tsq:fingerprint=<hex>` (in an HTML comment where Markdown renders it); in the markup of its tool (`markup` of the backend): Markdown, wiki markup for Jira, Textile for Redmine unless `markup: markdown`. Labels: the source's, and one per requirement (`requirements.labels`, when `add`). **Type** (`types: [{name, label?, default?, color?, icon?}]` and `type` in the draft, `type` in the create body), as the backend lists them (`issue_types(project)`): GitLab, the scoped labels `type::<name>` of the project or its groups (or of the group), set as that label (replacing any other `type::`), else GitLab's `issue_type` (`issue`, `incident`, `task`); GitHub, the organization's enabled issue types (none for a user's repository); Jira, the project's issue types (no sub-task); Redmine, the project's trackers. Proposed: for a failure the source's default (Jira `issue_type`, Redmine `tracker`, GitLab `issue`), else a bug-like type, else the first; for a succeeded run an improvement-like type (improvement, enhancement, feature, story, task, request), else the default. An unknown type MUST be refused. Every field MAY be changed before it is sent. The draft lists the issues already bound to the target and the open issues of the source holding its fingerprint. A person MAY give their own token to create it in their name: it MUST NOT be stored nor logged. A Jira issue gets a remote link to the run report.
- **Existing issue** (`{action: bind, issue, note}`): it MUST exist.
- **Long lists**: the sequencer MUST read a source's list in the background, a page at a time (100 issues), showing each page as it comes and the progress (`read`, and `total` when the tool gives it: GitLab `X-Total`, Jira Server `total`, Redmine `total_count`, GitHub an estimate from its last page), at most 10,000 issues a source. Once read, a list older than 5 minutes MUST be refreshed with only the issues updated since its last reading (2 minutes earlier, any state: those closed or out of the filter leave it; backends whose `search` takes `since`), and read whole again every 6 hours or when asked (`refresh`); the list read so far stays shown meanwhile. Lists are kept on the host (as the requirements, §5.5) and shown at once after a restart, then refreshed. A backend reports its pages with `paged(issues, read, total, exact)`.
- **Pin**: an issue pinned to one or several lab components (a board that resets, an instrument out of calibration), in `storage.results/issues/pins.yml` (`{id, workspace, issue: {source, id, key, title, state, url, type?, type_color?, type_icon?}, components: [{id, by, at}], unpinned: [{id, pinned: {by, at}, by, at, reason}], note, by, at, seen_at, removed: {by, at, reason}}`). Its sources are those of the `issues.yml` of a tests repository of the sequencer (`workspace`: its id, `server.workspaces` or added from the UI), read where the sequencer has it, credentials resolved on its host. An issue has at most one pin per workspace: pinning it again adds the components it lacks, and pinning it to components it is already on MUST be refused, as a component absent from the lab. Unpinning (from one component or all, with a reason) moves the component to `unpinned`; a pin left on none is `removed` and stays in the history. A component's open pinned issues are listed in its details (`GET /components/{id}/issues`); with `start` and `end` (a run's activation and end), the pins that were on it at some time in between, whatever their state: what a run report lists for the components a run used. `GET /components` gives each component's count of open pinned issues as last seen. API: `GET /issues/workspaces` (the workspaces and their sources), `GET /issues/search?workspace=&source=&q=` (open issues to pick), `GET|POST /issues/pins` (`{workspace, issue, components, note}`), `POST /issues/pins/{id}/unpin` (`{component?, reason}`).
- Issue states are read from the tools at most every 5 minutes (a cache; `refresh` reads them again) and kept in the bindings and pins as last seen; the campaign view, its report and the run reports use those, with no call.
- **Requirements of an issue**: *derived*: those the links of its bound target verify (a check's links, a step's check links, every link of the test definition for the verdict); *explicit*: a label matching `requirements.labels`, the id of a known requirement as a whole word in its title or text (`text`), a Jira issue link to it (`jira_links`). The Editor's Requirements view gives, per requirement, the open issues about it and why (`via`).

---

## 12. Interfaces

### 12.1 CLI (`tsq`)

```
tsq submit <zip> [--priority N] [--baseline F] [--wait] [--follow]
tsq submit-campaign <folder> [--priority N] [--wait]
tsq campaigns | campaign <id> [--cancel | --kill]
tsq priority <run> <N>
tsq validate <zip | testdef.yml> [--lab F] [--setup-config C]
tsq run <zip> --local [--follow]
tsq queue | runs [--state S] | show <run> | logs <run> [--step S] [-f]
tsq cancel | kill | repost | rerun <run>
tsq manual <run> [--step S] [--tick N]... [--bypass N REASON]... [--nonconform] [--done [--comment C] | --fail WHY | --redo-from S]
tsq step <run> <step> next | run-again | continue [--reason R]
tsq step-mode <run> off | each | breakpoints [--breakpoint S]... [--clear S]...
tsq stages | components
tsq hold | release | maintenance [--note T] | resume <stage | component>
tsq selftest [<stage | component>]
tsq files <run | zip> [<path>] [--results] [--get]
tsq review <run> [--accept | --reject <target> --reason R [--ref X] | --comment C [--on <target>] | --revoke N --reason R
               | --sign-off [--comment C] | --reopen --reason R | --reapply] [--by U]
tsq review --campaign <id> [--comment C | --sign-off [--comment C] | --reopen --reason R]
tsq issue <run> [--on <target>] [--link <issue> [--note N] | --create [--source S] [--project P] [--title T] [--label L]... [--yes] [--my-token]] [--refresh]
tsq issue --unbind N --reason R
tsq export <run | --campaign id> [--synthetic] [--with-results] [-o <file | folder>]
tsq view <zip> [--port N] [--no-browser]
tsq lab status | reload [--pull [<rev>]]
tsq config
```

`--wait` exit status: `0` succeeded, `1` failed, `2` error. A unique prefix of a run id identifies it. A review target (§11.1) is `run`, `step:<phase>:<step>` or `check:<step>::[<scenario>/]<check>`; `--by` defaults to `$TSQ_USER`, else `$USER`. `tsq issue --create` shows the issue and asks before creating it (`--yes`: without asking); `--my-token` reads the person's token from `$TSQ_ISSUES_TOKEN`.

### 12.2 REST API

FastAPI, OpenAPI at `/docs`. Core resources:

| Method and path | Purpose |
|---|---|
| `POST /runs` (multipart zip, priority), `GET /runs`, `GET /runs/{id}`, `PATCH /runs/{id}` | submit, list, inspect, change priority |
| `POST /runs/{id}/cancel \| kill \| repost \| retry` | §10, §8.4 |
| `POST /runs/{id}/rerun`, `POST /runs/{id}/manual/{step}` | run a campaign's datapack again (§9.6), answer a manual operation (§6.9) |
| `POST /runs/{id}/control`, `POST /runs/{id}/steps/{step}/{next \| run_again \| continue}` | step-by-step mode and breakpoints, operator actions on a step (§9.7) |
| `POST /campaigns` (multipart manifest, datapacks, priority), `GET /campaigns`, `GET /campaigns/{id}`, `GET /campaigns/{id}/report`, `POST /campaigns/{id}/cancel \| kill` | campaign runs (§9.6) |
| `GET /runs/{id}/pipeline`, `GET /runs/{id}/logs/{step}`, `GET /runs/{id}/files/{path}` | expanded pipeline, logs, files (HTTP range) |
| `GET /stages`, `GET /components`, `POST /{stages\|components}/{id}/{hold\|release\|maintenance\|resume}` | resources |
| `GET\|POST /components/{id}/probe`, `POST /components/{id}/bypass`, `GET\|POST /components/{id}/commands[/{cmd}]` | probe report, bypass, manual commands |
| `POST /components/{id}/connection` | SSH connection test, on new connections, hop by hop through `tsq_ssh_jump`: reach (TCP, or tunnel from the previous hop), host key, login; then shell, remote root, SFTP on the component. Stops at the first failure. Each step gives its OpenSSH equivalent (`command`, checking host keys as the sequencer does: pinned keys written to a known_hosts file of its own) and, failed, its usual `fixes`; a failed tunnel tells a jump host refusing tunnels from one failing to reach the component |
| `POST /selftest`, `GET /lab`, `POST /lab/reload`, `GET /lab/changes`, `GET /lab/view`, `GET\|PUT /lab/layout` | lab |
| `GET\|POST /runs/{id}/review`, `GET\|POST /campaigns/{id}/review`, `GET /runs/{id}/report`, `GET /runs/{id}/exploit/{step}/report` | reviews and reports (§11.1, §11.2); `GET /runs` and `GET /runs/{id}` give the verdict as reviewed beside the raw one |
| `GET /runs/{id}/description[?inline_remote=true]` | the description document of the run's test definition, one HTML page (§5.2.1) |
| `GET /runs/{id}/issues[?refresh=true]`, `POST /runs/{id}/issues/draft`, `POST /runs/{id}/issues` (`{action: create \| bind}`), `GET /runs/{id}/issues/search?q=&source=&state=`, `GET /issues/bindings`, `POST /issues/bindings/{id}/unbind` | issues bound to results (§11.3) |
| `POST /runs/{id}/export`, `POST /campaigns/{id}/export`, `GET /exports/{id}`, `POST /exports/{id}/cancel`, `GET /exports/{id}/download` | exported reports (§11.2) |
| `GET /runs/{id}/requirements[/report]`, `GET /campaigns/{id}/requirements[/report]` | requirements coverage of a run or of a campaign run (§5.5), JSON or one HTML page; `GET /campaigns/{id}/report` includes it |
| `GET /events` | Server-Sent Events: state changes, log lines, `review`, `issue`, `export`, `export_progress` |
| `GET /health` | `{ok, started_at, lab, testsuit}` (`testsuit`: tsqd's version): the testsuit app probes tsqd with it |
| `/edit/...`, `/exploit/...`, `/plot/...` | Editor mode only (§12.4) |

### 12.3 GitLab runner

A gitlab-runner Custom executor (`gitlab/`): `config` declares the builds dir, `prepare` checks `tsqd`, `run` builds the datapack and calls `tsq submit --wait --follow` (trace = run log, job status = verdict), `cleanup` cancels the run if the job was cancelled.

### 12.4 Editor

Enabled by `server.editor`. It edits the files the CLI reads and MUST NOT add semantics the files cannot express.

- **Sessions**: a scratch git clone of one repository on one branch, or in place on the folder (on its checked-out branch; on a detached HEAD, such as a lab on a tag, the push goes to the requested branch, else the upstream default branch (origin/HEAD, else main or master, else the only branch fetched), and the folder stays detached on the pushed commit). Several browsers MAY share a session; each save carries the base version of the file and MUST be refused (409, with the current file) when the file changed.
- **Writes** keep comments, key order and layout (ruamel.yaml); a new string of several lines is written as a `|` block when that keeps it exactly.
- **Push**: commit in the user's name, optional tag, push with credentials supplied in the request; credentials MUST NOT be stored or logged, and tsqd MUST NOT push with its own credentials (agent, credential helper, `insteadOf` rewrites). A rejected push applies nothing.
- **Pull** (`POST /edit/sessions/{id}/rebase`, credentials as for a push, optional): fetch the session's branch and put its changes not pushed on top of the latest commit (in place: its own commits replayed, never dropped); a conflict leaves the files with markers. The result says whether the base moved (`updated`). The Editor offers it on a workspace session; the Datapacks page pulls a workspace's folder by fast-forward (`POST /edit/repositories/{id}/pull`).
- **Lab changes** apply only on reload (§4.9).
- **Workspaces** (tests repositories): `server.workspaces` (ids `workspace<i>`) and those added by git URL (`POST /edit/repositories {url, branch, name?, path?, personal?}`, cloned single-branch into `<storage.root>/workspaces/<id>`, listed in `<storage.root>/workspaces.yml` as `{id, url, branch, path, by, at, owner?}`; `DELETE /edit/repositories/{id}` only when clean). An added one is **shared** (no `owner`: added and removed by an admin) or, with `auth`, **personal** (`owner`: the editor who added it; seen, with the sessions on it, only by its owner and admins, removed by them; any other user gets 404). Ids are unique across all of them. `GET /edit` lists those the user sees (`repositories[].personal`, `.owner`) and says whether personal ones can be added (`personal`). Downloading a workspace's files (`.../archive`) follows removal's rule. Without `auth`, every workspace is shared.
- **Generate** runs the `datapack` tool with optional keys set by hand and dataset versions set by hand (§5.3).
- **Campaigns**: the Datapacks page lists the campaign files of a repository; for each, its entries, the datasets they import against the versions it pins (one not pinned is a problem that blocks generation), and its routing tags checked against the lab. Its keys: one row per key its entries ask (`user_keys`, shared by name, with the choices they have in common; none in common is a problem) or the campaign pins. It generates a campaign, asking the keys not pinned (remembered per campaign in the browser), and submits it (§9.6). The All runs list groups the runs of a campaign run under it, an earlier attempt greyed under its re-run; its page shows the report and runs an ended datapack again.
- **Test plan** (§5.2.2): **Test plan…** on the Datapacks page, beside **Generate…**.
- **Description document** (§5.2.1): the test definition form has a **Description document** section (its file, picked among the Markdown files of the session, and its rendering as saved, with its problems); the Datapacks page shows it first, under the test definition's name; the Run page has a **Description** tab when the run's datapack holds one. Each is shown in a frame where no script runs; **Show the remote contents** has the server fetch and embed them.
- **Manual operations**: the step palette and form edit a `manual` step (§6.9). The Run page opens the dialog of the operation the run waits for (its Markdown text and pictures, its checks, Done, Failed and Redo from); All runs and the campaign page flag the runs that expect one.
- **Operator controls** (§9.7): the Run page has a step mode selector (off, after each step, at breakpoints), a banner per paused step (**Continue** (next), **Run again**, and **Accept** (continue) for one that did not succeed), the same actions on the selected step of the running phase, a breakpoint tick box on any selected step of a run not ended, started or not (ticked at first for a breakpoint the pipeline writes; unticked, it is cleared for the run), a tag on the step card of a written breakpoint (`always`, `on_error`, struck when cleared) in the run graph and the pipeline editor, and in the run graph of a run not ended, before they happen, of a breakpoint ticked for the run and, in mode `each`, of every step still to come (**⏸ each step**), the breakpoints still to come listed above the graph (each selecting its step), the card of a paused step blinking in the run graph (**⏸ waits for you**; still under reduced motion), the banner of a paused step saying when it times out (**⏱ the run ends in error in … without an answer**, in red in its last 5 minutes), after a breakpoint timeout a red banner in place of the run's reason (**⏱ Breakpoint timeout: the run ended in error**: the step, the timeout, when it paused and ended, what was skipped) and the step's card tagged **⏱ breakpoint timed out**, the pass of a step run again, and the list of operator actions; All runs and the campaign page flag paused runs; a run waiting for a person (paused, or a manual operation to do) blinks, its card in the Queue and its row (and its campaign's) in All runs.
- **Step not run yet**: on the Run page, a step that has not started shows what it will run: its own script (`run`, `python`), or for a `do:` step the lab command of each slot on the component bound to it, or, the run not bound yet, on the first component of the lab that could take it (`GET /runs/{id}/steps/{phase}:{step}/command`: `{step, action, live, script?: {kind, text, segments?, slots?}, commands: [{slot, name, component, bound, source, kind, text, segments?, params_problem?, via?, timeout?, detach?, problem?}], with?}`). A shell script (`run`) MUST be shown with its keys evaluated (`segments`, as for a command run by hand §4.8: each value with the key it comes from, shown when pointed at, or why it cannot be evaluated yet and the keys it lacks), with the keys the step will run with: those of the run executing now (`live`: its slots bound, their remote roots resolved), else as near as the run's records give them (remote roots as configured); a step's own script on several slots per slot (`slots`), a lab command with its parameters (its defaults, then the step's `with:`) and its `via`. `text` keeps it as written; the other kinds are shown as written. Shell commands are drawn with shell syntax colors there, in the Editor's command field and in the commands of a component in maintenance.
- **Lab from a run**: the state of a component on a run's Resources tab opens the Infra tab in a new browser tab on that component's probe report (`#/lab?probe=<component>`); a component an operator keeps out says why after its state (`idle (maintenance)`, `idle (hold)`: `GET /runs/{id}/resources` gives `maintenance` and `hold` of each component and lab stage).
- **Test definition of a run**: `GET /edit/runs/{id}/testdef` gives where the test definition a run was generated from is now, in a tests repository the user sees, `{repo, file, label, match}` (`match`: `path`, the file of `datapack.yml` `testdef.file` in the repository's folder; `git`, the same remote and path in it; `id`, the only test definition with its id), else `{repo: null}`; the Run page then has **Edit**, opening it in the Editor (in place, a new browser tab).
- **Run graph**: a click on its background (or on a frame, a comment card) closes the details of the step; a running `delay` step shows a bar and a countdown on its card and above its log, a transfer (upload, `collect`, `pull`) its progress bar; a running exploit step the overall progress of exploit_runner on its card, and in its details the bars of the exploit Run page (the run, each session, each test run check by check; kept once it ended); a sub-pipeline is drawn apart from the steps and the finally lane, as a stack of cards in its own color with a layers icon (its frame in the run graph, its `uses` step in the pipeline editor).
- **Inputs changed on the target** (§9.3): when the run's `inputs.conform` is false, the Run page shows a banner linking to the Files tab. The collect step's details list, per slot, whether its inputs were found unchanged, or each file modified, added or removed with its size before and after. The Files tab lists the changed inputs above the tree and marks them in it (the original, and the collected version in `input_modified/`; a folder holding some, closed, shows their count). A changed input opened shows both sizes and SHA-256; for a modified text file (no NUL byte, valid UTF-8, 10 MiB at most each side) a diff of the whole contents of both versions (side by side or inline), then the file as any other (table, quick plot); a binary file shows sizes and checksums only. The Editor's component class form has a **Check inputs** toggle (`collect.check_inputs`).
- **Command of a step**: in the pipeline editor, **Command details…** on a `do:` step's form shows what the role of each slot offers (description, parameters) and how each lab component that can be bound implements it (what it runs, its defaults, where it is defined, its comments), each with **Edit**, opening the lab in the Editor on that command (as on the Run page). The manual commands of a component (§4.8) are listed by name, in alphabetical order.
- **Requirements**: the Datapacks page has a Requirements subtab: its sources as cards (`source_cards`: `{name, backend, label?, default?}`), and the path tree of the source picked, or of every source (each a top node of the tree and of the requirement paths) when none is picked; a source picked keeps only its requirements and the links to them. The report covers the same (and the node picked: `node`, `children`) and states it (`scope`: sources, node, campaign) (requirements.yml, kind `requirements`), with per node the coverage of its requirements over the latest ended run of each test definition (else the test definition, linked only), said on the page and in the report (**Coverage (latest runs)**; each test gives `run`, `verdict` and `ended`), a status opening the list of the runs it comes from (each a link to its run), optionally restricted to a campaign's test definitions; the requirements of the node (with or without its sub-nodes), each with its text, status and links; and the matrices of §5.5 (`GET /edit/sessions/{id}/requirements[/report]?source=&campaign=[&node=&children=]`; `POST /edit/sessions/{id}/requirements/test` reads one source, as saved or as given (`spec`), whole or up to a stage (`upto`: `step:<N>`, `list`: the first page, `details:<N>`: that details call for the first requirement of the list; `ids`: the steps and the whole list, the id and title of each requirement; `item:<id>`: the steps, the list up to that requirement, then each field evaluated alone, `fields: [{field, from: list | details:<N>, jq, value | error, default?}]`, with `item_vars` and the list item; with `expr` (Debug), any jq expression on what that stage's jq reads, with the variables known there: a step's answer, the list's first page, a details call's answer for the first requirement, a list item or (`on`: `details:<N>`) a details call's answer for it: `expr: {jq, on, values (at most 50) | error, count}`), and returns each call to the server (`calls: [{call, method, url, headers, body, status, reason, seconds, answer, extracted, items, next, error}]`, at most 30, credentials masked as `***`; the cache of steps not used; the test calls for at most 30 s, after which the next call fails with `stopped: the test takes more than 30 s`); `GET /edit/sessions/{id}/requirements/item?source=&id=` reads one requirement in full, as generation does, for a requirement opened in the tab; `GET /edit/sessions/{id}/requirements/search[?path=]` lists every active requirement of every source by reference, for the quick search of the test definition's `reqs`). The synthesis of a test definition (`POST .../synthesis`) includes `requirements`: `{items: [{key, title, path, status, url, version, found, by}], problems, warnings}`, or null when it lists none. `requirements.yml`, and a file a `yaml` source names, have a form (schema `requirements`): classes (a source written once with class variables, each source of it giving only their values and its label; Detach copies the class into the source; a test of a class asks for test values, kept in the browser; the test API takes `class`, `values` and `classes`, the classes as being edited), sources (backend among those registered, with the `description`, `options_help` and `credentials_help` the backend declares; credentials only as `env:<VARIABLE>` or `file:<path>`), default source, node labels and requirements; their problems are those of reading the sources (a credential not set, or its file not readable, on the host: a warning). The test definition's problems include its unknown or inactive requirements and those of its checks (errors), and pinned versions that changed (warnings) (§5.5).
- **Reviews** (§11.1): the Run page shows the verdict as reviewed (the raw one beside it), Accept, Reject and Comment on each check, step and the verdict (who, why, comment, reference; who is remembered in the browser), and a Review tab: the journal, Revoke, the reviews of the earlier attempt to reapply, Sign off and Reopen. All runs and the campaign page show the verdicts as reviewed and the review state; the campaign page has its review (comments, sign-off). **Exports** (§11.2): an Export button on the Run and campaign pages (synthetic or complete, results zips or not) with a progress bar, Cancel and the download; a topbar badge lists the exports running.
- **Issues** (§11.3): the Datapacks page has an Issues subtab: its sources as cards (`GET /edit/sessions/{id}/issues`: `{file, sources: [{name, backend, project, label, url, default, group, capabilities, class, vars, filter}], default, routes, requirements, backends}`) with Test connection (`POST .../issues/test {source, data?}`, `data` the file as being edited: count, first issues, projects of a group, `types: {list, origin, failure, improvement, seen} | {error, seen}` (the types a new issue can have, where they come from, those proposed for a failure and for a green run, and how many of the issues read have each type), each call with credentials masked, or the error), and their issues (`GET .../issues/list?source=&state=&q=&refresh=&find=&only=reqs|bound&offset=&limit=`: a page, `limit` at most 500, of the lists as read so far (§11.3 Long lists), newest first; `q` is searched by the tools, `find` words of their key, title, labels or assignees; `{issues, total, offset, limit, listed, with_requirements, bound, errors, loading: {<source>: {read, total, exact, mode: first | since | whole}}, read_at}`: a page answers at once with what is read so far, the UI polls while `loading`), each with the requirements it names and the results it is bound to (an issue has `type`, `type_color`, `type_icon` when its tool gives them: a GitLab `type::` label and its colour, else its `issue_type`; a GitHub issue type and its colour; a Jira issue type and its icon; a Redmine tracker. ◉ is drawn in the colour of its type, the tool's, else red for a bug-like type, blue for an improvement-like one, purple for a task, else green when open and grey when closed, faded when closed; the UI shows the Jira icon instead when it loads); without an `issues.yml`, it offers to create one. `GET .../requirements` adds `issues: {<requirement key>: [{issue, via}]}` (open issues; derived and explicit) and `issues_errors`; the Requirements view shows ◉ per requirement, a filter on them, and the issues of a requirement opened. The Run page has ◉ Issue… on each failure (check, step, verdict) and on the verdict of a succeeded run (an improvement: title `[tsq] <testdef>: ` to complete): the draft to edit and create, or an existing issue to search and bind; the known issues of a failure beside it, with Unbind; an Issues tab. The campaign page and report list the known issues of each run.
- **Criteria**: the datapack overview lists the criteria the exploit steps name (§6.8), per step with their data, and the scenarios of the test definition no step uses. The criteria editor marks each scenario with the steps that check it.

### 12.5 The testsuit app

`testsuit [start] [--config F] [--listen H:P] [--folder D] [--no-browser] [--background]`, `testsuit status [--json]`, `testsuit stop`. When an app already answers at `ui.listen`, `start` opens the browser on it (and posts `--folder` to it) instead of starting another. `--background` starts the server as a process of its own with `--no-browser` (on Windows `CREATE_NO_WINDOW`, so neither it nor its child processes show a console; elsewhere a new session), its output in `testsuit-console.log` of the user's configuration folder, waits until it answers, then opens the browser and returns 0; while it waits it shows how the start goes, from a one-line file the server rewrites every 0.25 s (`testsuit-starting.txt`, path passed in `$TESTSUIT_STARTUP_PROGRESS`: the count of Python modules loaded, the last one, the phase): in a console one line redrawn (elapsed seconds, a bar towards the count of modules of the last start of the same modes, kept in `testsuit-startup.txt`, else the one the portable build measured by starting the app once, `testsuit/app/startup-modules.txt` of the app zip), elsewhere a line per phase; when the server's modules have no compiled `.pyc` yet (a first start from that folder) it first says that this start may take a minute and that this is expected; when the server ends before answering, it prints that output and returns its exit code; it is stopped by `testsuit stop` or the UI's Stop button (`POST /app/stop`). One server on one port (`ui.listen`, `127.0.0.1:8650`) serves the web UI and the APIs of the modes turned on; only that port is exposed. Its configuration, `testsuit.toml`, is located by `--config`, else `$TESTSUIT_CONFIG`, else `./testsuit.toml`, else the user's configuration folder (`%APPDATA%\testsuit`, `~/.config/testsuit`); none: the defaults. Relative paths are relative to the file; unknown keys are errors; `[git]` (`ssl_ca_info`: a CA bundle, a missing file an error at the start; `ssl_backend`: `openssl` | `schannel`, Windows only) MUST reach every git command of testsuit and of its child processes as `GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_<n>`/`GIT_CONFIG_VALUE_<n>` (`http.sslCAInfo`, `http.sslBackend`, and `http.schannelUseSSLCAInfo` with both), after the entries already in the environment, and MUST NOT turn the certificate check off; any value written `env:NAME` is replaced by the environment variable NAME (a variable not set is an error naming the setting; the `sources` and `destinations` tables are not substituted: their credentials keep their `env:` references). A sample, `testsuit/app/samples/testsuit.toml` (packaged), MUST hold every key below commented out (`#key = value`, explained) and an example of every built-in source and destination type with all its fields; its variant `testsuit-local.toml` (`modes = ["exploit"]`, `ui.listen`, `ui.browser`, `exploit.remote = false`, `tools.enabled` set) is derived from it (`testsuit.app.sample_config`). The portable Windows zip (`testsuit.cmd`), run with no argument (a double-click, its shortcut), MUST start the app with `--background` (no console window left; run again, a browser tab on the running app), and with arguments MUST run the app in its console as given. It MUST read the `testsuit.toml` of its own folder (by `TESTSUIT_CONFIG`, unless `--config` or `TESTSUIT_CONFIG` is given), not that of the user's configuration folder nor of the working folder, and copies that variant there when no file is there (else the one of an earlier version from `%APPDATA%\testsuit`), never over one, the app zip holding none; it MUST ship as zips only (no installer `.exe`; no conda package), unzipped and run by the CI before being kept (`tsdata.cmd` runs the tsdata command from it); the app zip also holds `create-shortcut.cmd`, which MUST create a `testsuit.lnk` (Desktop and Start menu, or the folder given) running that folder's `testsuit.cmd` through `cmd.exe /c` (so that it can be pinned to the taskbar), minimized, with the `testsuit.ico` of that folder, and the CI checks it. The zip MUST ship `create-shortcut_legacy.ps1` and `testsuit_legacy.ico`, never `create-shortcut.ps1` nor `testsuit.ico` (so that a customized one is not overwritten by an update): `create-shortcut.cmd` creates each from its legacy one when missing; no zip MUST exceed 115 MB (the corporate download limits). Every zip MUST hold its files under the folder `testsuit/install` (and nothing else), so that unzipped in `%APPDATA%` they give `%APPDATA%\testsuit\install`, beside the user's configuration folder; the CI checks it. The full one is layered, all zips of one folder unzipped in the same place: an app zip (testsuit and its web UI in `app\`, the launchers, a few MB, the only one a new version needs) and the libraries (the Python and `Lib\site-packages`) in two zips (`build.sh` fails when a part is over). Each part of the libraries has an id of its own, a hash of the Python version and of what the wheel requires of that part (part 2: its heavy libraries and numpy; part 1: the rest), in the name of its zip and in a `deps-part1-<id1>.txt` / `deps-part2-<id2>.txt` of their folder; the app zip holds `app\deps-needed.txt` (`<id1> <id2>`) and the launchers MUST refuse to run (status 3, a message naming the zips) when a marker they need is missing (`tsdata.cmd`: part 1; `testsuit.cmd`: both). A part is published again only when its id changes.

| Key | Default | Meaning |
|---|---|---|
| `modes` | `["exploit"]` | `sequencer`, `exploit`: at least one |
| `title`, `logo` | `testsuit`, none | UI branding (a file or an http(s) URL) |
| `ui.listen`, `ui.browser` | `127.0.0.1:8650`, `true` | the one port; open the browser at the start |
| `ui.base_path` | none | a sub-path a reverse proxy passes on: everything is served under it (root_path), anything else redirected to `<base_path>/ui/` |
| `ui.public_url` | none | the URL users open, printed and in `/app/info` (`url`) |
| `ui.trusted_proxies` | `[]` | addresses whose `X-Forwarded-For`/`-Proto` are believed |
| `ui.theme` | `blue` | the color theme of the UI, for every user (light and dark): `blue`, `teal`, `forest`, `violet`, `copper` or `graphite`; another value is an error. The language of the UI (en, fr, it, es, de, ca, br) is each user's, kept in their browser (`localStorage`), never in the config; the config's texts show as written |
| `ui.splash.enabled`, `ui.splash.duration`, `ui.splash.fade_in`, `ui.splash.fade_out`, `ui.splash.image`, `ui.splash.text`, `ui.splash.font`, `ui.splash.font_size`, `ui.splash.color`, `ui.splash.color_dark` | `true`, `1.0`, `1.2`, `0.8`, none, the title, Verdana with fallbacks, fitted, the theme's text color, `color` | the splash screen of the UI: seconds it stays (0 to 60; 0: off), on an opaque blank background from its first paint (the app never shows under it): its content fades in (`fade_in`, 0 to 10 s, default 1.2, once the logo and fonts are loaded or after 0.5 s), stays, then the whole splash fades out (`fade_out`, 0 to 10 s, default 0.8) to the app; an image (a file or an http(s) URL) instead of the logo and title; the text (`text`, default the title) in a CSS font-family and color (`color_dark` in the dark theme; values with `;`, `{` or `<` are refused), of `font_size` (a CSS size: a number and px, pt, em, rem, vw, vh, vmin, vmax or %), else fitted to 40% of the window's width, at most 30% of its height. Shown once per login session with `auth` (a click hides it), else once a day per browser |
| `ui.home.enabled` | on in the exploit mode alone, off with `sequencer` | the Home page of the UI, at `#/` (and `#/home`): the whole window, the user menu at the top right, a small footer with the testsuit version and the app version (`TESTSUIT_APP_VERSION`, when set); with it and `sequencer`, the Runs tab is `#/runs-home` |
| `ui.home.background`, `ui.home.background_dark`, `ui.home.label`, `ui.home.label_color`, `ui.home.label_font`, `ui.home.label_font_size` | none, `background`, none, the muted text color, the UI's font, 6% of the window's height (28 to 56 px) | its background image (a file or an http(s) URL; `background_dark`: the dark theme's), a text written vertically along its left edge, its CSS color, font-family and size |
| `ui.home.bullets` | one for each top-level tab but Tools, and each tool | its round buttons, in order: `{title, url, color, icon, roles}`; `url`: an http(s) URL (a new browser tab), else a route of the app taken as is, `#/<url>` (`exploit`, `tools/extract`, `exploit/plot`; a leading `#/` or `/` dropped), never resolved nor checked; the default ones are routes too (`runs-home`, `datapacks`, `lab`, `exploit`, `criteria` (the exploit mode alone: Run criteria and Edit criteria), `plot`, `tools/<tool>`, `config`), one to a tab the UI does not show left out; `color`: CSS (default a palette); `icon`: a built-in name (default: the tab's; `criteria-edit`, an empty box and a pen, for `criteria`), an http(s) URL of an image, or an image file (svg, png, jpg, gif, webp, ico, relative to the config file; served by `GET /app/home/icon/{index}{ext}`); `roles`: OIDC roles or app roles (that role or higher) that see it, none: everybody |
| `exploit.folder`, `exploit.folders`, `exploit.results` | the default workspace of the last launch, `[]`, `<folder>/exploit_results` | the exploit mode's default workspace, more shared workspaces, the exploit_runner runs of shared workspaces |
| `exploit.remote` | `false` | the exploit mode and stop answer every request, not only local ones |
| `log.keep` | `30d` | how long the rolled logs of tsqd (`tsqd.log`, in the user's configuration folder, which rolls at midnight into `tsqd.log.<date>`) are kept: a duration (at least a day) or `forever`; MUST NOT let the log files grow without bound (`testsuit.log` is cut to its last half beyond 256 kB; a run's logs go with its run folder, `storage.retention.runs`) |
| `cache.folder`, `cache.reserve` | the user's cache folder (`~/.cache/testsuit/sources`), `1GB` | where the file sources are downloaded; free space a sync must leave |
| `plot.live`, `plot.live_max_rate`, `plot.live_window`, `plot.live_max_window` | `true`, `2.0`, `10m`, `24h` | the Live mode of the Plot page (below): on or off (off: no Live checkbox, `POST /plot/live*` answer 403); the most refreshes per second per source (at most 20); the time frame the page starts with; the longest one a user may follow (`s`, `m`, `h`, `d`; a start window longer than the maximum is an error) |
| `sequencer.*` (`lab`, `storage`, `server`, `queue`, `selftest`, `monitor`, `plugins`) | §3 | the settings of the tsqd started, read by it from the same `testsuit.toml` (the app passes it as `--config`) |
| `sequencer.listen` | `127.0.0.1:8640` | where the tsqd started listens |
| `sequencer.restart` | `true` | start tsqd again when it ends by itself (given up after 5 exits within 30 s of their start). Each time tsqd ends by itself, its exit code (or the signal that killed it) and its last error line (`tsqd: ...`, else the last line of a traceback, else its last line) MUST be written to `testsuit.log` and shown in the state of the sequencer (the banner of the UI), not only in `tsqd.log`; tsqd MUST print its error on stderr and exit with code 2 when it cannot use its configuration |
| `sequencer.url` | none | a tsqd running elsewhere: used, not started |
| `auth` | none | login with an OIDC provider and app roles (below); none: no login, everything open |
| `auth.issuer`, `auth.client_id`, `auth.client_secret_file` / `auth.client_secret` | (required with `auth`) | the provider (its discovery document), the confidential client and its secret |
| `auth.audience`, `auth.ca_file`, `auth.roles_claims`, `auth.scopes`, `auth.session_idle` | `client_id`, the system CAs, `[resource_access.<client_id>.roles, realm_access.roles]`, `[openid, profile, email]`, `8h` | |
| `auth.roles.guest`, `.editor`, `.admin` | `[]` | the OIDC roles giving each app role |

| Path | Purpose |
|---|---|
| `/ui/` | the web UI; it shows the tabs of the modes the viewer can use (with both modes on, the exploit mode has no Criteria tab: the criteria are edited on the Datapacks tab, §12.4; its Criteria (exploit_runner, `#/exploit`) and Plot (`#/plot`) pages are then the first subtabs of its Tools tab, before the tools; with the exploit mode alone, each tool is a top-level tab of its own, there is no Tools tab). Every URL it uses is relative (it works under a reverse proxy's sub-path) |
| `GET /app/info` | `{app, testsuit, app_version, title, logo, modes, available, local, stoppable, config, url, sequencer: {state, detail, url, managed, pid, restarts, last_exit, started_at, log, config} \| null, auth, theme, splash: {duration, fade_in, fade_out, image, session, text, font, font_size, color, color_dark} \| null, home: {background, background_dark, label, label_color, label_font, label_font_size, default, bullets: [{title, url, color, icon}]} \| null}`; `home.bullets`: those of the user's roles only, `default`: true when `ui.home.bullets` is not given (the UI then leaves out the buttons to tabs it does not show); `splash.session`: a digest of the session cookie (never the cookie), null without a login; `state`: `starting \| running \| restarting \| failed \| stopped \| unreachable` |
| `GET /app/config`, `GET /app/about`, `GET /app/plugins`, `GET /app/logo{ext}`, `GET /app/icon{ext}`, `GET /app/splash{ext}`, `GET /app/home/{light,dark}{ext}`, `GET /app/home/icon/{index}{ext}` | settings with their source, versions (`{testsuit, python, app_version, app_version_env, config, log}`; `app_version`: `$TESTSUIT_APP_VERSION`, the version of the app deployed with testsuit, null when unset), plugins of the app's process, logo, splash image (both open, without a login), background images of the Home page (with `auth`: logged in); `/app/info` gives these image URLs with `?v=<file version>` (modification time and size), so a changed file gets a new URL past the browser caches (the tab icon's included); the images are served with `Cache-Control: no-cache` |
| `POST /app/stop`, `GET /app/log`, `GET /app/sequencer/log`, `POST /app/sequencer/restart` | stop the app (and the tsqd it started); the end of `testsuit.log` (every mode); tsqd's output; restart it |
| `/seq/{path}` | the REST API of tsqd (§12.2), passed through, streamed (SSE included, sent with `X-Accel-Buffering: no`); 503 when tsqd does not answer |
| `/x/{criteria, exploit, git, plot, extract, tools, mode, folder, folders, workspaces, config, plugins}`, `/x/w/{id}/{criteria, exploit, git}` | the exploit mode, on workspaces (folders) of the machine: `criteria`, `exploit` and `git` of workspace `{id}`, or of the default one without `w/{id}` |
| `GET /app/auth/login`, `GET /app/auth/callback`, `GET\|POST /app/auth/logout`, `GET /app/auth/me` | with `auth`: the login (to the provider and back), the logout, who is logged in: `{enabled, user: {username, name, role, oidc_roles, matched, service}, sources, destinations}` (also `auth` of `/app/info`) |

- A tsqd already answering on `sequencer.listen` at the start is used, not started nor stopped. On Linux the tsqd started gets SIGTERM if the app dies.
- Unless `exploit.remote`, `/x/...` and `POST /app/stop` MUST answer only requests from the loopback interface without `X-Forwarded-For`, `Forwarded` or `X-Real-IP` (403 otherwise); `available` leaves the exploit mode out for other viewers.
- Launched while an app answers at `ui.listen`, `testsuit` opens the browser on it (and its folder on `--folder`) instead of starting.
- **Exploit workspaces**: folders, shared (`exploit.folder`, `exploit.folders`: not removable from the UI; or added by an admin) or, with `auth`, personal (added by an editor: `owner`, seen by them and admins only, removed by them). `GET /x/workspaces` and `GET /x/mode` `{mode, folder, workspace, workspaces: [{id, folder, name, personal, owner, by, at, config, default}], testsuit, recent}` (those the user sees; `workspace`, `folder`: the default one, the shared workspace opened last); `POST /x/workspaces {path, personal}` (201; the one already listed for that folder and owner is returned); `DELETE /x/workspaces/{id}` (not while one of its runs goes on; the folder is not touched); `POST /x/folder {path}` (admin) makes a folder the default workspace. Added ones are remembered in `exploit_workspaces.json` of the user's configuration folder. Each browser picks its own workspace (kept in the browser); a personal one keeps its runs in `<folder>/exploit_results`. A workspace not seen answers 404.
- **Versions**: shown on the Configuration tab (not in the top bar): `app_version`, testsuit's, tsqd's when it differs, the lab configuration's, Python's; each plugin's in its table. `testsuit status` prints `app_version` when set.
- **Login and app roles** (`auth`, `testsuit.auth`). App roles, ordered: `guest` < `editor` < `admin`; a user's app role is the highest whose OIDC roles (read from `auth.roles_claims` of the access token) include one of theirs; none: every route needing a role answers 403. Every route of the app, of `/x` and of tsqd MUST have a rule giving the lowest role allowed (`testsuit.auth.guard`: `open`, `login`, `guest`, `editor`, `admin`); a route without one MUST be refused. On top of the route: a `download=true` query needs `editor`; for routes marked `files`, a data file (a format of the data loaders other than `.txt`/`.log`, or an archive) and a results zip need `editor`; a change in an Editor session of the lab needs `admin`; a source or destination with `roles` MUST be listed, browsed and resolved only for a user holding one of them; a file source synced for `extract` needs `editor`. The login: Authorization Code flow with PKCE (S256), `state` bound to the browser by a cookie, `nonce` checked in the ID token; tokens kept by the server, in memory; the browser gets `testsuit_session` (HttpOnly, SameSite=Lax, Secure under an https `public_url`); the access token is refreshed 30 s before it expires, the session ended when that fails or after `session_idle`. A request authenticated by the session cookie with POST, PUT, PATCH or DELETE MUST carry `X-Testsuit: 1` (403 otherwise). A request may instead carry `Authorization: Bearer <access token>` (scripts, service accounts). `/seq/...` is passed on without the cookie, with the user's access token as `Authorization: Bearer`. tsqd, when `testsuit.toml` (`$TESTSUIT_CONFIG`) has `auth`, MUST check the bearer token on every route but `GET /health` (RS/PS/ES signatures against the provider's JWKS, fetched again on an unknown `kid` at most once a minute; `iss`, `aud` holding `auth.audience`, `exp`, `nbf`, 60 s leeway; no introspection), and the same rules. With `auth`, reviews and comments record the token's `preferred_username`; the reverse proxy's user headers are ignored. `tsq` sends `$TSQ_TOKEN` (or the content of `$TSQ_TOKEN_FILE`) as a bearer token.
- **Data sources and destinations** (`testsuit.toml`, `testsuit.datasources`): `[sources.<name>]` and `[destinations.<name>]`, each `{type, label?, roles?, ...the fields of its type}`; the name is stable (what the page, the API and access rules refer to). Types are registered (`register_source_type`, `register_destination_type`: kind `database` | `files`, fields, needs); built-in sources `influxdbV3` (host, token, database, table: no organization, an `org` of an older `testsuit.toml` or description file MUST be accepted and ignored), `influxdbV2`, `clickhouse` (the database loaders), destinations the same names (the `Data2Db` writers; a plugin's writer is a destination type of its `dbtype`). A field with a value is fixed, one blank or absent is filled by the user; an unknown field or type makes the entry unusable (listed with its error). A secret is `<field>_file` (a host file, relative to `testsuit.toml`) or `env:<VARIABLE>`. An entry MUST be resolved by the server by its name only, the browser sending the values of its blank fields; a value for a fixed field MUST be refused. Listings MUST NOT include secret values; the settings listing gives only names and types. tsqd reads the file of `$TESTSUIT_CONFIG` (set by the testsuit that starts it), else `./testsuit.toml`, else the user's.
- **Git of an exploit workspace** (`/x/git`, `/x/w/{id}/git`; folder in a git work tree): `GET status` `{git: {branch, commit, tag, remote, upstream} | null, folder, changes: [{status, path}], ahead, behind, login}`; `GET diff[?download=true]` `{files, patch, folder, base, branch, ahead}`; `POST revert` `{paths?}`; `POST pull` `{username?, password?, passphrase?}` fast-forward only, `{ok, commit, updated}` or `{ok: false, error, hint}`; `POST push` `{message, author_name, author_email, tag?, credentials}` commits the workspace folder's changes only, in the user's name, and pushes; a refused push MUST undo its commit and tag. Credentials MUST NOT be stored; given, git MUST NOT use a credential helper or an ssh-agent; with login on, a push MUST have them. A pull, push, clone or rebase that fails because git refuses the server's certificate MUST say so in its hint (a `[git]` setting to set), not point at the credentials. The UI's pull and push dialogs (workspace, repository, Editor) MUST remember in the browser the credentials method picked last (user and token, SSH key passphrase, or none where allowed; user and token the first time) and the user name, never a token or passphrase.
- **exploit_runner configurations in the criteria editor**: `GET criteria` lists them as `runner_configs: [{path, name, sessions, dictionaries, scenarios, error?}]`: the YAML files of the folder (up to 1 MB, not scenarios, unit tests nor test definitions) named `*.runner.yml` (whatever it holds), or holding at least one session, a top-level mapping with a `testruns_path` other than `name`, `description`, `results_path`, `defaultDataPath`, `dictionaries`, `dico_files`, `keys` (`dictionaries`: those it names in the folder; `scenarios`: the `testruns_path` of each session); a file with a `testruns_path:` key that does not read as one (not YAML, no session) MUST still be listed, with its `error`, so that it can be fixed. `GET criteria` also lists `dictionaries: [{path, used_by, keys}]`: the YAML files a test definition, a unit tests file or a configuration names as dictionaries (`used_by`: who; `keys`: its top-level keys, 30 at most), and in the exploit mode the other YAML mappings of the folder outside the test definitions' folders (`used_by` empty). `defaultDataPath` is the data of every session without its own, a session's own being its `defaultDataPath` too (both optional defaults, replaced by the data given when running it); exploit_runner MUST refuse a `data_path` (top-level or of a session), naming `defaultDataPath`. `POST criteria/runner/lint` `{path, text?}` (text: as edited, not saved) `{problems: [{file, line, severity, message, entry (session), field}], sessions: [{name, testruns_path, testruns, exists}]}`: a dictionary, data or scenario not found, a session without `testruns_path`, a `data_path` (top-level or of a session), a `testruns_path` holding no `*.mexploit.yml`, `keys` not a mapping (errors); a top-level scalar or a field of a session exploit_runner ignores (warnings). A `testrun_path(...)` path is not checked; a path outside the folder only in the exploit mode of the testsuit app. The editor shows such a file as a form (its settings, the optional ones offered to add, its sessions with their paths picked in the tree of the folders of the workspace, where only the test runs, the folders holding test runs and, when asked, the test suite files can be picked) or as YAML; a change in the form MUST keep the comments and the order of the keys of the file.
- **Quick search of the criteria editor**: `POST criteria/search` `{query, paths}` (also on an Editor session) `{matches: [{path, name, count, lines: [{line, text}]}]}`, case ignored, only paths inside the folder.
- **File sources** (`testsuit.remotefiles`; types `s3` {endpoint, region, bucket, root, access_key, secret_key, verify_tls, retention} and `nextcloud` {url, root, user, password, verify_tls, retention}, kind `files`, every needed field declared): routes `/sources` of the exploit mode (`/x/sources`) and of tsqd. `GET sources` `{sources: [{name, label, type, typeLabel, root, cache, error}], folder, error}`; `GET {name}/browse?path=` `{source, path, parent, entries: [{name, path, dir, size, mtime, cached}]}`: one folder only (paths relative to the root, `..` refused), MUST NOT list deeper; `POST {name}/sync` `{paths, use: plot | extract}` (201) starts a job, `GET sync/{id}` `{state: running | done | failed, phase: listing | checking | downloading | done, files, files_done, bytes, bytes_done, current, waiting, skipped, paths, error}`, `paths` the local copies once done. A folder synced is the data files directly in it (a data loader's format). A file whose cached copy has the same size and ETag (else mtime) MUST NOT be downloaded again. Before downloading, the bytes to download (plus those of the syncs in progress) MUST leave `cache.reserve` free in `cache.folder`, else the job fails at once. A download MUST be written under a temporary name and renamed when complete, under an exclusive per-file lock (between processes too): a second sync of the file waits (`waiting`, following the first's bytes) then reuses it. A cached file not used within its source's `retention` (default `90d`) MUST be removed (at the start, then daily), never while locked. Sources are resolved by name on the server (`RemoteFiles.source(name, use)`), credentials never sent to the browser.
- **Plot, Live mode** (`/x/plot/live`, and tsqd's `/plot/live`; `testsuit.exploit.editor.live`): `GET live` `{enabled, max_rate, window, max_window}` (seconds). `POST live` takes the plot spec with `live: {window, shown (the time frame shown, when the page asks more: its x title), width (pixels), signature, have}` and follows the fields of a database description file, or of a plain CSV file picked alone (its generic loader, read where it is: not a folder, a variant or a local copy): each one is held as the min and the max of each time bucket of the window, the bucket being the window / the plot's width rounded down to 1, 2 or 5 times a power of ten (at least 1 µs), on the grid of multiples of the bucket since 1970, each at its own time. A source MUST be refreshed at most `plot.live_max_rate` times a second whatever the number of pages, never twice at once (a poll meanwhile gets what is held, `throttled`), and after a failure again after 1, 2, 4… s (at most 30 s), the data held kept and the error given in `errors`. A database: its newest time first (`getLastTimeSec`), then the window back from it, then at each refresh from the bucket holding the newest time minus 2 s, the buckets computed by the database in its query (`loadAggregated`: InfluxDB 3 `date_bin` with `selector_min`/`selector_max`, InfluxDB 2 `window` with the `min`/`max` selectors, ClickHouse `argMin`/`argMax` by `intDiv` of the time), its connection kept while followed (released 60 s after the last poll). A CSV file: its end read back until it covers the window, then only the bytes appended up to the last complete line; a row older than the newest one read MUST be dropped (counted in `dropped`); a file that shrinks or is replaced is read again. The answer is the whole figure when the page's `signature` (its lines: name and field) differs or `have` is missing, else `series: [{index, since, x, y}]` for each line followed, the points from `since` (the bucket of `have` minus 2 s) on; with `start`, `newest`, `lag`, `bucket`, `window`, `traces`, and `status` `{state, kind, error, retry, last, quiet, empty, took}`, the worst over the sources followed: `error` when a refresh failed (`kind`: `credentials` (refused), `unreachable` (network, server down), `missing` (a file gone) or `query` (anything else); `retry`: seconds before the next try), else `quiet` when the sources answer but brought no new value for 10 refreshes (at least 5 s) or hold none (`empty`), else `slow` when the last query took longer than a refresh, else `ok`; `last` and `quiet` are the seconds since the last refresh that succeeded and since new values came. The page MUST show it as a light: green (`ok`), blinking green (`quiet`; a still, dimmed green with reduced motion), yellow (`slow`), red (`error`, or testsuit not answering, the figure faded), with the reason and the retry delay. 3D (`projection` `3d`): the bucket MUST be the window / (`maxPoints` / 6, at most 20000) rounded up to 1, 2 or 5 times a power of ten; the points of a trace of X, Y and Z are at every time one of the three has a value (the min or max of a bucket) within the times all three cover, the other two interpolated linearly in time; its line carries the time of each point as `customdata` (in the unit of x of 2D), its `series` add `z` and `t` (the times, by which `since` and `have` count); no stride; `live/detail` is refused. An `autoz` offset of a line followed MUST be computed once, on its first data. `POST live/detail` (`live.detail: {x0, x1}`, seconds) gives the lines followed within that range, aggregated to the plot's width at that zoom, `{signature, x0, x1, series: [{index, x, y}]}`; the page draws them over the window, which keeps being followed. The page refreshes at the rate picked (at most `max_rate`, default 2/s), not while paused or hidden; with **Smooth flow** (on by default) it MUST show the points up to a time moving with the clock about one refresh behind the newest data (its speed nudged between 0.5 and 2 times the clock to keep that delay, never past the newest data), the x axis sliding with it, rather than drawing each refresh at once; a zoom or a pan stops the x axis following the newest data until **Follow** (or a double-click); its HTML and CSV exports are not offered in Live mode.
- **Tools** (`/x/tools`, and tsqd's `/tools`): `GET tools` `{tools: [{name, label}]}`, the tools of `[tools] enabled` of `testsuit.toml` (`extract`, `inspect`, `delete`, `grafana`; default all; `grafana` listed only with `[grafana]`), in that order; a tool off MUST be refused by its routes. The UI shows them at `#/tools/<tool>` (`#/extract` redirected to `#/tools/extract`): with the exploit mode alone, each one as a top-level tab of its own (no Tools tab); with both modes on, as subtabs of the Tools tab, after Criteria and Plot.
- **Extract** (`/x/extract`, and tsqd's Exploit tab): `GET sources` `{sources: [{name, label, type, typeLabel, kind, fields: [{key, label, hint, default, secret, list, regex, fixed, value}], needs, error}], error}` (the declared sources of kind `database`); `POST database` `{source, ...blank fields}` gives `{path}`, a temporary description file read by its loader (an input), named `<database or source>.<suffix>` in a folder of its own so that its fields keep their names when opened again; `POST database/list` `{source, ..., what: databases | tables}` gives `{items}`. The input's **Database…** button MUST be shown only when `sources` lists one or has an `error`. `GET outputs` lists the outputs, `{formats: [{type, label, kind: file}], destinations: [as sources, with deletable], modifiers, steps, error}`: `hdf5`, `csv`, then the destinations declared; the modifiers (`dateUnit`, `minDate`, `maxDate`, `rename_fields_re_match`, `rename_fields_re_replace`); the steps (`testsuit.datatools.processing.STEPS`: `{type, label, hint, params: [{key, label, hint, options, default, when}]}`, a parameter used only `when` other parameters have one of the values given). `steps` is a chain applied in order to each parameter (seconds since 1970): `timeOffset` {by: value | parameter, offset (seconds, a duration, `now`) | param, inverted}: by a parameter, its instant value, interpolated, is added to the times (`datatoolbox.applyClockDrift`, as the data file managers' clock correction), on the times both cover (none: an error); `verticalOffset` {offset: a number or `autoz[:<N>s]`}; `scale` {factor}; `downsample` {method: bucket {period, aggregate: mean | median | min | max | first | last} | minmax {period} | lttb {points}}; `lowpass` and `highpass` {method: butterworth | bessel {cutoff (Hz), order 1-8} | moving-average {window}, phase: zero | causal}: second-order sections; each continuous segment (split at a gap over 5 times the median period) filtered apart; a sampling whose 5-95 % period spread exceeds 0.1 times the median MUST be refused. The legacy modifiers `dateOffset`, `verticalOffset` MUST be read as first steps. `POST check` `{modifiers, steps}` `{steps, warnings}` (the chain with its defaults; an error names its step: `step <N> (<label>): ...`). `derived` `[{name, expression}]`: parameters computed by `testsuit.misc.safeexpr` (an AST whitelist walked by its own evaluator, never `eval`: numbers, arithmetic, comparisons, `& | ~`, `t`, `pi e nan inf`, a fixed list of numpy functions with `diff` and `integral`, and `p("<parameter>")` with a string constant; at most 2000 characters and 400 nodes; anything else MUST be refused), on the times of the first parameter read, the others interpolated; a name in several sources gives one per source; then through the steps; requested as fields `=<name>` (`=<source>::<name>` per source). `POST rename` `{fields, derived, modifiers, format}` `{names: [{field, source, name}], duplicates, clashing}` (the names given twice where they clash: within a source for hdf5, anywhere else). `POST start` `{paths, fields, derived, format (hdf5 | csv | database; default hdf5), output, overwrite, destination, db (its blank fields), modifiers, steps}` loads one parameter at a time, the time range of `minDate`/`maxDate` (on the source times, in `dateUnit`) given to its loader, which a database (InfluxDB 2 and 3, ClickHouse) MUST put in its query (to the microsecond, bounds included); then applies the steps and writes: HDF5 (one group per source), CSV (one file: `Timestamps` in seconds since 1970, a column per parameter, rows merged in time; built from per-parameter Parquet spill files merged by windows, so memory stays bounded), or the database (`inject_to_db`, by chunks; its secret field is the token, never kept in the job nor on disk; in tsqd `env:`/`file:` references MUST be refused). A parameter without data in the range is listed in `skipped`. `GET {id}[?stats_from=N]` `{id, state: running | done | failed | stopped, phase, done, total, format, output, size, skipped, errors: [{field, error}], stats (from row N on), statsFrom, error, elapsed, phaseElapsed (s), step (0-1 or null: the progress the loader or writer reports in the current step), merged (CSV: the share of the time span written), stopping}`; at most `[tools] max_jobs` (a number, or `"auto"`, the default: half the CPU cores) Extract and Inspect jobs MUST run at once per process, the others queued in order (`queued`: the jobs ahead, `phase` saying so; stopped while queued: never run); before each parameter a job MUST wait while its estimated need (3 times its largest parameter so far) would leave less than `[tools] memory_reserve` available (the machine's or its cgroup v2 limit; `waiting`), and fail after 5 minutes; an HDF5 output MUST record on its root `ExtractedBy`, `ExtractInputs` and, when they apply, `ExtractRange`, `ExtractSteps`, `ExtractRename`, `ExtractDerived`, and on each dataset `ExtractSource` and what applies of `ExtractRange`, `ExtractSteps`, `ExtractRenamed`; a parameter failing alone MUST be listed in `errors` and the others go on, but the first 10 failing with none done MUST fail the job; the parameters of a loader parsing the whole file whatever is asked (CSV) MUST be loaded in batches bounded in memory; `POST {id}/stop` stops between parameters (a database: between chunks); `GET {id}/download` the file of a done HDF5 or CSV job. `POST inspect` (tool `inspect`, `guest`) `{paths, fields, derived, modifiers, steps}` starts a job whose `stats` are `[{field, column, dtype, rows, missing, first, last, period, rate, gaps, largestGap, min, max, mean, std}]`, a row per column, as computed; nothing is written. The `tsdata` command (`fields`, `inspect`, `extract`) MUST run these same jobs (`ExtractJobs`) from the command line, on files, folders and database description files, with the modifiers `--from`, `--to`, `--date-unit`, `--rename` and the steps `--step` (`toffset`, `voffset`, `scale`, `downsample`, `lowpass`, `highpass`), `--derived NAME=EXPR` (with no `-p`, `--match` nor `--match-re`: only the derived ones), the output being hdf5 or csv as above, or with `--destination NAME` (`--db KEY=VALUE` its blank fields) a destination of `testsuit.toml`; an input of the config file MAY be a declared database `{source: <name>, <its blank fields>}`, made a description file as `POST database` does; the sources and destinations named are read from `--testsuit-toml`, else `$TESTSUIT_CONFIG`, `./testsuit.toml`, the user's (only those two tables); without them it needs no `testsuit.toml`, and it needs no web library, and MUST refuse a Butterworth or Bessel step when scipy is not installed. `-c FILE` MUST read the options from a YAML, JSON (a subset of YAML) or TOML file, by their long names (dashes or underscores; `inputs`, `param`, `match`, `match_re`, `from`, `to`, `date_unit`, `rename` as `[match, replace]`, `step` as texts or mappings `{type, ...}`, `derived` as `[{name, expression}]`, `quiet`, `no_progress`, `memory_reserve`, `verbose`, `csv`, `json`, `output`, `format`, `overwrite`, `destination`, `db` (a mapping), `testsuit_toml`): an unknown key MUST be refused, a key the command does not use ignored, what the command line gives MUST win (a list replacing the file's), and relative `inputs`, `output` and `csv` MUST be relative to the config file; `tsdata sample-config [FILE]` MUST print or write a commented sample accepted by `-c` (an existing file replaced only with `--overwrite`). **Job files.** `POST jobfile` (`guest`) `{...as start, databases: {path of an input: {source, values}}}` gives `{jobfile, name, text, warnings}`: the extraction as a JSON job file that `tsdata extract -c FILE` runs the same (the page's *Save JSON*): `inputs` (a declared database by name with its blank fields), `param` (the fields), `derived`, `from`, `to`, `date_unit` (when not `s`), `rename`, `step`, then `output`, `format`, `overwrite` or `destination`, `db`; a secret typed in the form MUST NOT be written (a warning says to add `<key>: env:<VARIABLE>` or declare it); the Grafana option is not written (a warning). The tool's **From file** subtab runs several: `POST batch/read` (`editor`) `{files: [{path} | {name, text}]}` `{files: [{name, path, inputs, params, patterns, derived, steps, output, databases, error}]}` without opening the inputs; `POST batch` (`editor`) the same body starts them, each read as `tsdata extract -c` reads it then started as `POST start`: the files reading or writing the same database (`source:<name>/<database>`, `destination:<name>/<database>`, joined transitively) MUST run one after the other, the others side by side, at most `[tools] max_jobs` of the batch at once; a file writing the file an earlier one of the batch writes (relative to its job file, the suffix of its format added; `sameAs`) MUST be refused (`error`, in `batch/read` too) unless the request's `sameFile` says: `append`, run after it (grouped as a shared database) with `append` (a CSV one refused), or `rename`, its output made `<stem>_<n><suffix>`, the first `n` from 2 that no other file of the batch writes and that does not exist (`note` says which); `POST start` MUST refuse a file output that a running extraction writes, and takes `append` (HDF5 only, not with `overwrite`): an existing file is copied to `<file>.part`, written there and moved over the file only when the job ends done or stopped (removed otherwise); a parameter whose dataset exists MUST be refused (in `errors`) unless its times all come after the last time of that dataset and its shape and kind of values (text or numbers) match; each extraction's root attributes are kept, a later one's with `_2`, `_3`…; with `overwrite`, a file there MUST be renamed `<file>.old` (`.old2`… when taken) when the job starts running (`replaced`), deleted when it ends done, and put back (the new part removed; `restored`) when it fails or is stopped; in a batch, a file whose output exists and whose job file says neither `overwrite` nor `append` MUST be refused unless the request's `existing` is `replace` (run with `overwrite`) or `append` (HDF5); `GET batch/{id}` `{id, state: running | done | stopped, total, done, failed, elapsed, stopping, files: [{name, path, group, state: waiting | opening | running | done | failed | stopped, output, error, job (as GET {id}, without items, errors cut to 20 with errorCount, skippedCount)}]}`; `POST batch/{id}/stop` (`guest`): the files not started never run, the others stop between parameters. The page shows an overall bar (each file counting the same), then a bar per file with, under it, the progress of the parameter being read, folded open to the progress of its job. The table field of a database source MUST be explained in the Database dialog (a regex; InfluxDB 3 case-sensitive and matched from the start, ClickHouse the whole name), and the parameter filter in its tooltip. Its exit status is 0 done, 1 failed, 2 wrong arguments, 3 done with some parameters in `errors`, 130 stopped.
- **Delete DB data** (tool `delete`, `/x/tools/delete`, tsqd's `/tools/delete`; `editor`): a destination is offered only when it declares `roles_delete` (refused on a source) and the user may use it and has one of those roles (an empty list: anyone who may use it). `GET delete/destinations`; `POST delete/list` `{destination, db (blank fields but database and table), database, table, what: databases | tables | params}` `{items}`; `POST delete` `{..., scope: params | table | database, params, minDate, maxDate, confirm}` `{done}`. Bounds: UTC dates, a date with its offset or seconds since 1970, parsed exactly to the nanosecond, both included. Dropping a database, or a table without a range, MUST need the `admin` app role and `confirm` equal to its name; a database has no range; deleting parameters, or a table within a range, needs `editor`. A database or table set in `testsuit.toml` MUST NOT be replaced by another. What a type supports (`caps`: database, table, params, paramsRange, range) MUST be checked before any change: ClickHouse all (a column dropped; within a range its values set to NULL, `mutations_sync=1`, then the rows with every column NULL deleted); InfluxDB 2 database (bucket), table (measurement), range (on a measurement; its predicates have no `_field`); InfluxDB 3 database and table only. Every deletion MUST be logged with its user.
- **Grafana datasource** (tool `grafana`, `/x/tools/grafana`, tsqd's `/tools/grafana`; `editor`; `testsuit.datatools.grafana`, `testsuit.exploit.editor.grafanatool`): `[grafana]` `{url, public_url?, user + password|password_file (a Grafana server admin: any organization, chosen by `X-Grafana-Org-Id`) or token|token_file (a service account: its own organization only, checked with `GET /api/org`), ca_file?, timeout?, orgs: {<key>: {name? (default the key) | id, label?, roles?}}}`, at least one organization. `GET grafana` `{available, orgs (those open to the user: roles, as destinations), destinations (kind database, with grafana {ok, fallback, why}), admin, warning, error}`; `POST grafana/projects` `{org}` `{projects: [{name, titles: [{name, dates, undated}]}], others}` (parsed from the names of the organization's datasources); `POST grafana/databases` `{destination, db}` `{items}`; `POST grafana/lookup` `{org, destination, db, database}` `{uid, existing}`; `POST grafana` `{org, destination, db, database, project, title, date?, newProject}` `{state: created | exists, name, uid, url, org, fallback, warning}`. One datasource per database and organization: its uid MUST be `ts-` + the first 32 hex digits of the SHA-256 of `<Grafana type>|<host>:<port>|<database>` (the server as Grafana reaches it); before creating, the uid MUST be looked up, then the datasources scanned for one reading the same type, server and database: found, it is returned (`exists`) and none created. Name: `<project> - <title>` then ` - <YYYY_MM_DD>` when dated; project and title 1 to 64 characters, without ` - ` nor control characters; a project not in the organization MUST need `newProject`. Credential: `[destinations.<name>.grafana]` `{url?, user?, password|token (or _file)}`; without its secret, the destination's own only when declared in `testsuit.toml` (`fallback`: `warning` given to admins only; a secret typed in the page MUST NOT reach Grafana). `readOnly: true` (not editable in Grafana's UI). Payloads: InfluxDB 2 and 3: type `influxdb` (InfluxQL, `dbName`, the token as password); ClickHouse: `grafana-clickhouse-datasource` (native protocol, `host`, `port` (9000), `username`, `defaultDatabase`); a plugin adds one with `register_datasource_builder`. Extract: `POST start` with a database output takes `grafana` `{org, project, title, date, newProject}`, checked before the job starts (400), the datasource created once the data is written; the job gets `grafana` `{state: pending | created | exists | failed | skipped, name, org, url?, error?}`, a failure there leaving the job `done`. Every creation MUST be logged with its user.
- **Run folder of exploit_runner** (`/x/exploit`, `/x/w/{id}/exploit`, tsqd's `/exploit`): `GET exploit` gives `local`, whether the request comes from the machine of the server (loopback). `GET runs/{id}/archive` (`editor`) streams the whole run folder as a zip, under `<id>/`, made as it is sent (deflated; images and archives stored), without `data/` nor a link pointing outside the folder or to a folder of it; `POST runs/{id}/open` opens the run folder in the file manager of the server's machine, only from that machine (403 otherwise; 501 when no file manager starts), `{folder}`. The run page offers **Download all (zip)**, and **Open folder** when `local`.
- **Files by pattern**: `POST /x/exploit/find` (`/x/w/{id}/exploit/find`) `{paths, pattern}` and `POST sources/{name}/find` `{paths, pattern}` give `{pattern, entries (as browse), truncated}`: the files whose name matches the pattern (fnmatch, case ignored) in the folders given and all their subfolders (local: hidden folders left out; S3: one listing without delimiter; Nextcloud: folder by folder, at most 5000 folders); at most 2000 entries.

---

## 13. Extension points

Plugins register through `testsuit.plugins` (entry points or `TESTSUIT_PLUGINS`) or the `[sequencer]` table of `testsuit.toml` `plugins`. `GET /plugins` (tsqd, `/seq/plugins`; the testsuit app's own process, `/app/plugins`; the Configuration tab shows both in one table, by plugin name, with a status per server only when they differ) lists each one found: `name`, `source`, `target`, `package`, `version` (of the distribution installing it, else the `__version__` of its module or top package; null when neither says), `status` (`loaded` | `failed` | `not loaded`), `error`, and `includes`: what it registered while loading, by kind (testsuit's own built-ins excluded).

| Registration | Contract | Built in |
|---|---|---|
| `register_transport(name, cls)` | `run(cmd, env, timeout, detach)`, `put`, `get`, `signal`, `is_alive` | `ssh` (AsyncSSH), `local` |
| `register_role(name, def)`, `register_component(name, def)` | roles and classes in Python | `component`, `linux_system` |
| `register_state_probe(name, fn)` | `status.probe` kinds | `run`, `http` |
| `register_step_type(name, cls)` | step actions | `run`, `python`, `http`, `exploit`, `push`, `pull`, `delay`, `wait_for` |
| `register_ready_check(name, fn)` | `wait_for` kinds | `state`, `tcp`, `http`, `file`, `log`, `cmd` |
| `register_generator(name, fn)` | `method: generate` | none |
| `register_issue_backend(name, factory)` (`testsuit.issues`) | issue sources (§11.3): `factory(options, credentials, base_dir)` → `search(text, state, labels, limit[, since])` (each page reported with `self.paged(issues, read, total, exact)`), `get(ids)`, with capabilities `create`/`comment`/`remote_link`/`group`: `create(title, body, labels, project[, issue_type])` and `issue_types(project)` (`[{name, label?, default?, color?, icon?}]`), `types_origin(types)` (where they come from, in words), `comment(id, body)`, `remote_link(id, url, title)`, `projects()`; `id_of_url(url)`, `with_token(token)`; optional `description`, `options_help`, `credentials_help`, `trace` | `gitlab`, `github`, `jira`, `redmine` |
| `register_req_backend(name, factory)` | requirements sources (§5.5): `factory(options, credentials, base_dir)` → `tree()`, `list(path, children)`, `get(ids)`, optional `brief(ids)` (without the fields that cost more calls, with the version), `revision()`, `create`/`update` with capability `write`; capabilities `children_query`, `write`, `versions`; optional `description`, `options_help`, `credentials_help` (Editor form), `trace` (set to a list by the Editor's test: the calls it makes, described) | `yaml`, `reqif`, `rest` |

---

## 14. Security considerations

- Without `auth` in `testsuit.toml`, there is no authentication or authorisation: deployments with the Editor enabled SHOULD then sit behind an authenticating reverse proxy, in front of the testsuit app's one port. With `auth` (§12.5), every route of the app and of `tsqd` is checked by app role, on the server, and `tsqd` checks the user's token itself. `tsqd` SHOULD listen on the loopback interface only, either way. TLS to the OIDC provider MUST be verified (`auth.ca_file` for a private CA); the client secret is read from a file or the environment, never shown.
- The testsuit app's exploit mode runs the user's code and reads any file: it answers only local, non-forwarded requests (§12.5).
- SSH uses key-based authentication only. Host keys are checked against `tsq_ssh_host_key` when given, else `known_hosts`; a key is never trusted on first use. Through a `tsq_ssh_jump` host, both the jump host's and the component's keys are checked, end to end: the jump host only relays the encrypted connection, and no key or file is left on it.
- Secrets in templates come from inventory variables; secret-looking HTTP headers are masked in logs and UI.
- Issues: credentials only by reference; a person's own token for creating an issue is used for that call only, never stored nor logged; tokens are masked in errors and traces. An issue's text is shown, editable, before it is sent, since logs can hold secrets.
- The Editor never stores git credentials, refuses URLs embedding credentials, and pushes only in the user's name.
- Python steps on the sequencer host run as separate processes and cannot block or crash `tsqd`.
- `tsq release` on a lock held by a run is audited.

---

## 15. Known deviations

Where the implementation differs from the full design in [R §18]:

- `collect` does not yet resume interrupted transfers, compute checksums during transfer, or honour `max_size`.
- The `http` transport is not implemented (HTTP commands and probes are).
- `systemd-run` is not used; process control is `setsid` + pid files.
- Generator scripts receive every resolved key, so their key reads are not recorded in `datapack.yml`.
