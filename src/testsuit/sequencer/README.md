# sequencer: architecture overview

The sequencer runs real tests on a lab made of components (computers, switches, clocks...), grouped in **stages**. It takes a **datapack**, the zip built by the `datapack` tool, and queues it by priority. The datapack asks for **slots** (by role) grouped in **stage slots** (by stage type): when a stage and components matching them are free, the sequencer binds and locks them, then runs the datapack's **pipeline**:
1. deploy the slot inputs on the lab components bound to the slots;
2. start the components, in parallel or waiting for each other;
3. feed the system;
4. stop the components and collect their outputs;
5. analyse the results.

Several datapacks run at the same time when they use different stages.

One sequencer manages one lab: the whole set of components and the stages they belong to, however complex. Another lab, for example on another site, gets its own sequencer instance.

Status: implemented: `tsqd`, the REST API, the `tsq` command line, the datapack refinements, the GitLab executor scripts, and the web UI with its Editor mode (sections 13.1 and 13.2). [Implementation status](#18-implementation-status) lists where the code differs from this document and what is left. The tools that were considered, and why the design reuses their ideas and libraries rather than one of them as a whole, are in [benchmark.md](benchmark.md).

A sample configuration, a toy train on a one-stage lab with a simulated environment, is in [examples/toytrain](../../../examples/toytrain/README.md).

**Keys.** [Section 8.5](#85-keys-overview) lists the template keys available at generation, in pipeline steps and in lab commands.

**Condensed specification.** [SPEC.md](SPEC.md) states the same design tersely, RFC-style: concepts, data model, execution semantics and interfaces, without the tutorial parts.

**Where to start.** [Section 2](#2-user-manual) is the user manual: the key concepts, then what to do for each use case. The data model is in [section 4.3](#43-data-model).

Contents:
1. [Functional requirements](#1-functional-requirements)
2. [User manual](#2-user-manual)
3. [Principles](#3-principles)
4. [Overview](#4-overview)
5. [Datapack generation refinements](#5-datapack-generation-refinements)
6. [Lab inventory: stages and components](#6-lab-inventory-stages-and-components)
7. [Lab roles, lab components and state monitoring](#7-lab-roles-lab-components-and-state-monitoring)
8. [Datapack side: resources needed and pipeline](#8-datapack-side-resources-needed-and-pipeline)
9. [Queue, scheduling and locking](#9-queue-scheduling-and-locking)
10. [Running a datapack](#10-running-a-datapack)
11. [Abort and kill](#11-abort-and-kill)
12. [Extension points](#12-extension-points)
13. [Interfaces: CLI, REST API, UI, GitLab runner](#13-interfaces-cli-rest-api-ui-gitlab-runner)
14. [Building blocks and dependencies](#14-building-blocks-and-dependencies)
15. [Package layout](#15-package-layout)
16. [Implementation plan](#16-implementation-plan)
17. [Open points](#17-open-points)
18. [Implementation status](#18-implementation-status)

Annexes:
- A. [Cheat sheet](#annex-a-cheat-sheet)

## 1. Functional requirements

What the product shall do, gathered from the specifications discussed so far. The last column points to the section of this document that answers each requirement.

### 1.1 Main use cases

Who does what with the sequencer. [Section 2.2](#22-use-cases-step-by-step) says how to do each one.

| Id | Use case | Who | Requirements |
|---|---|---|---|
| UC-1 | **Describe the lab**: its stages, components, roles and lab components, in a git repository | lab operator | SQ-5, SQ-6, SQ-9, SQ-15, SQ-25 |
| UC-2 | **Monitor and maintain the lab**: states, self-test, maintenance and hold, commands by hand, reload | lab operator | SQ-10, SQ-11, SQ-23, SQ-26 |
| UC-3 | **Define a test**: the slots and stage slots it needs, their inputs, and the pipeline that runs it | test author | DG-1, DG-2, DG-3, SQ-12 to SQ-16, SQ-28, SQ-32 |
| UC-4 | **Build and check a datapack**: generate it, verify it, check its baseline and validate it against the lab | test author | DG-4, DG-5 |
| UC-5 | **Run a test and follow it**: post a datapack with a priority, see it queued, bound and running, live | test author, CI job | SQ-1 to SQ-4, SQ-7, SQ-8, SQ-11, SQ-24 |
| UC-6 | **Stop a run**: cancel or kill it, keeping cleanup and collection, then post it again | test author, lab operator | SQ-17 |
| UC-7 | **Get the results**: the collected outputs, logs, verdict and conformity, as a results datapack | test author, CI job | SQ-27, DG-5 |
| UC-8 | **Change the lab or the tests in the Editor**: edit in forms, try, push in one's name | lab operator, test author | SQ-29 |
| UC-9 | **Run tests from CI**, as a GitLab runner | CI job | SQ-20 |
| UC-10 | **Try the platform on a dev host**, every component emulated | anyone | SQ-31 |

### 1.2 Datapack generation

The sequencer reuses the testsuit `datapack` tool (YAML dictionaries, Jinja2 templates, self-sufficient BagIt zip), with these refinements:

| Id | Requirement | Section |
|---|---|---|
| DG-1 | The definition of each slot (its input files) comes from the YAML setup files the datapack tool already reads. These files can be extended to describe the test run (pipeline, stage slots and slots needed) and still be usable for a plain datapack. | 5, 8 |
| DG-2 | Generating a slot's inputs can involve processing specific to that slot, beyond rendering templates and copying files. | 5.1 |
| DG-3 | A slot can need other slots' inputs to generate its own. | 5.2 |
| DG-4 | A datapack is self-sufficient: it can be run from its zip contents only (inputs, resolved keys, test definition with its pipeline). | 10 |
| DG-5 | A datapack carries a **baseline**: where each of its contents comes from (git path, commit and tag of the original inputs, the processing tools and their versions, and, for results, the sequencer and the lab), so that the identity of the produced data can be controlled and checked against an expected baseline. A non-conform datapack is accepted but flagged as such, up to its results. | 5.3, 10 |

### 1.3 Queue and resources

| Id | Requirement | Section |
|---|---|---|
| SQ-1 | Accept and queue a datapack containing everything about the test to execute: slot inputs and the commands pipeline. | 10 |
| SQ-2 | Each datapack in the queue has a priority. Higher priorities are activated first, FIFO within a priority, and the priority of a queued datapack can be changed. | 9 |
| SQ-3 | When the resources a datapack needs are available, dequeue it and activate it on them. | 9 |
| SQ-4 | Several datapacks can run at the same time on different stages, for example two datapacks on two stages of the same type. | 9 |
| SQ-5 | The lab is made of components. A component belongs to one or more stages, or is ad hoc (outside any stage). A component in several stages is shared by them; one in a single stage is specific to it. An ad hoc component is for example a server running the exploitation tools, shared by all datapacks when it is not the sequencer host itself. | 6 |
| SQ-6 | The definition of a stage includes the list of its components and possible overrides of their commands, for example a specific configuration deployment. | 6, 7.4 |
| SQ-7 | When a datapack is activated, the resources it actually needs are reserved (locked). The granularity is the stage for components that belong to a stage, and the component itself for ad hoc components. | 9 |
| SQ-8 | A single datapack can lock several stages and ad hoc components. | 8.1, 9 |
| SQ-9 | Components can be of any type (computer, switch, clock...): mainly Linux based, no Windows. | 7, 12 |
| SQ-10 | The state of each component is monitored (for example idle, configured, running, broken), and broken components are not used. | 7.5 |
| SQ-23 | A stage or a component can be declared temporarily disabled, for example for maintenance: no new datapack is activated on it until it is enabled again (a stage whose other components can take the slots needed still is, without it). | 7.5, 9, 13 |
| SQ-11 | Visibility of the queued datapacks (with their priority and what they wait for), and of the state of stages and components. | 9, 13 |
| SQ-25 | The folder holding the lab inventory is configurable. The sequencer expects it to be a git clone, and warns when it is not under git or not on a clean tag. | 4.1, 6.1 |
| SQ-26 | Before each datapack, a platform self-test checks that every component involved can be reached and used properly. | 7.6, 10 |

### 1.4 Pipeline execution

| Id | Requirement | Section |
|---|---|---|
| SQ-12 | Run a commands pipeline that deploys configuration data, runs startup commands, feeds the system and retrieves the results into the outputs of the datapack. | 8.3, 10 |
| SQ-13 | Commands can run in parallel or wait for each other (rendez-vous points), depending on their configuration. They can be grouped in named phases to make the pipeline clearer. | 8.3 |
| SQ-14 | Readiness of a component is either checked objectively (port, log, file, command) or approximated with a plain delay. | 8.3 |
| SQ-15 | Default commands are given by a base component, for example "Linux system": scp to a standard target folder, with SSH keys configured so that no password is asked. A lab role lists the commands a component offers, and can extend another role; a lab component implements them, and can extend another component and override some of its commands. Each component instance has a role and is a component. | 7 |
| SQ-16 | The sequencer itself is a component like the others. The exploit phase (exploit_runner/mexploit analysis of the retrieved data) is a phase of the pipeline like any other, with the outputs of earlier phases becoming its inputs. | 2, 8.3 |
| SQ-17 | A test run can be forced to stop, killing the remote processes (`kill -9` or similar), while the cleanup and result retrieval still run. | 11 |
| SQ-27 | The data retrieved from the components after a run is added to the datapack contents. It can be large raw data, such as pcap files. | 10.1 |
| SQ-28 | A pipeline can be built as a sequence of sub-pipelines, to keep complex pipelines manageable. | 8.4 |
| SQ-32 | A pipeline step, or a command of a lab component, can be a Python script, run on a component or on the sequencer host, with the run's keys available to it. Its result is judged like a shell command's, and an uncaught exception is an `error`. | 8.3 |
| SQ-24 | Each run ends with a verdict: `succeeded`; `failed` when a command did not give its expected result, typically an unexpected return status; or `error` when a command crashed or could not complete (signal, timeout, unreachable component). | 8.3, 10 |

### 1.5 Interfaces and integration

| Id | Requirement | Section |
|---|---|---|
| SQ-18 | The product works from the command line, without any UI. | 13 |
| SQ-19 | An optional UI can be added on top of the kernel later. It covers posting a datapack; managing and monitoring components, queued datapacks and running datapacks; and accessing the contents of a datapack before, during and after its run. | 13.1 |
| SQ-29 | The UI has an optional **Editor** mode: edit the lab inventory, with helpers (for example the available roles and components when creating a component); create a new datapack definition and generate a datapack from it; create and update pipelines. Applying a modification asks the user for git credentials to push it; the sequencer then reloads this latest configuration on demand only. | 13.2 |
| SQ-30 | One overall YAML file defines the main configuration settings: storage folders (datapacks, runs, results), lab inventory folder, server, queue, self-test and monitoring defaults. | 4.1 |
| SQ-31 | A live example platform runs on a dev host, with every component emulated on the local host: the same test definitions, no hardware, no root access, no SSH. | 6.2 |
| SQ-20 | The product can act as a GitLab runner, for a future CI integration. | 13 |
| SQ-21 | Simple and modular, built on well-known open-source languages and libraries. | 3, 14 |
| SQ-22 | A single-team lab is enough for a first version: no access control in the kernel. | 13 |

## 2. User manual

What to do with the sequencer, in short; the sections after give the details. The commands are those of the [cheat sheet](#annex-a-cheat-sheet), and the web UI (section 13.1) does the same from its pages.

### 2.1 Key concepts

![Slots and stage slots of a datapack, bound to the components and stages of the lab, through roles](../../../docs/diagrams/concepts.svg)

Two sides meet when a run starts:
- **The lab** (lab repository, lab operators) is what exists. A **component** is one element of it: a computer, a switch, a simulator on a server. Components are grouped in **stages**, each of a **stage type** (`bench`): a stage is locked as a whole. A component in no stage is **ad hoc**, locked on its own.
- **Lab roles** say what a component is for, as the **commands** it offers (`deploy`, `start`, `ready`, `stop`, `collect`, `install`...). Every component has one role, and implements its commands through the **lab component** it extends: the kind of hardware or software it is (`mcu_board`, `sbc`, `linux_system`).
- **The datapack** (tests repositories, test authors) is what a test needs. A **slot** is one thing it needs, by role ("the controller"); its **slot class** says which input files the slot gets. A **stage slot** is the same for a whole lab stage: it asks for a stage type, and the slots in it are bound in that one stage. A slot in no stage slot is an **ad hoc slot**.
- **A run** binds each stage slot to a free stage of its type and each slot to the component of its role there (an ad hoc slot to an ad hoc component of its role), locks them, then runs the **pipeline**: phases of steps, each step running a command of its slot's role on the component bound to it.

A test never names a host: the same datapack runs on any stage of the right type, real or emulated. [Vocabulary](#23-vocabulary) defines every term; [section 4.3](#43-data-model) shows how they relate.

### 2.2 Use cases, step by step

**UC-1 Describe the lab** (lab operator; sections 6 and 7):
1. In the lab repository, write the inventory: each stage with its stage type and its hosts, and the ad hoc hosts. Give each host its role and the lab component it extends.
2. Reuse or write the lab roles (`lab/roles/`) and component classes (`lab/classes/`): a class implements every command of the roles it supports.
3. Check with `tsq lab status`, or in the Editor's lab session, whose problems list shows what is missing. Push, then `tsq lab reload --pull`.

**UC-2 Monitor and maintain the lab** (lab operator; sections 7.5 to 7.7):
- Follow the states with `tsq components` or the **Infra** tab, and self-test with `tsq selftest [<stage>]`.
- Take a stage or component out of scheduling with `tsq maintenance <id> --note "..."` (back with `tsq resume <id>`), or keep it for yourself with `tsq hold <id>` (back with `tsq release <id>`).
- In maintenance, run its commands by hand with **Commands…** on the Infra tab.

**UC-3 Define a test** (test author; sections 5 and 8):
1. In a setup file, write the slot classes with their input files (templates, copies, generators), and a setup configuration with its stage slots and slots, each slot with its role and slot class.
2. In a test definition, give the setup file and configuration, the dictionaries, and the pipeline: phases that lock stage slots and ad hoc slots, steps that run a command on a slot, linked by `needs`, with `finally` steps that always run.
3. In the Editor (workspace session), **Add from the lab** creates the slots for every role of a stage type, the pipeline graph proposes each slot's commands, and the template preview shows a rendered input.

**UC-4 Build and check a datapack** (test author; sections 5 and 8):
- Build it with `datapack testdef.yml`, or **Generate…** on the **Datapacks** page.
- Check it with `datapack --verify <zip>` (checksums), `datapack --check-baseline baseline_expected.yml <zip>` (conformity) and `tsq validate <zip>` (binding and every command, against the lab).

**UC-5 Run a test and follow it** (test author; sections 9 and 10):
- Post it with `tsq submit <zip> --priority 70 --follow`, or from the **Queue** subtab of the **Runs** tab.
- See it waiting with `tsq queue` (change its priority with `tsq priority <run> 90`), then running with `tsq show <run>`
  and `tsq logs <run>`, or on its page (**Runs** tab) with its pipeline graph and live logs.
  - The graph takes the whole width of the screen (an ultra-wide one too: the Pipeline and Steps tabs drop the page's
    usual width cap).
  - A click on a step opens its details and log in a panel over the right of the graph (slightly transparent; × or
    Escape closes it).
  - The page follows the step running now (selected, kept in the left third of the graph so that the panel does not
    hide it) until another step is clicked.
  - Clicking a running step, or **Follow the running step** (top left of the graph), follows again, to each next step
    as it starts.

**UC-6 Stop a run** (section 11): `tsq cancel <run>` stops the commands, then kills them; `tsq kill <run>` kills at once. Either way the `finally` steps still run and collect the outputs. `tsq repost <run>` puts an ended run back in the queue.

**UC-7 Get the results** (section 10.1): `tsq files <run>` browses the run folder (`data/<slot>/output/`, logs), unpacked again from the results zip once retention removed it, and `tsq files <run> --results --get` downloads the results datapack. The verdict is `succeeded`, `failed` or `error`, and a results zip ending in `_NONCONFORM` did not match its expected baseline.

**UC-8 Change the lab or the tests in the Editor** (section 13.2): open a session on the lab or a tests repository, edit in the forms (each with its help and problems), **Generate a datapack** to try the change, then **Review and push…** to commit it in your name (**Pull…** first brings a workspace session to the latest pushed revision).

**UC-9 Run tests from CI** (section 13): a GitLab job builds the datapack and calls `tsq submit --wait --follow`, so the run log becomes the job trace and the verdict the job status.

**UC-10 Try the platform on a dev host** (section 6.2): an emulated lab runs every component as a local process; the [toy-train example](../../../examples/toytrain/README.md) has one. Follow the [cheat sheet](#annex-a-cheat-sheet) with `TESTSUIT_CONFIG=testsuit.dev.toml`.

### 2.3 Vocabulary

| Term | Meaning |
|---|---|
| **lab** | everything one sequencer manages: all the components and the stages they belong to. One sequencer instance per lab. |
| **component** | one managed element: a computer, a switch, a clock... Mainly Linux, never Windows. It has a host, a **role** (the commands it offers), a transport (how to reach it), commands (how to deploy, start, stop, collect, kill...), and a monitored **state** (idle, configured, running, broken...). |
| **stage** | a named set of components; the unit of reservation for the components it holds. A component can be **specific** to one stage or **shared** by several. |
| **ad hoc component** | a component that belongs to no stage, reserved on its own (for example a server running exploitation tools). |
| **lab inventory** | the file describing the stages and components of the lab, owned by the lab operators. |
| **datapack** | the self-sufficient zip built by `datapack`: slot inputs, every resolved key, and the test definition and setup (pipeline included). It says *what* to run; the lab inventory says *where*. |
| **slot** | what a datapack needs, by role ("the controller", "the simulated actuator"): bound to a lab component of that role at activation. A datapack has slots, the lab has components. |
| **stage slot** | what a datapack needs as a whole lab stage, by stage type ("a bench"): bound to a free lab stage of that type at activation, with the slots in it ("its controller, logger and acquisition units") bound to the components of that stage. A slot is filled by a component, a stage slot by a stage. A slot in no stage slot is an **ad hoc slot**, bound to an ad hoc component. |
| **run** | one activation of a datapack. |
| **phase / step** | the pipeline of a run: named phases (`test_run`, `exploit`...) made of steps (commands), run in parallel or waiting for each other (`needs`). |
| **sequencer component** | the sequencer host itself: an ad hoc component like the others (`transport: local`), never locked. |

**Lab side** (the lab repository, owned by the lab operators):

| Term | Meaning |
|---|---|
| **lab library** | the lab's roles and component classes, YAML files in the `tsq_library` folders of the inventory (`lab/roles/`, `lab/classes/`). |
| **lab role** | abstract: what a component is for, as the list of commands it offers, each with what it does (section 7.1). A role `extends` another one and adds commands. Every component has one; datapacks bind their slots by role and run its commands. |
| **component class** (**class** in the UI) | concrete: how a kind of component implements commands, how its state is monitored, its self-test and transport (section 7.2), written under `component_classes:` in a library file. A class `extends` another one and overrides what differs. A class lists the roles it supports (`roles: [logger, acquisition]`) and must implement their commands; a base class lists none. |
| **lab component** | a component of the inventory (an Ansible host): a real machine, instrument or emulation the runs are bound to. It extends a class (or another lab component) with `tsq_extends`, and can add its own `tsq_commands`. It must implement every command its role lists. |
| **built-ins** | the role and class `component` (no commands) and `linux_system` (deploy by SFTP, collect, kill process trees, status, self-test), which every role and class ends up extending (section 7.3). |
| **`extends`** | the parent of a role (whose commands it offers too) or of a class or lab component (whose implementations, status and self-test it inherits, overriding or adding some). The chain of parents is the **inheritance chain**. |
| **command** | a named action on a component: `deploy`, `start`, `ready`, `stop`, `collect`, `kill`, `status`, `version`, or any name a role adds (`install`, `feed`...). Its implementation is a shell `run` (possibly `detach`ed), a `signal`, a `wait_for` or a plugin step type. |
| **where a command comes from** | the role lists it; its implementation is resolved in this order, last wins: the host's component chain, the stage `tsq_commands`, the host's own `tsq_commands`, and an inline `run:` in a step (section 7.4). The Editor shows the source of each command. |
| **role** | the job of a component (`controller`, `logger`, `lab_network`...): the role of its lab component when that supports one, else picked with `tsq_role`. A lab role, so a role always offers the same commands, whatever the hardware. Slots are bound to lab components by role: a slot of a role takes a component of that role or of a role extending it. Several components of a stage can have the same role. |
| **stage type** | the kind of a stage (`bench`, `rack`...): a datapack's stage slot asks for a stage type, and any free stage of that type can be bound to it. |
| **lock mode** | `tsq_lock` of a component: `exclusive` (one run at a time, the default), `shared` (several runs at once) or `none` (never locked). Shared and unlocked components give each run its own input and output folders. |
| **remote root** | `tsq_remote_root`: the folder of a component under which its inputs, outputs and pid files go. |
| **transport** | how the sequencer reaches a component: `ssh`, `local`, or a plugin's (`tsq_transport`). |
| **state** and **state probe** | the monitored state of a component (`offline`, `idle`, `configured`, `running`, `broken`, `unknown`), computed by its component's `status` probe or a plugin's state probe. |
| **self-test** | the checks of each component a run uses, done before the run starts (section 7.6). |
| **maintenance / hold** | taking a component or stage out of scheduling, for repair (`tsq maintenance`) or for one's own use (`tsq hold`). |
| **reload** | `tsq lab reload [--pull <rev>]`: the running lab takes a new inventory and library, from the lab folder or a pushed revision. |

**Tests side** (the tests repositories, owned by the test authors):

| Term | Meaning |
|---|---|
| **test definition** (`testdef.yml`) | what one test is: its setup file and setup configuration, its dictionaries and its pipeline. `datapack testdef.yml` builds a datapack from it. |
| **setup file** and **setup configuration** | the setup describes the slots a test needs and their inputs; a setup has several named configurations (`sim_bench`, `emulated`...), each listing its stage slots and slots. |
| **slot class** | a type defined in a setup (`slot_classes`): the inputs of a slot, by configuration. Its commands come from the slot's lab role. |
| **dictionary** | a YAML file of keys (`globals.yml`...) the templates and the pipeline can use. |
| **template** | an input file rendered with Jinja2 and the datapack keys (`{{ key }}`), one per slot. |
| **input methods** | how an input file is made: `template`, `copy`, or `generate` (a registered **generator**), optionally followed by `postprocess` **processors** (section 5.1). An **importer** fetches the datasets of a datasource (`importer: git`, a release store...). |
| **pipeline** | the phases and steps of a test definition; **`needs`** are the edges between steps, and each phase has **`finally`** steps that always run. |
| **step type** | what a step does: a command of its slot's role (`do`), `run`, `python` (a Python script), `http` (a REST API call), `wait_for`, `uses` (a sub-pipeline) or a plugin step type. A **ready check** is one condition of `wait_for` (port, log, file, command, or a plugin's). |
| **sub-pipeline** | a reusable group of steps with parameters, in the test definition or in a shared file, called with `uses` (section 8.4). |
| **baseline** | where each content of a datapack comes from (revisions, tags, tool versions) and, for results, the run; checked against an expected baseline, a mismatch makes the datapack **non-conform**. |
| **verdict** | the outcome of a run: `succeeded`, `failed` or `error`. |
| **results datapack** | the run folder packed as a datapack, with the collected outputs, logs and completed baseline (section 10.1). |
| **plugin** | a Python package registered through `testsuit.plugins`: it can add transports, step types, ready checks, state probes, importers, generators and processors (section 12). |

**Web UI and Editor:**

| Term | Meaning |
|---|---|
| **Editor mode** | the part of the web UI that edits the lab and tests repositories (`server.editor`, section 13.2). |
| **editing session** | a scratch git clone of one repository, on one branch, where the Editor writes (or, **in place**, the folder itself): a **lab session** edits the inventory, roles and components, a **workspace session** (one of `server.workspaces`) edits setups, test definitions, sub-pipelines, dictionaries and templates. |
| **context** | what the Editor's menus and help are built from: the types with their commands, roles, stage types, setups, test definitions and installed plugins, read again after each save. A lab session uses its own files; a workspace session uses the running lab. |
| **palette** | in the pipeline graph, what a step can do on each slot: its commands, with where each comes from, plus the generic and plugin step types. |
| **flattened view** | the whole pipeline with sub-pipelines expanded and every command resolved for a setup configuration, as the run will see it. |
| **draft datapack** | a datapack generated from uncommitted files of a session: the queue accepts it, its report says so. |
| **push** | committing a session's changes in the user's name, optionally tagged, and pushing them with credentials used for that request only. |

## 3. Principles

1. **Kernel first, headless.** Everything is available from a CLI and a REST API; a UI is only another API client.
2. **One YAML family, one template language.** The datapack test definition and setup (already on YAML and Jinja2) gain optional sections; a datapack without them is still a plain datapack. The lab inventory uses the standard Ansible YAML inventory format.
3. **Declarative pipeline, imperative escape hatches.** Pipelines, roles and components are YAML. Any command can be overridden by a derived component, per stage, per host, or inline. New transports, step types, state probes and generators come through the existing `testsuit.plugins` entry points.
4. **Safe by construction.** Locks are taken all at once and released by the kernel only. Every phase has a `finally` that always runs. Every remote process is started so that it can be killed with its whole process tree.
5. **Few, boring dependencies**, each replaceable.

## 4. Overview

![Overview of the sequencer daemon](../../../docs/diagrams/overview.svg)

One process (`tsqd`) runs an asyncio loop. There is no broker and no worker fleet: steps and state probes are mostly remote calls, so the work is I/O bound and one loop drives dozens of components. A dev mode (`tsq run --local`) runs one datapack in the foreground without a daemon.

### 4.1 Main configuration file

The main settings of a sequencer instance are the `[sequencer]` table of `testsuit.toml`, the file of the
[testsuit app](../../../README.md#the-testsuit-app).

- **Where it is read from**: `--config` (of `tsq` and `tsqd`, as of `testsuit`), else `$TESTSUIT_CONFIG`, else
  `./testsuit.toml`, else the user's configuration folder.
- **Naming in this document**: settings are named by their place in that table, without the `[sequencer]` prefix.
  `storage.root` is `root` of `[sequencer.storage]`, and `listen` (where tsqd listens) is `listen` of `[sequencer]`.
- **Relative paths** are relative to `storage.root` for the `storage` settings, and to the configuration file for the
  others (`lab.folder`, `server.workspaces`).
- Every setting has a default, so a minimal file only gives the lab folder.

```toml
# testsuit.toml
modes = ["sequencer"]
[sequencer]
listen = "127.0.0.1:8640"            # the REST API (the testsuit app starts tsqd there and puts its UI in front)
plugins = ["my_lab"]                 # in addition to the installed entry points

[sequencer.lab]
folder = "/srv/tsq/lab"              # git clone of the lab repository (section 6.1)
inventory = "lab.yml"                # inventory file in that folder
require_tag = true                   # warn unless the clone is on a clean tag

[sequencer.storage]
root = "/srv/tsq"
incoming = "incoming"                # datapacks posted, waiting in the queue
runs = "runs"                        # run folders, while running and until cleaned
results = "results"                  # results datapacks (section 10.1)
database = "tsq.sqlite"
min_free_space = "20GB"              # a run is not activated below this
max_run_output = "50GB"              # a run's collected outputs above this end it in error
[sequencer.storage.large_files]      # section 10.1
threshold = "200MB"
mode = "zip"                         # or "external"
[sequencer.storage.retention]        # runs: a run folder once ended, or once unpacked again (section 10.1)
runs = "30d"
results = "forever"

[sequencer.server]
editor = true                        # Editor mode of the UI (section 13.2); false: the sequencer only runs what it is given
workspaces = ["/srv/tsq/tests"]      # git clones the Editor creates datapack definitions in (more can be added by URL from the UI)

[sequencer.queue]
default_priority = 50
priority_aging = "off"
[sequencer.selftest]                 # section 7.6
before_each_run = true
when_idle = true
timeout = "60s"
max_attempts = 3
[sequencer.monitor]
interval = "30s"
[sequencer.breakpoints]              # section 10.4
timeout = "3600s"                    # a run paused at a breakpoint without an answer by then ends in error; 0 or "off": no limit
```

`tsq config` prints the settings in use, with where each one comes from (`testsuit.toml` or default).

### 4.2 Main interactions

How the parts of section 4 work together in the main use cases of section 1.1.

**Build a datapack, post it and follow it** (UC-4, UC-5; sections 9 and 10):

![Build a datapack, post it and follow it](../../../docs/diagrams/seq_submit.svg)

**Activate a run and execute its pipeline** (UC-5; sections 9, 10 and 7.6):

![Activate a run and execute its pipeline](../../../docs/diagrams/seq_run.svg)

**Edit the lab or a test definition in the Editor, try it and push it** (UC-8; section 13.2):

![Edit, try and push in the Editor](../../../docs/diagrams/seq_editor.svg)

**Cancel or kill a run** (UC-6; section 11):

![Cancel or kill a run](../../../docs/diagrams/seq_cancel.svg)

The figures of this document are PlantUML sources in [docs/diagrams](../../../docs/diagrams/), rendered to SVG with `sh docs/diagrams/render.sh path/to/plantuml.jar`.

### 4.3 Data model

The lab side describes what the lab is made of; the tests side describes what a test needs and does; a run binds the second to the first when it activates a datapack. The essentials are in blue: a run activates a datapack built from a test definition, whose setup configuration lists slots, each bound by role to a lab component (a stage slot groups slots bound in one lab stage); the lab role lists the commands, the lab component implements them. The technical details are in grey ([Vocabulary](#23-vocabulary) defines each term):

![Data model: lab side, tests side and runs](../../../docs/diagrams/data_model.svg)

## 5. Datapack generation refinements

The `datapack` tool (`testsuit.datatools.datapack`, YAML dictionaries + Jinja2 templates + BagIt zip) stays the way to prepare a datapack. Two refinements cover the generation needs.

### 5.1 Slot-specific processing to generate inputs

Today an input is `method: template` (Jinja2) or `method: copy`, optionally followed by `postprocess` processors. A third method, **`generate`**, runs a registered **generator** that produces the target from the source and the keys. Examples: compile the controller's speed profile into the table its microcontroller reads, compute a calibration table, build a network configuration from a topology file.

```yaml
slot_classes:
  controller_app:
    configurations:
      standard:
        inputs:
          - source: templates/profile.yml
            target: profile.bin
            method: generate
            generator: profile-compiler   # registered by a plugin
            options: {step: "{{ profile.step }}"}
```

A generator is a Python callable registered like processors (`testsuit.datatools.datapack.generators.register_generator(name, fn)`), called as `fn(source, target, keys, options, slot)`. When the name is not registered, it is run as a script relative to the setup folder, with the source, the target and a JSON file of the resolved keys. The keys a generator reads are recorded in `datapack.yml` like those of templates.

### 5.2 Slots needing other slots' inputs

A slot can declare `needs: [other_slot, ...]`. Slots are then generated in dependency order (topological sort, cycles reported), and a dependent slot sees the inputs already generated:
- `slots.<id>.input_dir`: path of the other slot's generated inputs, usable in templates and generators;
- `read_input('<id>/<file>')`, a Jinja2 function returning the text of a generated file (`| from_yaml` / `| from_json` filters to read structured data);
- generators receive the same paths.

```yaml
configurations:
  sim_bench:
    slots:
      controller:  {slot_class: controller_app, configuration: standard}
      acquisition: {slot_class: acquisition_app, configuration: standard}
      logger:
        slot_class: logger_app
        configuration: standard
        needs: [controller, acquisition]   # records what they publish, read from their configurations
```

Both refinements keep the datapack self-sufficient: what a slot needed from another one is already in the zip.

### 5.3 Baseline

Each datapack carries a `baseline.yml`, the synthesis of where its contents come from. Since it is covered by the BagIt tag manifest, it cannot be changed without `datapack --verify` noticing.

The datapack tool already records part of it in `datapack.yml` (git commit, tag and cleanliness of the test definition and setup folders; source and version of each dataset). The baseline completes it and puts it in one place:

```yaml
# baseline.yml
datapack: {name: nominal_bench_setup_20261022T1012, format: 2, conform: true}
sources:                          # every original input, by git origin
  - {role: testdef, path: datapack/testdef/nominal/testdef.yml, repo: git@forge:lab/tests.git, commit: 3f2a9c1, tag: v1.4.0, clean: true}
  - {role: setup, path: datapack/setup/bench_setup.yml, repo: git@forge:lab/tests.git, commit: 3f2a9c1, tag: v1.4.0, clean: true}
  - {role: dictionary, path: datapack/setup/globals.yml, repo: git@forge:lab/tests.git, commit: 3f2a9c1, tag: v1.4.0, clean: true}
  - {role: dataset, id: app_sw, importer: release-store, source: releases/app, version: v0.3.0}
tools:                            # what processed them
  - {name: testsuit, version: 3.2.0}
  - {name: lab-testenv, kind: plugin, version: 0.1.0}        # generators, processors, importers
  - {name: jinja2, version: 3.1.6}
files:                            # each generated file and what produced it
  data/controller/input/controller.yml: {from: [datapack/setup/templates/controller.yml], method: template, sha256: 9e1f...}
  data/controller/input/profile.bin: {from: [datapack/setup/templates/profile.yml], method: generate, generator: profile-compiler, sha256: 44ab...}
```

When the sequencer produces the results zip (section 10), it extends the baseline with a `run` part:
- the sequencer version and its plugins;
- the git commit and tag of the lab inventory and of its library (roles and components);
- the concrete stages and components the run was bound to;
- the software version of each component, when its role offers a `version` command (for example `app-install --version` on a controller, the firmware id of an actuator controller), read before the first phase.

**Conformity.** A baseline is **conform** when every source is a clean, tagged git state, every dataset version was
confirmed, and no defined key was overridden by hand. This is what `--nocheck` relaxes today, and a `--nocheck`
datapack is marked `conform: false`.

- **Keys set by hand** at generation (`datapack --set key=value`, or **Keys set by hand** in the Editor's Generate
  dialog) are listed in the baseline under `keys_set_by_hand`.
  - One that sets a key no dictionary defines keeps the datapack conform.
  - One that overrides a defined key makes it `conform: false`, and the run's reasons name each overridden key with
    the value it replaced.
- **Dataset versions set for one generation** (`datapack --dataset-version id=version`, or **Baseline versions** in the
  Generate dialog) are listed under `versions_set_by_hand`.
  - One other than the version the setup writes keeps the datapack conform when it is a tag of its source
    (`tag: true`).
  - Otherwise (a branch, a commit) it makes it `conform: false`, the run's reasons naming it with the version it
    replaced.

An **expected baseline** is a YAML file with the same structure, holding only what must match: tags, versions, tool
versions, component versions, possibly with patterns (`tag: "v1.4.*"`). It is checked:
- by `datapack --check-baseline expected.yml pack.zip`, and when building with `datapack ... --baseline expected.yml`;
- by the sequencer at submission (`tsq submit --baseline expected.yml`, or `pipeline.baseline` in the test definition);
- before the first phase for the `run` part (component versions).

A non-conform datapack is **accepted but flagged**, never rejected. This covers both kinds: a datapack that is not conform in itself (`conform: false`), and one that does not match its expected baseline. A run is also non-conform when its self-test relied on a bypassed check (section 7.6). The run proceeds normally, and its verdict is unchanged, but:
- the run is flagged `non-conform` in the queue, in `tsq runs` and `tsq show`, in the REST API and the UI, and in the GitLab job trace;
- the differences are listed, one line per mismatch, kept in the run record and written to the results baseline (`run.conform: false` with the mismatches);
- the results zip is named with a `_NONCONFORM` suffix, like the `_DRAFT` suffix the datapack tool already gives to `--nocheck` datapacks.

So the identity of produced data can always be checked afterwards, and non-conform results can't be mistaken for baseline results.

## 6. Lab inventory: stages and components

The lab inventory follows the [Ansible YAML inventory](https://docs.ansible.com/ansible/latest/inventory_guide/intro_inventory.html) format. It is a well-known standard, and the same file can be used with `ansible` for ad hoc operations, but Ansible is not a dependency: the sequencer reads it with its own loader. The format maps naturally onto the lab:
- a **group** per stage, its hosts being the stage's components;
- a host listed in **several stage groups** is a shared component;
- a host in **no group** (directly under `all`) is an **ad hoc component**;
- **group variables** are stage-level settings and command overrides.

Sequencer settings use the `tsq_` prefix, the convention for tool-specific inventory variables.

The examples of this document use a sample lab: two identical stages of type `bench` (a controller, a logger and an acquisition unit each, joined by a shared switch) and a lab server running two simulations as ad hoc components. Two stages show concurrent runs and a shared component; a runnable lab built the same way is the [toy-train example](../../../examples/toytrain/README.md):

```yaml
# lab/lab.yml (Ansible YAML inventory format)
all:
  vars:
    ansible_user: tsq                              # standard names, reused by the sequencer
    ansible_ssh_private_key_file: ~/.ssh/id_lab   # key-based auth only, no password prompt
    tsq_remote_root: /opt/testrun                  # default target: <root>/<component>/{input,output}
    tsq_library: [roles/, classes/]                 # lab roles and component classes, relative to this file (section 7)

  hosts:                                           # ad hoc components: in no stage
    lab_srv:        {ansible_host: localhost, tsq_transport: local, tsq_role: sequencer, tsq_lock: none}
    sim_actuator:   {ansible_host: localhost, tsq_transport: local, tsq_extends: actuator_sim}
    sim_sensor:     {ansible_host: localhost, tsq_transport: local, tsq_extends: sensor_sim}

  children:
    bench_1:                                       # a stage
      vars:
        tsq_stage_type: bench                      # what datapacks ask for
      hosts:
        controller_1: {ansible_host: 10.42.1.10, tsq_extends: mcu_board}
        logger_1:     {ansible_host: 10.42.1.11, tsq_extends: sbc, tsq_role: logger}
        acq_1:        {ansible_host: 10.42.1.12, tsq_extends: sbc, tsq_role: acquisition}
        switch_1:     {ansible_host: 10.42.1.2, tsq_extends: plain_switch, tsq_role: switch}
        lab_switch:   {ansible_host: 10.42.0.2, tsq_extends: plain_switch, tsq_role: lab_network, tsq_lock: shared}
    bench_2:                                       # a second stage of the same type
      vars:
        tsq_stage_type: bench
        tsq_commands:                              # stage override: this bench's controller has no flashing helper
          install: {run: "flash-tool --input-dir {{ component.input_dir }}/app"}
      hosts:
        controller_2: {ansible_host: 10.42.2.10, tsq_extends: mcu_board}
        logger_2:     {ansible_host: 10.42.2.11, tsq_extends: sbc, tsq_role: logger}
        acq_2:        {ansible_host: 10.42.2.12, tsq_extends: sbc, tsq_role: acquisition}
        switch_2:     {ansible_host: 10.42.2.2, tsq_extends: plain_switch, tsq_role: switch}
        lab_switch: {}                             # shared with bench_1: joins both benches to lab_srv
```

- A stage is defined by its components (the hosts of its group) and its overrides (`tsq_commands` and the other variables of its group).
- Variables follow Ansible precedence: host over stage group over `all`. That holds for how the sequencer reaches a component too (`ansible_host`, `ansible_user`, `ansible_port`, `tsq_transport`, `tsq_remote_root`...): a value on a stage group applies to its hosts; a component shared by several stages takes only the values its stage groups agree on.
- A variable can hold keys of its own, written nested (`custom_grp: {keyA: some value}`) or as a dotted name
  (`custom_grp.keyA: some value`, read as the nested form).
  - Templates read them as `{{ component.vars.custom_grp.keyA }}`.
  - The levels merge them key by key: a stage group giving `custom_grp.keyB` and a host giving `custom_grp.keyA` give
    the host both, and a host value wins over the stage group's for the same key.
  - `tsq_` variables are given whole, never by a dotted name, and their content keeps its dots (a `tsq_hosts` name like
    `bench.pi`).
  - In the Editor, the variable tables show one row per key, named by its dotted path, and a dotted name typed there
    writes the nested form.
- `tsq_hosts`, in `all.vars`, is the lab's **host names**: a table `name: address` (an IP address or a DNS name), such
  as `tsq_hosts: {bench-pi: 10.0.1.20, psu-a: 10.0.1.31}`.
  - A component's address (`ansible_host`, or its inventory name when it gives none) can be one of these names.
  - The sequencer translates it itself wherever it uses the address: its SSH logins, its HTTP calls, and
    `{{ component.host }}` in commands. So a command run from another machine (a ping through a `via` component) gets
    the real address.
  - Nothing is written to `/etc/hosts`: no root access, nothing left behind, and other programs on the sequencer host
    do not know these names.
  - `{{ component.host_alias }}` is the name (empty when the component gives the address itself),
    `{{ lab.hosts.<name> }}` the address of any name; `{{ component.vars.ansible_host }}` stays what the inventory says.
  - A name of the table cannot stand for another name.
  - In the Editor, the lab defaults hold the table, and a component's Address field offers its names. The Infra tab
    shows the name, with its address when pointed at.
- `tsq_serial` is a component's serial number (optional), on the host itself: a value on a group is not inherited, each piece of hardware having its own. The Infra tab shows it (the table, a card pointed at, the component's details), run reports give it with the components a run used, and commands read it as `{{ component.serial }}` (`{{ lab.components.<id>.serial }}`). Documentation only: no command, lock or binding depends on it. The Editor's component form has a **Serial number** field.
- `tsq_description` says what an item is, shown in the editor and on the Infra tab. It is set at three levels, each separate and not inherited: in `all.vars` it describes the lab, on a stage group the stage, on a host the component. `tsq_label` is the component's short name.
- `tsq_icon` is how the Lab diagram (section 13.1) draws a component:
  - one of its built-in pictures (`server`, `workstation`, `switch`, `router`, `tap`, `embedded`, `board`, `sensor`,
    `instrument`, `power`, `simulator`, `storage`, `network`, `camera`, `generic`);
  - or an image of the lab repository (`.png`, `.jpg`, `.gif`, `.svg`, `.webp`), relative to the inventory, such as
    `icons/front_board.png`; the editor uploads one there;
  - without it, a plain box. Set on a group, it applies to its hosts;
  - an unknown picture or a missing file is an editor warning, never a reason for the lab not to load.
- `tsq_links` lists the components a component is wired to when its configuration does not say so (a tap between a
  board and a switch, a serial cable): a host, a list of hosts, or a mapping host: label (`{au: USB GPIO adapter}`).
  - The Lab diagram draws them, with the links it deduces itself: a status probe or a command running `via` another
    component, and the commands, probe, self-test or variables naming another one (`{{ stage.roles.<role>... }}`,
    `{{ stage.components.<id>... }}`, `{{ lab.components.<id>... }}`).
  - They are for the diagram only: no command, probe, lock or binding uses them.
  - A host that is not in the inventory stops the lab from loading.
- `tsq_tags` lists tags, on a host or a stage group: a datapack slot or stage slot asking for `tags` only binds to a component or stage having them all (section 8.1). The id of a component or stage is always one of its tags. Tags on another group apply to its hosts.
- `tsq_extends` is the component class each host is (section 7.2): a class of the library, or another host. It gives the implementations of the commands, the status probe and the self-test. Default `linux_system`. A host can add its own `tsq_commands`, `tsq_status`, `tsq_selftest` and `tsq_collect`, which win over the component's. The lab does not load when a host does not implement a command its role lists; a command a host implements that its role does not list is a warning.
- Each host has a role, a lab role (section 7.1): the commands it offers. It is the role of its component when that supports one (`controller_1` is a controller, as `mcu_board` supports only that role); when it supports several, `tsq_role` picks one (`sbc`: logger or acquisition); when it lists none (`lab_srv`, a plain `linux_system`), `tsq_role` gives any role. Several components of a stage can have the same role (two loggers): each slot of that role gets its own.
- `tsq_shell` is the shell the commands of a component run under, on the component (`bash`, `/bin/bash`, `"bash -l"` to read the login profile). By default, steps and commands run under `/bin/sh` (dash on Debian and Ubuntu), whatever the user's login shell, while short checks (probes, self-tests) run under the login shell; with `tsq_shell`, both use it. A POSIX shell is expected: the sequencer's own helpers (pid files, kill) run under it too.
- `tsq_ssh_host_key` pins the SSH key of a component: its public key (`ssh-ed25519 AAAA...`) or its `SHA256:`
  fingerprint, or a list of them.
  - The server must then present one of them, and no `known_hosts` file is read for that host, so a changed or spoofed
    key fails the login loudly.
  - Without it, the `known_hosts` of the user running the sequencer is checked. In a container it is usually empty, and
    every login fails with *Host key is not trusted*.
  - Declaring the keys in the inventory needs no `known_hosts` mounted in the container, and keeps the lab definition
    the one source of truth.
  - The sequencer never trusts a key just because the server sent it.

  To get a key:
  - on the server itself (the most trustworthy): `cat /etc/ssh/ssh_host_ed25519_key.pub`, the whole line; the other types are in the other `/etc/ssh/ssh_host_*_key.pub` files; on Dropbear, `dropbearkey -y -f /etc/dropbear/dropbear_rsa_host_key` prints the `ssh-rsa AAAA...` line to copy (never the private key: it stays on the server);
  - from a public key file on the sequencer host, such as a secret the component's image also installs: `file:/run/secrets/host_key.pub` (an absolute path, read at each login, one key per line); from a Dropbear private key, `dropbearkey -y -f host_key > host_key.pub` makes it (its output is read as is);
  - from a machine that already logs in to it, such as the docker host: `ssh-keygen -F <address> -f ~/.ssh/known_hosts` (`-F '[<address>]:<port>'` for a port other than 22) prints `<address> ssh-ed25519 AAAA...` lines: copy them from `ssh-ed25519` on, without the address;
  - a fingerprint instead: `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the server, the `SHA256:...` part.

  ```yaml
  controller_1:
    ansible_host: 10.42.1.10
    tsq_ssh_host_key: ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl
  logger_1:
    ansible_host: 10.42.1.11
    tsq_ssh_host_key:                          # several: any of them is accepted
      - SHA256:nThbg6kXUpJWGl7E1IGOCspRomTxdCARLviKw6E5SY8
      - ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBEmKSENjQEezOmxkZMy7opKgwFB9nkt5YRrYMjNuG5N87uRgg6CLrbo5wAdT/y6v0mKV0U2w0WZ2YB/++Tpockg=
  ```

  A malformed value stops the lab from loading. A value in a stage group or `all.vars` applies to all its hosts, for hosts cloned from one image.
- `tsq_file_transfer` is how `deploy`, `collect`, `push` and `pull` copy files: `auto` (the default) uses SFTP, and scp when the host has no SFTP server (Dropbear built without one, an image that cannot get one), found once per host; `sftp` or `scp` forces one. scp needs the `scp` command on the host (Dropbear images usually have it). The collect's progress works with both.
- `tsq_ssh_jump` names another host of the inventory that the SSH login of a component goes through, like `ssh -J`
  (ProxyJump): for a component in a sub-network the sequencer does not reach, behind a stage server or a bastion.
  - The sequencer logs in to that host (with its own `ansible_user`, key, port and `tsq_ssh_host_key`), then to the
    component through a tunnel in that connection (with the component's own ones: the two can differ). It checks the
    component's own host key end to end.
  - Nothing is installed, copied or left on the jump host.
  - It applies to the built-in commands and the custom SSH commands, which then work as for a host the sequencer
    reaches itself: the `run` commands, the status probe and self-test, the built-in `deploy` and `collect` (with the
    collect's progress), `push` and `pull`.
  - HTTP commands are not tunnelled: they still need a `via` (*Send it from* in the Editor) to be sent from inside that
    network.
  - The jump host's sshd must allow TCP forwarding (`AllowTcpForwarding yes`, its default). When it refuses, the login
    fails with a message saying so.
  - The jump host can have its own `tsq_ssh_jump` (several hops).
  - Set on a stage group, it applies to every component of the stage but the jump host itself:

  ```yaml
  bench_1:
    vars:
      tsq_stage_type: hil_bench
      tsq_ssh_jump: bench_1_srv                 # every component of the stage, through its server
    hosts:
      bench_1_srv: {ansible_host: 10.42.1.2}    # the one the sequencer reaches
      dut_1: {ansible_host: 192.168.7.2}        # on the server's private network
  ```

  An unknown host or a loop stops the lab from loading. The Lab view draws the link (`ssh`, from the jump host), and a component's details give, under **SSH by hand**, the OpenSSH commands to log in and to collect a slot's outputs by hand through the same hosts, to copy: `ssh -J tsq@10.42.1.2 tsq@192.168.7.2` and `scp -r -J tsq@10.42.1.2 'tsq@192.168.7.2:/opt/testrun/<slot>/output' .` (with your own keys). In the Editor, it is the component's **SSH jump host** field, and **Check reachability** checks the jump host.

  **Testing the connection, step by step.** The same section has **Test the connection** (any component reached with
  SSH, through jump hosts or not). It logs in again on new connections, one host after the other, and lists each step
  with its result and time:

  1. the address and port used, and where the inventory gives them (the host, its stage group, or above; a `tsq_hosts`
     name translated);
  2. the name resolved (on the sequencer host, or by the jump host for the next ones);
  3. the key file read (its type and fingerprint, to look for in `authorized_keys`);
  4. the host reached, with the SSH server's banner (OpenSSH, Dropbear...), from the sequencer host or through a tunnel
     the previous host opens;
  5. its host key accepted;
  6. the login with its key (a refused host key shows the key the server presents next to the pinned ones);
  7. then, on the component: a shell, its remote root (created, writable) and the file transfer (SFTP, or the scp
     fallback).

  **When a tunnel cannot be opened:**

  - The jump host itself is asked whether it reaches the component (`nc`, or bash's `/dev/tcp`, run there). This tells
    its sshd refusing the tunnel from a network problem.
  - The step says why: the jump host refusing tunnels (*administratively prohibited*: TCP forwarding off), or accepting
    them but failing to connect to the component itself (*Connection refused*: sshd not running there or on another
    port; a timeout: a firewall or a wrong address), with the fixes in that order.

  **When a step fails**, it stops there and lists the usual fixes:

  - sshd not running, a firewall, `AllowTcpForwarding no` on the jump host;
  - a key not in `authorized_keys`, with the command to add it. On Dropbear: where it reads them
    (`/etc/dropbear/authorized_keys` for root on OpenWrt-like images), the options refusing passwords or root, and
    putting the key in the image of a component reset from scratch;
  - a host key to pin, an unwritable remote root, no SFTP subsystem...

  **The same checks by hand.** Each step also shows the shell command that does the same check from the sequencer host,
  to copy and run there.

  - It uses OpenSSH and the sequencer's keys (`nc -zv`, `ssh ... -W host:port`, `ssh -v ... true`, `sftp -b -`), the
    jump hosts each with its own key (nested `ProxyCommand`).
  - They check the host keys as the sequencer does: the keys pinned in `tsq_ssh_host_key` are first written to
    `/tmp/tsq_known_hosts` and used alone. (A by-hand `ssh` that only reads `~/.ssh/known_hosts` says *Host key
    verification failed* where the sequencer logs in fine.) No check where the sequencer makes none.
- `tsq_type` and `tsq_types` are gone: `tsq_role` and `tsq_extends`, and `tsq_library`, replace them.
- In a library file, `models:` (and before it `components:`) is now `component_classes:`; a file still using either is refused, with a message saying to rename the key.
- `tsq_lock` is the lock mode of a component:
  - `exclusive` (default): one datapack at a time;
  - `shared`: several datapacks at once, for passive components such as a network switch nobody configures. In the example, `bench_1` and `bench_2` can run two datapacks at the same time although they share `lab_switch`;
  - `none`: never locked, for the sequencer component.
  - A `shared` or `none` component gives each run its own folders, `<remote_root>/.tsq/<run>/<component>/{input,output}`, so that two runs deploying to it at once do not clobber each other's files; an `exclusive` one uses `<remote_root>/<component>/{input,output}`.
- Components are taken out of scheduling by state, not by editing the file: a `broken` state (section 7.5), or `tsq maintenance <component>`.

### 6.1 Where the inventory lives

The inventory and its library live in the folder `lab.folder` of the main configuration (section 4.1), which the sequencer expects to be a **git clone** of the lab repository. The lab then has a history, and every run can name the exact lab definition it ran on.

- At startup and on `tsq lab reload`, the sequencer reads the git state of the folder: commit, tag on that commit, and whether the work tree is clean.
- A **warning** is shown when the folder is not a git work tree, has local changes, or is not on a tag (with `require_tag: true`, the default). It appears at startup, in `tsq lab status`, as a banner in the UI (where "not on a tag" is left out while the folder has local changes: those come first), and in the record of every run activated meanwhile.
- The warning does not stop the sequencer. The git state is written to the `run` part of each results baseline (section 5.3), so a run on an untagged lab is flagged non-conform when its expected baseline names a lab tag.
- **Reloading.** The inventory is loaded at startup and reloaded only on demand, never on its own.
  - `tsq lab reload` reloads the folder as it is.
  - `tsq lab reload --pull [<tag | commit>]` first fetches the lab repository and checks out that revision (the latest
    commit of the branch by default):
    - a fast-forward when the revision is further on the folder's branch, which keeps the folder on its branch;
    - otherwise it is checked out, detached; a rejected reload moves the branch back;
    - a lab on no branch, checked out on a tag, goes to the latest commit of the branch it pushes to (as in section
      13.2), and stays detached;
    - it is left as is when it is already there or ahead.
  - The Editor's Reload button does the same (section 13.2).
  - A reload is validated first and refused if invalid, leaving the folder on its previous revision.
  - Running datapacks keep the components they are bound to; the new inventory applies to the next activations.
  - While it is open, the UI's Infra tab looks every 2 s at the files the lab is read from (the inventory, the YAML
    files of its library folders, the components' icons: their modification times and sizes, not their contents).
    When one changed since the lab was loaded, it lists them and asks whether to reload (`GET /lab/changes`); it never
    reloads on its own. Other files of the lab folder do not count.

### 6.2 Emulated lab on a dev host

A lab can have an **emulated** twin that runs on one Linux computer, for writing and debugging tests and pipelines, and for demonstrations. It is the same mechanism as a real lab, with three files instead of hardware:
- **an inventory** with the same stage types and roles, where every component uses the `local` transport, each with its own `remote_root`;
- **lab components implementing the same roles** as the lab's, where each one runs its application as a local process (started by the sequencer, stopped by a signal) and replaces the hardware it touches by a stand-in, through host variables (`tsq_start_args`). The datapacks bind by role, so they bind unchanged;
- **a main configuration** (`testsuit.dev.toml`) pointing to that inventory, with local storage and the server listening on `127.0.0.1` only.

On the datapack side, only what the platform changes (addresses, for example) goes in a dictionary of its own, chosen by the setup configuration: `datapack <testdef> --setup-config emulated` builds the datapack of the same test definition for the emulated platform. Then `tsq run <datapack.zip> --local --config testsuit.dev.toml` runs it in the foreground, or `tsqd --config testsuit.dev.toml` serves the queue and the UI locally.

In the sample lab, an emulated platform would make:
- every computer a process with an address of its own on the loopback interface (`127.0.0.10` and up), which carries multicast traffic with no setup;
- the controller's microcontroller a host stub;
- the acquisition unit's GPIO inputs UDP datagrams from the sensor simulation;
- the switch disappear.

The [toy-train example](../../../examples/toytrain/README.md#emulated-mode-on-a-dev-host) has such an emulated platform.

A run on an emulated lab is flagged non-conform against the campaign's expected baseline, whose lab tag it does not match (section 5.3).

## 7. Lab roles, component classes and state monitoring

The lab library has two levels, each a hierarchy where one `extends` another:
- a **lab role** is abstract: what a component is for, as the commands it offers, each with what it does. A datapack binds a slot by role, so the commands it can use are known from the role alone, whatever the hardware;
- a **component class** (a **class**, under `component_classes:` in the YAML) is concrete: how a kind of component implements commands, how its state is monitored, its self-test and transport. A class lists the roles it supports, and the library checks it implements all their commands. Each lab component of the inventory extends a class (`tsq_extends`), has its role (or picks one of its roles with `tsq_role`) and must implement every command of that role.

Like classes in object-oriented programming:

| Lab | Object-oriented parallel | Example |
|---|---|---|
| lab role | abstract class (an interface): the commands offered, each with what it does, and no implementation | `controller`: `install`, `start`, `stop`, `ready`, `version` |
| component class | concrete: implements the commands of the roles it supports, adds a status probe and a self-test, and inherits the rest from its parent (`extends`) | `mcu_board`, extending `linux_system`, supports `controller` |
| lab component (inventory host) | instance of a concrete class (`tsq_extends`), with its own variables: address, remote root, label... It can still override a command (`tsq_commands`), like a per-instance method | `controller_1: {tsq_extends: mcu_board, ansible_host: 10.0.0.21}` |
| datapack slot | a variable typed by the abstract class: it uses only the commands of the role | `controller: {slot_class: controller_app, stage_slot: bench, role: controller}` in the setup |

A datapack references roles only. When it is activated, the sequencer picks, for each slot, a free inventory component of the required role (in a free stage of the type its stage slot asks for), and runs the role's commands with that instance's implementation: the same datapack runs on any lab whose instances implement its roles, real hardware or emulation (section 6.2).

Both are YAML, in the `tsq_library` folders of the inventory: a library file holds `roles:`, `component_classes:` or both. Plugins can also register them in Python (`register_role`, `register_component`).

### 7.1 Lab roles

```yaml
# lab/roles/bench.yml
roles:
  bench_app:                               # abstract: the hosts take one of the roles below
    extends: linux_system                  # deploy, collect, kill
    description: An application on a bench computer
    commands:                              # names, each with what it does: no implementation
      start:   Starts the application. State afterwards running.
      stop:    Stops the application cleanly. State afterwards idle.
      ready:   Waits until the application logs READY.
      version: Prints the version of the application, recorded in the results baseline.
  controller:
    extends: bench_app
    commands:
      install: Flashes the microcontroller part from the deployed inputs.
  logger:      {extends: bench_app}
  switch:      {extends: component}        # only monitored: no command
  lab_network: {extends: component}
  actuator:                                # the actuator controller, real or simulated
    extends: component
    commands: {stop: Stops the actuator., kill: Stops the actuator at once.}
  sequencer:   {extends: linux_system}     # the sequencer host: where the exploitation runs
```

**Command parameters.** A role can declare the parameters a command takes, so that a pipeline runs the same command several times in other contexts (one compiler, three products): the command is then a mapping with its `description` and its `params`, each named with what it is for. The role gives no value: the component classes give the defaults where they implement the command (section 7.2), the pipeline steps set them with `with:` (section 8.3), and the command reads them as `params.<name>`.

```yaml
roles:
  builder:
    extends: linux_system
    commands:
      compile:
        description: Builds one product.
        params:
          product: The product to build    # what it is for: no value here
          flags:   Compiler flags
      clean: Cleans the build folder.
```

A role extending another one can add parameters to a command it inherits (`compile: {params: {jobs: Parallel jobs}}`).

**Expected inputs.** A role can list the inputs a component of that role expects in its input folder, under `inputs`. Each one has:
- `name`: its path there, which is the `target` of the datapack input. A folder ends with `/`.
- `type`: `file` (the default) or `folder`.
- `optional`: whether the component can work without it.
- `description`: what it is and how to make it, in Markdown, as long as needed.

**Roles in a setup.** A role extending another one adds to its inputs, or redefines one by name. In a setup, a slot
class names the role of its slots (`role: controller`).

- Its configurations then start with the inputs that role requires: the Editor adds them when the role is picked, when
  a configuration is added, and when a slot class is created for a role.
- The Editor shows each input's description next to the datapack input that provides it.
- A required (not `optional`) input that a configuration does not generate (no input with that target, nor a folder
  target holding it) is an error, reported as early as possible:
  - on the slot class configuration in the setup, and on the test definition using it;
  - in the Datapacks overview (the input is listed as **missing** under its slot);
  - in the checks of **Generate…**, before anything is generated.
- A slot whose role differs from its type's is a warning.

```yaml
roles:
  controller:
    extends: bench_app
    inputs:
      - {name: app/, type: folder, description: "The release folder of the role: `make release`."}
      - {name: controller.yml, description: "Start from `templates/controller.yml` of the setup."}
      - {name: notes.txt, optional: true}
```

### 7.2 Component classes

```yaml
# lab/classes/bench.yml
component_classes:
  sbc:
    extends: linux_system
    roles: [logger, acquisition]           # the roles it supports: it implements their commands
    commands:
      start:   {run: "sudo systemctl start app-{{ component.role }}", timeout: 30s}
      stop:    {run: "sudo systemctl stop app-{{ component.role }}", timeout: 30s}
      ready:   {wait_for: {log: {file: "{{ component.output_dir }}/app.log", regex: "READY"}, timeout: 30s}}
      version: {run: "app-{{ component.role }} --version"}
    status:
      probe: {run: "systemctl is-active app-{{ component.role }}"}
      states:                              # first match wins, on the probe output
        running: {regex: "^active"}
        broken:  {regex: "^failed"}
        idle:    {regex: "^inactive"}

  mcu_board:
    extends: linux_system                  # Debian on the MPU, plus a microcontroller to flash
    roles: [controller]                    # its hosts are controllers, without tsq_role
    commands:
      install: {run: "sudo /usr/local/bin/app-install --input {{ component.input_dir }}", timeout: 2m}
      start:   {run: "sudo systemctl start app-{{ component.role }}"}
      stop:    {run: "sudo systemctl stop app-{{ component.role }}"}
      # ready and version too: a controller host must implement every command of its role

  plain_switch:
    extends: component                     # an unmanaged switch: only monitored
    roles: [switch, lab_network]
    transport: local                       # probed from the sequencer host
    status:
      probe: {run: "ping -c 1 -W 1 {{ component.host }}"}
      states: {running: {exit: 0}, offline: {exit: nonzero}}

  actuator_controller:                     # the real one, on the real bench
    extends: component                     # not a Linux system: its own protocol
    roles: [actuator]
    transport: vendor-udp                  # plugin (section 12)
    commands:
      stop:  {run: "stop"}
      kill:  {run: "stop"}
    status:
      probe: {run: "speed"}
      states: {running: {regex: "^[1-9]"}, idle: {regex: "^0"}}

  actuator_sim:                            # a simulation, from the inputs a datapack deploys
    extends: sim_base                      # the base of the simulations, listing no role
    roles: [actuator_sim]
    commands:
      start: {run: "sim actuator --config {{ component.input_dir }}/actuator_sim.yml", detach: true}
```

**Default parameter values.** A command implementing one with parameters (section 7.1) gives their default values under `params`, and reads them as `params.<name>`:

```yaml
component_classes:
  gcc_host:
    extends: linux_system
    roles: [builder]
    commands:
      compile:
        run: "make -C {{ component.input_dir }}/src {{ params.product }} CFLAGS='{{ params.flags }}'"
        params: {flags: "-O2"}             # product has no default: every step gives it
      clean: {run: "make -C {{ component.input_dir }}/src clean"}
```

A default is a template, rendered at run time with the step's keys. A command overriding another one (a class extending it, a stage or a host `tsq_commands`, section 7.4) keeps the defaults it does not give. A command of a role reads only the parameters its role declares, and gives a default only to those: the lab check refuses the others (`command 'compile' reads or sets parameter(s) target that its role does not declare`).

`roles` is inherited by the classes extending one, unless they list their own; a base class (`sim_base`) lists none. An inventory host extends one of them (`controller_1: {tsq_extends: mcu_board}`, a controller), or another host. The same roles can be implemented by other components in another lab: an emulated lab can implement them with local processes, as the toy-train example does in `lab/classes_emulated/`, and the datapacks bind to it unchanged (section 6.2).

### 7.3 Built-ins

| Name | Role: commands offered | Component: implementation and state |
|---|---|---|
| `component` | none: the abstract root, for components that are not Linux systems (a switch or a clock driven through their own API) | `unknown` state unless a `status` probe is defined |
| `linux_system` (extends `component`) | `deploy`, `collect`, `kill` | `deploy`: push `data/<slot>/input/` to `<remote_root>/<slot>/input/` (SFTP over SSH, or scp on a host without an SFTP server, see `tsq_file_transfer`; key-based, through its `tsq_ssh_jump` host when it has one); `collect`: pull `<remote_root>/<slot>/output/` back to `data/<slot>/output/`; `kill`: kill the process trees started by the run (section 11). State: `offline` when SSH fails, `running` while a unit started by the sequencer is active, `idle` otherwise |

### 7.4 Where commands come from

The commands of a component come from the lab only: its role lists them (with its parent roles: `controller` → `bench_app` → `linux_system`), and the implementation used is resolved in this order, last wins:
1. the chain of the host's component, from the base down (`component` → `linux_system` → `mcu_board`);
2. the stage `tsq_commands` (lab inventory);
3. the host's own `tsq_commands` (lab inventory);
4. an inline `run:` in a pipeline step.

A datapack does not redefine commands: what a test runs that the role does not offer is a `run:` step of its pipeline (the exploitation in section 8.3). A stage with a special way of deploying overrides the generic command for every datapack.

**A `run` command is one shell script.**

- Its lines run in the same shell, so a `cd` or an `export` on one line still holds on the next.
- It **stops at the first line that fails** (the sequencer runs it with `set -e`): its exit status is then that line's.
- This holds for every `run` written in the lab or a pipeline (commands, steps, status probes, self-tests, `wait_for`
  commands, commands run by hand), locally and over ssh, under `/bin/sh` or `tsq_shell`.
- To go on after a line that may fail, say so: `cmd || true`, an `if`, or `set +e` for the rest of the script.
- A probe with a list of checks (`run: [...]`, section 7.5) runs each shell check in a shell of its own.

**Its output reads line by line.**

- A step's `run`, and a command run by hand, are traced (`set -x`): each line they run is written to their output,
  after `+tsq$ `, just before what it prints.
- Their comment lines (`# ...` alone on a line) show there too, where they are (the sequencer makes each a no-op
  command, `: '# ...'`). Not in a here-document, a `case`, or after a line that goes on (`|`, `&&`, `\`).
- The step log and the Commands dialog of the Infra tab show those lines as a prompt, the dialog as they come.
- They show the ANSI colors and styles the command prints (`\e[0;32m`, bold, 256 colors and true colors). The other
  control sequences are dropped, and a `\r` rewrites its line as a terminal does.
- A line without any is colored by its words:
  - red for an error or a failure (`error`, `fail`, `exception`, a non-zero `exit status`...), with a Python traceback
    in red down to its exception line;
  - orange for a warning (`warn`, `deprecated`);
  - green for a success (`ok`, `success`, `done`, `passed`).
- A step's `expect` (`stdout`, `stderr`) is matched against what the command printed, without those lines.
- Status probes and self-tests are not traced: their answer is what their command prints.

**Its log says what it executes.**

- Before a `do:` step runs, its log names the lab command and where it comes from:
  `[tsq <time>] lab command 'deploy' of web-01 (slot node09, role webserver, from role webserver)`. Then comes
  `run on <host>: <command>`, with the command as rendered, its lines kept (indented after the first).
- The Run page shows both highlighted at the top of the step log, apart from the other notes of the sequencer: the lab
  command, and where it runs (`run on <host>`). The command itself is shown just below by its traced lines (the raw
  log keeps it whole).
- When the Editor is on, the Run page names the lab command of such a step above its log (framed as a problem when the
  step failed or ended in error), with an **Edit** button. It opens the lab in the Editor (in place, in a new browser
  tab) on that command, where it is defined: its class in the library, the `tsq_commands` of its stage, or those of an
  inventory host (its own, or of a host it extends). A command its component lacks opens that component in the
  inventory.
- Each step records it in `run.yml` as `lab_command` (`name`, `component`, `source`).

A `run` command can run **through another component** too, with `via` (a role of the component's stage, or another host), like a status probe (section 7.5): for a component in a sub-network behind the stage server, `start: {run: "obc-ctl --host {{ component.host }} start", detach: true, via: stage_server}`. Its processes and pid files are on that component, so `signal`, `kill`, an abort and the end of the run stop them there. The component's own host is then not needed to bind it (with an absolute `tsq_remote_root`, the default).

`via` only moves where the shell runs: the inputs are not copied to the `via` component. The built-in `deploy` (and `collect`) always go from the sequencer to the component itself (through its `tsq_ssh_jump` host when it has one, section 6), into `<remote_root>/<slot>/input`, and `{{ component.input_dir }}` still names that folder on the component, not on the `via` one (there is no `via.input_dir`). So:

- if the sequencer reaches the component, `deploy` works and a `via` command uses the files there, through the component: `run: "ssh {{ component.host }} app --config {{ component.input_dir }}/app.yml", via: stage_server`;
- if the component can **only** be reached through the `via` component, give it `tsq_ssh_jump: <that component>`
  (section 6).
  - The sequencer then reaches it through that component's SSH connection, `deploy` and `collect` included, with no
    file stashed there, and its commands need no `via` at all.
  - Without SSH forwarding on that component, `deploy` cannot push its inputs. Move the commands that need input files
    to the `via` component instead: give it a slot of its own whose inputs are those files, `deploy` them there, and
    run the command on it (with `{{ component.input_dir }}` then naming its own input folder). Copy what the component
    needs from there if it reads them itself.

**REST API commands.** A command (or a pipeline step, or a status probe, or a `wait_for`) can be an HTTP request rather than a shell command, for an instrument or a service driven through a REST API:

```yaml
component_classes:
  power_supply:
    extends: component
    roles: [power]
    commands:
      start:
        http:
          url: "{{ component.vars.api }}/outputs/1"            # a plain string is a GET of that URL
          method: PUT                                           # default GET
          headers: {Authorization: "Bearer {{ component.vars.token }}"}
          json: {enabled: true, voltage: "{{ component.vars.voltage }}"}   # or body: "raw text", or body_file: a path; params: query string
          expect: {status: [200, 204], json: {enabled: true}}  # default: a status below 400
          save: start_answer.json                               # the answer, in data/<slot>/http/ of the results
          timeout: 10s                                          # of the request, over the command's timeout (default 30 s)
          verify: false                                         # a self-signed lab server
      stop: {http: {url: "{{ component.vars.api }}/outputs/1", method: PUT, json: {enabled: false}}}
    status:
      probe: {http: {url: "{{ component.vars.api }}/outputs/1", extract: .enabled}}   # states match "true" or "false"
      states: {running: {regex: '^true$'}, idle: {regex: '^false$'}, offline: {exit: nonzero}}
```

- **Result**: the step succeeds when the answer is the expected one: every `expect` given (status codes, `regex` on the body, `json` values the answer must contain, other fields ignored), else a status below 400. A wrong answer makes the step `failed`; no answer (refused, timeout) makes it `error`. The answer goes to the step's log.
- **Body**: `json` (sets `Content-Type: application/json`), `body` (raw text, as written) or `body_file`, only one of
  them.
  - `body_file` is the path of a file whose bytes are sent as they are, like `curl --data-binary @file`
    (`Content-Type: application/octet-stream` unless a header gives it). The path can hold keys
    (`{{ component.input_dir }}/firmware.bin`).
  - It is read where the request is sent from. On the sequencer host, a relative path is in the run folder
    (`{{ run.dir }}`, the datapack's files), and only an absolute path works outside a run (a command run by hand from
    the Infra tab, a status probe). With `via`, on that component, where curl reads it.
  - A file that cannot be read makes the request unanswered (`error`).
  - While the file is sent, the step tells its progress, measured on the sending side (the sequencer as it reads the
    file, or curl's progress meter on the `via` component): a line in the step log at each tenth
    (`sent 12.0 MiB of 48.0 MiB (25%), 3.1 MiB/s`), and a progress bar on the running step in the Run page, on its card
    and above its log.
  - The bar is only there while the step runs (the step's `progress` in the live run, not kept in `run.yml`).
- **Extract**: `extract` takes a part of a JSON answer with a jq expression before it is checked.
  - A path: `.state`, `.jobs[0].state`, `.jobs[-1]` (the last), `.jobs[].id` (the list of every job's id),
    `."a key".x` or `.["a key"]`, `.` (all of it). A missing key or index gives `null`, as with jq.
  - Or any jq filter, written over several lines if need be (a YAML `|` block):
    `.jobs | map(select(.state == "run")) | length`, `.items[] | select(.name == "pump") | .status`. One value gives
    that value, none gives `null`, several give the list of them (wrap the expression in `[...]` to always get a list).
  - The `expect` rules, a probe's states and the logs see that part: a string as is (like `jq -r`), anything else as
    JSON. `save` keeps the whole answer.
  - An answer that is not JSON, or an expression that does not apply to it (a key of a list), makes the answer
    unexpected. An expression jq cannot read is an error of the file.
- **Where**: from the sequencer host. With `via` (a role of the stage, or a host), from that component with `curl`, for an API only reachable from inside a stage.
- **Secrets**: templates take tokens from variables (`{{ component.vars.token }}`). Headers whose name looks secret (`Authorization`, `X-Api-Key`, `token`, `cookie`...) are shown as `***` in the logs and the Infra tab.
- **A status probe**: its states match the answer's body; an `exit` rule sees 0 when the answer is the expected one, else the HTTP status. A `wait_for: {http: ...}` takes the same request and polls until the answer is the expected one. The former `wait_for` `http` keys `status` and `regex` are now under `expect`, and refused at their old place.
- **In the Editor**: **REST API** is a command kind and a step action, next to shell command and Python script, with fields for the method, URL, headers, query, body (none, JSON, raw text or a file path, with key completion), extract jq expression (a field that grows to several lines), expected answer and the file the answer is saved in; the step palette offers **REST API call**.

The commands, status probes and self-test checks of a component can use the **other components of the lab** in their keys, with their id, host, role, label and variables (as seen in their stage):
- `{{ stage.roles.<role>.host }}`: the component of that role in the component's stage (the first one when the stage has several), for a lab component that works in any stage (`{{ stage.roles.stage_server.vars.psu_address }}`);
- `{{ stage.components.<host>.host }}`, `{{ stage.id }}`, `{{ stage.type }}`, `{{ stage.vars }}`: the stage itself and its components by inventory name;
- `{{ lab.components.<host>.host }}`: any host of the inventory (its address, a name of `tsq_hosts` translated; `.host_alias`: that name); `{{ lab.hosts.<name> }}`: the address of a name of `tsq_hosts`; `{{ lab.stages.<stage>.components }}`: the hosts of a stage.

A component's own variables (`{{ component.vars }}`) include those of its stage group in its status probe and self-test too.

**Comments.** A command, and a status probe (section 7.5), can carry `comments`: free notes for the people who maintain it (Markdown, as long as needed), such as why it is done this way, what to beware of, or what was tried before. They never change what runs: the sequencer neither runs nor renders them (a `{{ ... }}` in them stays as written and reads no key), and a component that overrides a command or a probe brings its own comments, or none.

```yaml
    commands:
      start:
        run: "sudo systemctl start app-{{ component.role }}"
        comments: |
          Through systemd rather than detached: the unit restarts the app after a watchdog reset,
          which a detached process would not survive.
    status:
      probe: {run: "systemctl is-active app"}
      states: {running: {regex: "^active"}, idle: {regex: "^inactive"}}
      comments: "`activating` is matched by nothing on purpose: unknown until the unit settles."
```

The Editor gives them a Comments field in the command and status probe forms, and shows them where a command or a probe is shown read-only: an inherited command or probe, the hover help of a slot's commands in the pipeline, and the Commands and State dialogs of the Infra tab.

### 7.5 State monitoring

Each component has a monitored **state**:

| State | Meaning |
|---|---|
| `offline` | unreachable |
| `idle` | reachable, nothing running |
| `configured` | inputs deployed, not started |
| `running` | started |
| `broken` | reachable but faulty |
| `unknown` | no probe can tell |

- The **state monitor** runs each component's `status` probe periodically: every `status.interval` (default 30 s), more often for the components of active runs. Results go to the event bus and the state store.
- The sequencer also knows the **expected** state: `configured` after `deploy`, `running` after `start`, `idle` after `stop`. When the probed state differs from the expected one (expected `running`, probed `idle` or `broken`), an event is raised. The step fails or only warns, as set by `on_state_mismatch: fail | warn` (default `warn`).
- A state can be waited for in a pipeline: `wait_for: {state: running}`.
- A probe can hold **several checks**, `run: [<check>, <check>...]`, of any kind and mixed:
  - a shell command (a string, or `{run: <command>, timeout: <duration>}`);
  - an HTTP request (`{http: <request>}`, section 7.4);
  - a plugin state probe (`{<name>: <spec>}`).

  How they combine:

  - Each runs whatever the others gave, and is OK when it exits with 0 (an HTTP request: when its answer is the
    expected one).
  - The rules match their outputs (a request: its body), one after the other. An `exit` rule matches the first
    non-zero exit status (a request not answering as expected: its HTTP status; 0 when all are OK).
  - The state is `offline` only when no check answered.
  - A check's own `timeout` wins over the probe's.
  - The Infra tab shows each check with its answer, OK or FAILED. The Editor gives each check a **shell command** or
    **HTTP request** switch, and **+ Add a shell check** and **+ Add an HTTP check**.

  ```yaml
  status:
    probe:
      run:
        - systemctl is-active app                          # the service runs
        - {http: {url: "http://{{ component.host }}:8080/health", extract: .state}, timeout: 5s}   # and answers
    states: {running: {regex: "^active\\nready"}, broken: {exit: nonzero}}
  ```
- A component the sequencer cannot reach itself, in a sub-network behind the stage server, is probed **through another
  component**.
  - `status.via` names a role of its stage, else of an ad hoc component (in no stage; several of that role: name one by
    its host id), or another host.
  - The probe's command runs there, with that component's transport, and gets `{{ component.host }}` (the component
    probed) and `{{ via.host }}`.
  - The `run` checks of its self-test run there too. The checks of a Linux system (login, remote root, disk, clock) are
    skipped: shown as `skipped` (grey) in the self-test results, not as passed.
  - `via` takes a `run`, `http` (sent with curl from there) or plugin probe.
  - A component that is off between runs is mapped to `idle`, not `offline`, so that its stage stays available:

  ```yaml
  obc:
    extends: component
    roles: [obc]
    status:
      via: stage_server                     # the stage's component of role stage_server
      probe: {run: "psu-ctl get ch1; ping -c 1 -W 1 {{ component.host }} >/dev/null && echo UP || echo DOWN"}
      states: {running: {regex: "ON[\\s\\S]*UP"}, broken: {regex: "ON[\\s\\S]*DOWN"}, idle: {regex: "OFF"}}
  ```
- A `broken` or `offline` component is not used for new runs. A stage stays available while some of its components are not, as long as the others can take the slots a run needs (section 9: they are left out of the run). A component that recovers becomes available again, unless an operator put it in `maintenance`.

This is distinct from the **lock state** (free or held by a run), shown next to it.

### 7.6 Platform self-test

Before each datapack, once its resources are locked and before anything is deployed, the sequencer runs a **self-test** of every component bound to the run, in parallel. It checks that each one can be reached and used, so that a run does not fail halfway because of the platform.

A lab component gives its checks in `selftest` (a host in `tsq_selftest`), and a derived component adds to its parent's checks:

| Component | Checks |
|---|---|
| `component` | its `status` probe answers, and the state is not `broken` or `offline` |
| `linux_system` | the above, plus: SSH login with the lab key, `<remote_root>/<component>/` writable, free disk space above `min_free_space`, clock offset with the sequencer host under `max_clock_offset` (default 1 s) |
| classes | anything specific, for example `app-install --check` on a controller, or a ping of the switch |

```yaml
component_classes:
  mcu_board:
    extends: linux_system
    selftest:
      - {id: mcu_link, run: "sudo /usr/local/bin/app-install --check", timeout: 20s}
```

- **When it passes**, the run goes on, and the results are kept in the run record and in the results datapack (`selftest.yml`).
- **When a check fails**, nothing is deployed. The failing component is marked `offline` or `broken`, the run's locks are released, and the run goes back to the head of the queue for its priority: it can then bind another stage, or wait. After `selftest.max_attempts` failed attempts (default 3), the run ends with the verdict `error`.
- `tsq selftest [<stage | component>]` runs the same checks on demand, for example after maintenance, without any datapack.
- A component whose self-test failed **stays** `broken` (or `offline`) even when its probe says it is healthy, until a self-test passes. Its detail tells which check failed.
- With `selftest.when_idle` (default `true`), a self-test also runs when a component becomes `idle` (it was offline, broken, running...), except for a component an active run holds. A component kept broken by its self-test is tested again when its probe says it is idle, at most once a minute, and comes back once a test passes.

**Bypassing a check for a while.** A check can fail for a reason that does not matter to the tests, for example a clock offset over `max_clock_offset` on a host whose clock cannot be fixed now. Such a check can then be **bypassed** for some hours, from the Infra tab (Bypass… beside the check, in the self-test or state dialog) or with `POST /components/<id>/bypass` `{check, hours, reason, by}`:
- the bypass needs a reason and lasts at most 72 hours, and it ends by itself (or with End bypass, `hours: 0`). The `login` and `status` checks cannot be bypassed: nothing could run without them;
- the self-test runs again at once: while only bypassed checks fail, it passes and the component is usable. The check still runs every time, and its failure is still reported, as bypassed;
- every run whose self-test relies on a bypassed check is **not conform** (section 5.3): its results zip ends in `_NONCONFORM`, and the run record, `run.yml` and the results baseline list the check, its failure, the end of the bypass, who set it and why. `selftest.yml` keeps the check with its `bypassed` entry;
- a check that passes now can be bypassed too, ahead, when it fails once in a while: the component then stays usable the next time it fails. Only the runs whose self-test sees it fail are not conform; those that see it pass stay conform. The Infra tab shows the check as bypassed, with "passes now";
- the Infra tab shows a `bypass` badge on the component while a bypass lasts.

### 7.7 Commands run by hand, in maintenance

A component in maintenance (or in a stage in maintenance) can have its commands run by hand, to check or fix it.

- Use the **Commands…** button on the Infra tab, or `GET /components/<id>/commands` and
  `POST /components/<id>/commands/<command>`.
- It is refused while a run holds the component.
- The keys set by hand in that dialog are remembered in the browser for each component: it opens again with the last
  ones.
- Its commands are listed folded and by name, in alphabetical order, so that all of them are in sight and one is found
  at once:
  - a click on one's bar shows what it runs;
  - **Run now** runs it;
  - with the Editor on, the pen at the end of each opens the lab in the Editor on that command, where it is defined
    (`source` of each command in the answer of `GET /components/<id>/commands`: `class M`, `stage S` or `host H`).

- **`run` commands** run with the keys of the lab, as a status probe does: `component.*` (with `component.vars`), `via`, `stage.*` and `lab.*`. There are no datapack keys (`slot`, `slots`), so a command that needs one does not render unless the key is set by hand. A command's parameters (section 7.1) take their defaults as `params.*`; one without a default, or another value, is set by hand (`params.product`). A command with `via` runs through that component.
- **Keys set by hand.** The dialog's **Keys set by hand** gives values for the commands run from it (`{"keys": {"params.speed": 3}}` in the body of the `POST`; `POST /components/<id>/commands` with the same body shows the commands as they would run, without running any). A key can be one the lab does not define (the dialog proposes the undefined keys its commands read), or one it defines, which is then overridden for these commands only: the lab files are not changed. A value is read as YAML (`3` is a number). Each row says which of the two it is, with the value it replaces.
- **A detached command** (`detach: true`, such as `start`) keeps running. Its pid file goes under `<root>/.tsq/manual/<component>/`.
- **`signal` commands and the built-in `kill`** stop the processes started by hand there.
- **`http` commands** send their request with the keys of the lab, from the sequencer host or through their `via`; the Infra tab shows the status and the answer.
- **Other commands** (`deploy`, `collect`, `wait_for`, `python`) need a run, and are not offered.
- **A component that does not answer.**
  - The commands are shown with its remote root, which can need an ssh login (a root under `~`). The dialog waits for it
    3 seconds at most. Past that, or when the login fails, the commands are shown with the root as configured, and a
    note says so (`root_note` in the answer).
  - A component whose `run` commands all go through another component (`via`) is not looked up at all. It is not
    reached itself, so its root is the one configured, with no note, and `signal` and `kill` only reach the processes
    on its `via` components.
  - Running a command that does not run on the component (a `run` command with `via`, or an `http` command) never
    reaches it either, even when other commands of it do: no ssh login, no warning, and its keys have the root as
    configured. Its host may not be an address the sequencer can reach, or an address at all (a name given to a tool on
    the `via` component).
  - If the sequencer itself does not answer within 30 seconds, the dialog says so, with a **Retry** button.
- **Each command run by hand** is recorded as a `manual_command` event, which is kept for audit, with the keys set by hand it ran with and, for each one that overrides a key of the lab, the value it replaced.

## 8. Datapack side: resources needed and pipeline

### 8.1 Resources a datapack needs

The setup configuration (datapack side) lists the **slots** the test needs, each with a **role**, and the **stage slots** that group slots which must be bound in one lab stage, each asking for a stage type. A slot in no stage slot is an **ad hoc slot**. At activation:
- each stage slot is bound to a free lab stage of its type;
- each slot of a stage slot is bound to its own lab component of that stage, whose role is the slot's role or extends it;
- each ad hoc slot is bound to a free ad hoc lab component whose role is the slot's role or extends it;
- `tags` on a stage slot or a slot keep only the lab stages or components having all of them (`tsq_tags`, the id being one): they route a test to given hardware, or to a subset of it.

**How slots get their components.** A stage can have several components of a role.

- Within a stage, the slots with the fewest possible components are assigned first. So the only component of a
  specific role (one extending the slot's role) or with a required tag goes to the slot that needs it. The slots with
  several options are assigned next.
- Each slot takes, in inventory order, a component of its very role before one of a role extending it.
- When a choice leaves a later slot without a component, the sequencer takes another one.
- A stage is bound only when each of its slots gets a distinct component; `tsq check` and the run's resources page say
  what is missing.
- To pin a slot to a given component, give it that component's id as a tag. For components tied to given wiring, a
  derived role (`fast_logger: {extends: logger}`) is clearer than tags.

In the Editor, a stage slot lists one row per slot of each role, with **+ another <role>** while its lab stages have more components for that role. The **Tags** of a slot propose the tags of the lab components it could be bound to (its role or one extending it, in the stages its stage slot can take); those of a stage slot propose the tags of the lab stages of its type. The inventory form sets `tsq_tags` on a component or a stage.

A datapack has slots and stage slots; the lab has components and stages. The former datapack names (`component_types` and `slot_types`, a configuration's `components`, `stages` and `realms`, a slot's `stage`, `realm` and `type` (now `slot_class`), a step's `component`, a phase's `components`, `stages` and `realms`, `for_each: components`) are refused, with the current one.

```yaml
# setup file (datapack)
configurations:
  sim_bench:
    stage_slots:
      bench: {type: bench}               # bound to the lab stage bench_1 or bench_2, whichever is free
    slots:
      controller:  {slot_class: controller_app, configuration: standard, stage_slot: bench, role: controller}
      logger:      {slot_class: logger_app, configuration: standard, stage_slot: bench, role: logger}
      acquisition: {slot_class: acquisition_app, configuration: standard, stage_slot: bench, role: acquisition}
      actuator:    {slot_class: actuator_sim, configuration: standard, role: actuator_sim}   # ad hoc
      sensor:      {slot_class: sensor_sim, configuration: standard, role: sensor_sim}       # ad hoc
      analysis:    {slot_class: exploit, configuration: standard, role: sequencer}           # ad hoc: lab_srv
  calibrated:
    stage_slots:
      bench: {type: bench, tags: [rev_b]}  # only a bench stage tagged rev_b
    slots:
      logger:      {slot_class: logger_app, configuration: standard, stage_slot: bench, role: logger, tags: [calibrated]}
      logger_2:    {slot_class: logger_app, configuration: standard, stage_slot: bench, role: logger}  # another logger
```

A datapack can therefore lock several lab stages (one per stage slot) and ad hoc components. Here the analysis runs on the sequencer host (`role: sequencer`); a separate exploitation server would be an ad hoc component with its own role.

### 8.2 Slot classes

Slot classes (in the setup file) declare the inputs of the slots, by configuration. They say nothing about commands: a slot gets those of its lab role, implemented by the lab component it is bound to (section 7).

```yaml
slot_classes:
  controller_app:
    configurations:
      standard:
        inputs:
          - {source: "{{ app_sw.path }}/controller/", target: app/, method: copy}
          - {source: templates/controller.yml, target: controller.yml}
  actuator_sim:
    configurations: {standard: {inputs: [{source: templates/actuator_sim.yml, target: actuator_sim.yml}]}}
  exploit:
    configurations:
      standard:
        inputs:
          - {source: scripts/check_data.py, target: check_data.py, method: copy}   # its own checks (a python step)
```

The criteria are not inputs of a slot: the exploit steps of the pipeline name them, and the datapack holds those only (section 8.3).

`extends` and `commands` in a slot class, or `commands` in a slot, are refused with what to write instead. A command only this test needs is a `run:` step of the pipeline, on the slot (section 8.3).

### 8.3 Pipeline (test definition)

The pipeline lives in the test definition (already kept as is in the datapack). Its syntax is close to GitLab CI so that it reads familiar. Every phase follows the same rules, the exploit phase included: it lists the stage slots and ad hoc slots it needs, can take earlier phases' outputs as inputs, and runs steps.

The test definition can also have a **description document**, `description_file`: a Markdown file rendered with the
keys at generation. Its pictures, linked files and includes (`@include{...}`: Markdown, text, pictures, PDF, Office
documents) are shipped in the datapack (see the
[datapack README](../datatools/datapack/README.md#description-document) and SPEC §5.2.1).

- The Datapacks page shows it under the test definition's name.
- The test definition form has a **Description document** section, to pick the file and see it rendered with its
  problems.
- The Run page has a **Description** tab, as its datapack holds it.

An AI can write a whole test definition (pipeline, dictionaries, criteria, description) from a test specification with the prompt [docs/ai/testdef_prompt.txt](../../../docs/ai/testdef_prompt.txt): give it the prompt, the specification, the roles of the lab library and the setup to reuse, then check its output with `tsq validate <testdef.yml> --lab <inventory>` and `mxp lint`.

```yaml
pipeline:
  timeout: 15m
  phases:
    - id: test_run
      stage_slots: [bench]                      # stage_slot locked for this phase (with its lab stage)
      slots: [actuator, sensor]            # ad hoc slots locked for this phase
      steps:
        - {id: deploy, for_each: slots, do: deploy}                    # fan-out, in parallel
        - {id: flash_controller, slot: controller, do: install, needs: [deploy]}
        - {id: start_sims, for_each: [actuator, sensor], do: start, needs: [deploy]}
        - {id: sims_ready, for_each: [actuator, sensor], do: ready, needs: [start_sims]}
        - {id: start_logger, slot: logger, do: start, needs: [deploy]}
        - {id: logger_ready, slot: logger, do: ready, needs: [start_logger]}
        - {id: start_acq, slot: acquisition, do: start, needs: [deploy, sims_ready]}
        - {id: acq_ready, slot: acquisition, do: ready, needs: [start_acq]}
        - id: start_controller                                                   # rendez-vous
          slot: controller
          do: start
          needs: [flash_controller, sims_ready, logger_ready, acq_ready]
        - {id: controller_running, wait_for: {state: running, slot: controller, timeout: 20s}, needs: [start_controller]}
        - {id: run, delay: "{{ scenario.duration_s }}s", needs: [controller_running]}   # no objective end
        - {id: stop_controller, slot: controller, do: stop, needs: [run]}
        - {id: stop_all, for_each: [acquisition, logger, actuator, sensor], do: stop, needs: [stop_controller]}
      finally:                                                              # always runs, even on abort
        - {id: kill_leftovers, for_each: slots, do: kill, if: "not succeeded('stop_all')"}
        - {id: collect, for_each: slots, do: collect}

    - id: exploit
      needs: [test_run]
      slots: [analysis]                    # an ad hoc slot (bound to the sequencer host)
      inputs:                              # outputs of earlier phases become inputs
        - {from: "test_run:logger/output/logger.csv", to: "analysis/input/data/"}
        - {from: "test_run:actuator/output/actuator.log", to: "analysis/input/data/"}
      steps:
        - {id: deploy, slot: analysis, do: deploy}
        - id: check_data                   # a command of this test only: a python step on the slot
          slot: analysis
          needs: [deploy]
          python: {script: "{{ slot.input_dir }}/check_data.py", args: ["{{ slot.input_dir }}/data"]}
        - id: analyse                      # the criteria, on outputs of the test run (exploit step, below)
          needs: [check_data]
          exploit:
            criteria: [criteria/speed]     # scenario folders, relative to the test definition
            data: ["test_run:logger/output/logger.csv", "test_run:actuator/output/actuator.log"]
          timeout: 15m
      finally:
        - {id: collect, slot: analysis, do: collect}
```

Phase fields: `id`, `needs`, `stage_slots` (stage slots, each with the lab stage bound to it), `slots` (ad hoc slots), `inputs`, `steps`, `finally`, `timeout`, `comments`.

**Comment cards.** A phase, and a sub-pipeline (section 8.4), can carry `comments`: notes on its graph in the Editor, like sticky notes, for the people who read the pipeline (Markdown). They never change what runs: the sequencer neither runs nor renders them (a `{{ ... }}` in them stays as written and reads no key). Each card has its `text`, and optionally:
- `step`: the step it is pinned to, an id of its phase (`steps` or `finally`) or sub-pipeline; without it the card is free. A dashed line links a pinned card to its step, in the Editor and on the run page (to the frame of a sub-pipeline when pinned to its `uses` step);
- `x` and `y`: its place in pixels, written by the Editor when the card is dragged: on the graph for a free card, from its step for a pinned one, so that a pinned card follows its step when the graph is laid out again. Without them, a free card goes under the steps and a pinned one above its step;
- `width` (default 220);
- `color`: `yellow` (the default), `orange`, `red`, `pink`, `purple`, `blue`, `green` or `grey` (each with a light and a dark shade, following the UI theme), or any `#rrggbb` (or `#rgb`).

The run page shows every card: those of a phase under its frame, and those of a sub-pipeline at the bottom of its frame, once for each `uses` step of it (at any depth).

A card can also be given as its text only. A card pinned to a step that its phase or sub-pipeline does not have is shown free, with a warning in the Editor (never an error: a note does not stop a run).

```yaml
    - id: test_run
      ...
      comments:
        - text: "**Why a plain delay**: the scenario runs by itself. Keep `run` longer than `scenario.duration_s`."
          x: 430
          y: -110
          width: 320
        - text: "only when `down` failed"
          step: kill_leftovers                # pinned: follows the step; x, y (if any) are from it
          color: red
        - "Check the logger first"            # its text only: free, placed by the Editor
```

Step fields:
- `with`: the parameters of the command of a `do` step (section 7.1), of a sub-pipeline (`uses`, section 8.4), or the keys an `exploit` step gives its criteria (below);
- target: `slot`, or `for_each` (a list of slots, `slots` for all the slots of the phase, or a role); the step runs on the lab component bound to each slot;
- action, one of: `do` (a named command), `run` (inline shell), `python` (a Python script, below), `http` (a REST API call, section 7.4), `exploit` (criteria on outputs of the run, below), `manual` (an operation a person does on the bench, below), `push` / `pull`, `delay`, `wait_for`, or a plugin step type;
- options: `needs`, `if`, `expect`, `timeout`, `retries`, `detach`, `continue_on_error`, `breakpoint`, `env`.

**Breakpoints.** `breakpoint` pauses the run after the step, for the operator's **Continue** (section 10.4, step-by-step
mode):

- `manual` (the default, not written): only when an operator ticks its **Breakpoint** box during the run;
- `always`: after every run of the step;
- `on_error`: only when the step itself ended `failed` or `error` (even with `continue_on_error`, which lets its
  dependants go on once the operator says **Continue**).

More:

- A skipped step never pauses, nor a `finally` step.
- A run whose pipeline writes one starts in step mode **at breakpoints**. The operator can untick a written breakpoint
  for that run, or turn the step mode **off**.
- The step's card shows a **⏸ breakpoint** (or **⏸ on error**) tag, in the pipeline editor and on the Run page (struck
  there when cleared; there, a breakpoint ticked for the run shows too, before the step runs).
- In the pipeline editor, it is the **Breakpoint** choice of the step's **Options**.
- A pause waits at most `[sequencer.breakpoints] timeout` (1 hour by default) for **Continue**. Then the run ends in
  error: a **breakpoint timeout** (section 10.4).

```yaml
- {id: flash, slot: dut, do: flash, breakpoint: on_error}   # look at the bench before the next steps go on
```

**Command parameters.** A `do` step gives the parameters its command declares (section 7.1) with `with:`, so the same command runs several times in other contexts:

```yaml
- {id: build_pilot, slot: builder, do: compile, with: {product: pilot}}
- {id: build_tm,    slot: builder, do: compile, with: {product: telemetry, flags: "-O0"}, needs: [build_pilot]}
- {id: build_mine,  slot: builder, do: compile, with: {product: "{{ slot.id }}-{{ testdef.id }}"}}
```

- **Values**: templates, rendered at run time with the step's keys, so the run-time keys work (`slot.*`, `component.vars.*`, `stage.*`, `run.id`, the `params.*` of an enclosing sub-pipeline). A parameter a step does not give takes the default of the component class bound to its slot.
- **Only parameters**: a command reads its parameters as `params.*`, and only them (not those of an enclosing sub-pipeline: pass them on, `with: {product: "{{ params.product }}"}`). A step never overrides a plain key of the test for a command: `with:` names parameters, never dotted keys.
- **Checks**: a name the role does not declare is an error of the datapack (refused when it is posted, and listed by the Editor); a parameter with neither a value nor a default on the lab component the slot would be bound to is listed by the Editor, and makes the step `error` at run time, naming it. The step log says the values it ran with (`parameters: flags=-O0, product=telemetry`), and the Run page shows them with the lab command.

`expect` gives the expected result of a step: `exit` (exit codes, default `[0]`), and optionally `stdout` or `stderr` (regex). A step that ran but did not give the expected result is `failed`. A step that could not run or did not finish normally is `error`: a crash (killed by a signal), a timeout, a transport failure, an unreachable or broken component, or an internal sequencer error.

**Python steps** (SQ-32). `python` runs a Python script where `run` would run a shell command: on the lab component bound to the step's slot, or on the sequencer host for a step without one. It is also allowed wherever a lab component implements a command, so a component's `start` or `ready` can be a script.

```yaml
- id: check_peak                           # inline code, on the sequencer host
  needs: [run]
  python:
    code: |
      import csv, sys
      rows = list(csv.DictReader(open(keys["run"]["dir"] + "/data/logger/output/logger.csv")))
      top = max(float(r["value"]) for r in rows)
      print(f"peak value {top}")
      sys.exit(0 if top <= keys["limits"]["max_value"] else 1)
- id: analyse                              # a script deployed with the slot's inputs
  slot: analysis
  needs: [deploy]
  python:
    script: "{{ slot.input_dir }}/analyse.py"
    args: ["{{ slot.input_dir }}/data", "{{ slot.output_dir }}"]
    interpreter: "{{ component.vars.venv }}/bin/python"   # default: the lab component's tsq_python, else python3
```

- **Source**: `script` is a path on the target, usually an input of the slot (`data/<slot>/input/`, so it is part of the datapack and of its baseline); `code` is inline and sent with the command. One of the two.
- **Keys**: before the script runs, the sequencer writes every key the step's templates can use (the datapack's `context.yml` and the run-time keys) to a JSON file, under `<remote_root>/.tsq/<run>/<lab component>/python/<step>/` with the wrapper below, and gives its path in `TSQ_KEYS`. The script finds them already loaded as `keys`, or reads them with `json.load(open(os.environ["TSQ_KEYS"]))`. `args`, `env`, `script` and `interpreter` are Jinja2 templates like any command; inline `code` is not (it reads `keys`).
- **Result**: the same as for `run`: the exit status and output are checked against `expect`, and `timeout`, `retries`, `detach` and `continue_on_error` apply. A small wrapper runs the script and turns an uncaught exception into exit status 70 with its traceback on stderr, which makes the step `error`, not `failed`: a crashed check says nothing about the system under test.
- **Where**:
  - on a `linux_system` component: through its transport like any command, in the same process group and pid file, so
    `kill` stops it. With `interpreter`, else the component's `tsq_python` variable, else `python3`. The target needs
    nothing but a Python 3 interpreter, not testsuit.
  - without a slot: on the sequencer host, in the run folder (relative paths such as `data/logger/output/logger.csv`
    work), with the daemon's own interpreter by default, so testsuit and its libraries are there. Still as a separate
    process, never inside `tsqd`, so a script cannot block the daemon or crash it.
- **Help in the Editor**: the step palette offers **Python script** next to **shell command**, the step and command forms switch between a script file (with its arguments) and inline code edited as Python, and `tsq validate` lists each python step with its script.

The toy-train example has one: `check_data` in the exploit phase of its test definitions runs `setup/scripts/check_data.py`, deployed with the analysis inputs, to check that the test run collected complete data before its criteria judge it.

**Exploit steps** ([SPEC](SPEC.md) section 6.8). `exploit` binds criteria (mexploit scenarios) to the run contents they check, in the pipeline, where the steps that produce those contents are:

```yaml
- id: speed_criteria
  needs: [collect]
  exploit:
    criteria: [criteria/max_speed]                      # scenario folders, relative to the test definition
    data: ["test_run:telemetry/output/telemetry.csv",   # [<phase>:]<slot or *>/<path> of the run folder,
           "test_run:propulsion/output/*.propj"]        # globs allowed; templates allowed
    name: "Max speed criteria"                          # title of the report (optional)
```

- **Keys of the criteria**: `with:` on the step gives keys that its criteria read and the test does not define (a threshold for this step only). Write them as `params.<name>`, the way commands read their parameters, and read them as `{{ params.<name> }}` in the scenarios:

  ```yaml
  - id: speed_criteria
    with: {params.speed_limit: 0.5, params.tolerance: "{{ speed.tolerance * 2 }}"}
    exploit: {criteria: [criteria/max_speed], data: ["test_run:telemetry/output/telemetry.csv"]}
  ```

  A value is a template, rendered with the step's keys. A plain key (not `params.*`) is accepted with a warning, when the test does not define it; a key the test defines (its dictionaries, `testdef.*`...) is an error: an exploit step never overrides the test's value. A key the criteria read that neither the test, the run nor `with:` defines is an error too: listed by the Editor and the checks before generating, and the step is `error` at run time, naming it.
- **An exploit_runner configuration in place of `criteria`**: `config` names one (a `*.runner.yml`, relative to the test definition), to run checks already set up in the criteria editor:

  ```yaml
  - id: speed_criteria
    exploit:
      config: criteria/speed.runner.yml                 # its sessions name the criteria
      data: ["test_run:telemetry/output/telemetry.csv"]
  ```

  `criteria` or `config`, not both. Its sessions (their `testruns_path`), its dictionaries and its `keys` are used, and its dates (`minDate`, `maxDate`, `shiftDateSec`, `shiftDateRegex`, at the top or in a session). Every session runs on the step's `data`: its own `defaultDataPath` (at the top or in a session) is not used. Keys: its dictionaries, then its `keys`, then the step's keys (the test's, the run's and `with:`), so a key of the test wins over the configuration's. Its title and description are the report's unless the step gives `name` or `description`. The paths it names (`testruns_path`, dictionaries) must be plain and relative to it (no absolute path, no `testrun_path(...)`): the datapack copies the configuration, its dictionaries and the criteria of its sessions, and generating it fails when one is missing or the configuration cannot be read.
- **Binding, known before the run**: `criteria` (and `config`) is never a template, so the tools read it from the pipeline as written. The datapack copies only the criteria its exploit steps name (into `definition/`), and generating it fails when one is missing. The Datapacks tab lists them per step with the data each one reads, and the scenarios of the test definition no step uses ("left out of the datapack"); the criteria editor marks each scenario with the steps that check it.
- **Run**: no `slot`: on the sequencer host, as a separate process (`python -m testsuit.cli.exploit_runner` with tsqd's interpreter, so the criteria plugins installed there are available). One exploit_runner session per criteria entry (or the sessions of its `config`), on every file or folder the data entries match; the scenarios are rendered with the step's keys (`keys.yml`). Its configuration and results stay in the run folder, under `data/_sequencer/exploit/<step>/`, and so in the results datapack.
- **Result**: `succeeded` when every check is met, `failed` when one is not, `error` when they cannot be judged (no data matches, a criteria entry missing, exploit_runner crashed, timeout). The steps that need it run anyway (other criteria, a report), while its result still counts in the run verdict; `continue_on_error: false` makes them skipped instead, and `true` leaves it out of the verdict as for any step. Each check's status is recorded with the step: the Run page shows them next to its log, with a link to the HTML report, and the step's node counts the checks met.
- **Progress**: exploit_runner writes how far it is (`--progress-file`, as on the exploit Run page) in the step's folder, read each second while it runs. The step's card shows the overall bar (the checks done out of all, once counted; the session running in its tooltip), and a click on it shows the bars of the exploit Run page in its details: the whole run, each session (one per criteria entry) and each of its test runs check by check, a test run's name opening its mxp report once written. They stay there once the step ended, with each session's status.
- **Help in the Editor**:
  - the palette offers **check criteria**. Its form picks the scenario folders of the workspace (or, with **Run an
    exploit_runner configuration**, one of its exploit_runner configurations), and proposes as data,
    for each phase, the outputs the lab role of each of its slots foresees, then the slot's whole output folder. Any
    sub-folder, file or pattern (`test_run:logger/output/run_*.csv`) can be typed;
  - its **Keys of the criteria** propose, as `params.<name>`, the keys the chosen criteria read that nothing defines,
    and say which of those given are refused or warned about;
  - for a `do` step, the form shows a **Parameters** field per parameter of the command, with the default of each lab
    component its slot can be bound to (or that it has none). The step's node shows the values
    (`install · profile=fast`), and the role and class forms of the lab editor edit the parameters and their defaults.

**Foreseen outputs of a role** ([SPEC](SPEC.md) section 4.2). A lab role lists, next to the inputs it expects, the outputs its components write in their output folder: a name, a folder (ending with `/`) or a glob pattern, each with what it holds.

```yaml
roles:
  telemetry:
    extends: linux_system
    outputs:
      - {name: telemetry.csv, description: "speed and commands, 20 Hz"}
      - {name: logs/}
      - {name: "trace_*.csv", optional: true, description: "only in debug mode"}
```

The exploit step form proposes them. A mandatory one (the default) is also checked after each `do: collect` on a slot of that role: missing, the collect step fails, naming it, so a lost recording reads as such rather than as a criterion failing; an optional one missing is only noted in the step log. The lab editor edits them in the role form (**Expected outputs**).

The `run: exploit_runner <config>` step of earlier versions still works, but the tools cannot tell which criteria it uses.

**Manual operations** ([SPEC](SPEC.md) section 6.9). A `manual` step is something a person does on the bench, such as plugging a cable, that the run waits for:

```yaml
- id: plug_cable
  needs: [ready]
  manual:
    title: Plug cable A
    text: |
      Plug **cable A** on pin F of {{ slots.dut.name }}.

      ![Pin F](images/pin_f.jpg)
    checks:
      - Cable A plugged on pin F
      - Power LED green
    redo_from: [start]                 # optional: earlier steps the operator may run again from
  timeout: 30m                         # optional: no answer by then is an error
```

- **Text**: Markdown (bold, italic, lists, headings, links, code), with the step's keys. A picture is a web address, or a path relative to the test definition and inside its folder: the datapack carries it (`definition/<path>`), and a missing one stops the generation.
- **Run**: no `slot`: the step waits on the sequencer host.
  - **Where it shows.** The Run page shows a banner and opens a dialog with the text, its pictures and the checks; the
    step's node says it waits. **All runs**, the campaign page and the run's card in the **Queue** flag the run
    (**✋ manual op**); its card and its row blink until the operation is answered. Closed, the dialog stays closed
    until opened again from the banner.
  - **The checks.** The operator ticks each check, or **bypasses** it with a reason (the bench cannot show it, for
    example), and says whether going on without it **makes the run non-conform** (unticked by default: the run stays
    conform). They may comment on any check and on the whole operation; every viewer sees them at once.
  - **The answer**, one of:
    - **Done**, possible once every check is ticked or bypassed (`succeeded`; the bypassed checks and their reasons
      become the step's reason);
    - **Failed**, with the global comment saying why (`failed`, the comment as reason);
    - **Redo from** one of the earlier steps the step lists in `redo_from`: that step and every step after it run again
      (the bench is not right: power it again, restart the counter...), then the operation is asked again, the global
      comment kept as the reason ([operator controls](#104-operator-controls)). Each `redo_from` must be a step this one
      needs, directly or not, in its phase or sub-pipeline.
  - **Records.** Who did what, and when, is kept with each check and in the step log. The campaign page and report list
    the bypassed checks of each run.
- **Without the UI**: `tsq manual <run>` shows the operation, `--tick N` ticks a check, `--bypass N "<reason>"` bypasses one (`--nonconform`: the run is then non-conform), `--done [--comment "<text>"]`, `--fail "<why>"` or `--redo-from <step>` answers (`POST /runs/{id}/manual/{step}`).
- `retries` asks again after a failed answer. A run of `tsq run --local` runs in another process: tsqd cannot answer it.
- **Editor**: the palette offers **manual operation**; its form edits the title, the text (with a preview), the checks, one per line, and the steps it may be redone from.

`wait_for` covers ready checks done from outside: `state` (section 7.5), `tcp`, `http` (a request and its `expect`, section 7.4), `file`, `log` (regex), `cmd` (exit 0), each with `timeout` and `interval`.

`inputs` copies files inside the run folder, from `<phase>:<slot or *>/output/...` to `<slot>/input/...`, before the phase starts. Nothing is copied from host to host.

Validation (Pydantic) rejects cycles, unknown ids and steps on slots outside the phase, at submission time (`tsq validate` before that).

Templates in commands are rendered with Jinja2, the same environment as the datapack tool, in two layers:
- the datapack's frozen keys from `context.yml`;
- run-time keys: `run.*`, `phase.id`, `slot.*`, `slots.<id>.*`, `component.*` (the lab component bound to the slot), `stage_slots.<id>.stage`, `stage.*`, `lab.*`, `remote_root`: section 8.5 lists them all.

### 8.4 Sub-pipelines

A pipeline can be built from **sub-pipelines**: named groups of steps, declared once under `pipeline.subpipelines` and used as a single step with `uses`. The pipeline of section 8.3 becomes:

```yaml
pipeline:
  subpipelines:
    bring_up:                              # deploy, start everything, controller last
      steps:
        - {id: deploy, for_each: slots, do: deploy}
        - {id: flash_controller, slot: controller, do: install, needs: [deploy]}
        - {id: start_sims, for_each: [actuator, sensor], do: start, needs: [deploy]}
        - {id: sims_ready, for_each: [actuator, sensor], do: ready, needs: [start_sims]}
        - {id: start_logger, slot: logger, do: start, needs: [deploy]}
        - {id: logger_ready, slot: logger, do: ready, needs: [start_logger]}
        - {id: start_acq, slot: acquisition, do: start, needs: [deploy, sims_ready]}
        - {id: acq_ready, slot: acquisition, do: ready, needs: [start_acq]}
        - {id: start_controller, slot: controller, do: start, needs: [flash_controller, sims_ready, logger_ready, acq_ready]}
        - {id: controller_running, wait_for: {state: running, slot: controller, timeout: 20s}, needs: [start_controller]}
    shut_down:                             # controller first, then the others given as a parameter
      params: {others: [acquisition, logger, actuator, sensor]}
      steps:
        - {id: stop_controller, slot: controller, do: stop}
        - {id: stop_others, for_each: "{{ params.others }}", do: stop, needs: [stop_controller]}

  phases:
    - id: test_run
      stage_slots: [bench]
      slots: [actuator, sensor]
      steps:
        - {id: up, uses: bring_up}
        - {id: run, delay: "{{ scenario.duration_s }}s", needs: [up]}
        - {id: down, uses: shut_down, needs: [run]}
      finally:
        - {id: kill_leftovers, for_each: slots, do: kill, if: "not succeeded('down')"}
        - {id: collect, for_each: slots, do: collect}
```

- A `uses` step stands for the whole group. Its `needs` apply to the group's first steps, and a step that needs it waits for all the group's steps. Its verdict is the worst of its steps' verdicts.
- Inside a group, steps keep their own `needs`, so a sub-pipeline has its own parallelism and rendez-vous points.
- Step ids are namespaced in logs, status and the UI (`up.start_logger`), so the same sub-pipeline can be used several times.
- `params` declares parameters with their defaults, given by `with:` on the `uses` step and read as `params.*` in the group.
- A sub-pipeline can use other sub-pipelines. Cycles and unknown names are rejected at validation, and `tsq validate` can print the pipeline flattened.
- Sub-pipelines shared by several test definitions can live in YAML files listed in `pipeline.include`, relative to the
  test definition.
  - The datapack tool copies them into the datapack's `definition/` folder, so the datapack stays self-sufficient.
  - Sub-pipelines defined in a test definition's own `pipeline.subpipelines` are private to it.
  - In the editor, the step palette lists the sub-pipelines on one line per origin: this file, then each shared file
    (marked "not included" when this test definition does not include it yet). Using one from a file not included yet
    adds that file to `pipeline.include`.

### 8.5 Keys overview

Every template (`{{ ... }}`) sees keys that depend on where it is rendered. Datapack names (`slot`, `stage_slot`) and lab names (`component`, `stage`) never mix: a key named after a datapack thing gives the datapack's view, a key named after a lab thing gives the lab's.

| Key | Generation (datapack tool) | Pipeline steps, and the commands they run | Lab only (status probe, self-test, commands by hand) |
|---|---|---|---|
| dictionary keys, `<dataset>.{path, version}` | yes | yes (frozen in `context.yml`) | no |
| `testdef.*`, `setup.*`, `datapack.*` | yes | yes (frozen) | no |
| `slot.{id, name, slot_class, configuration, input_dir}` | the slot being generated | | no |
| `slots.<id>.{id, input_dir}`, `read_input('<id>/<file>')` | the slots it `needs` | | no |
| `slot.{id, name, slot_class, role, stage_slot, component, input_dir, output_dir, remote_root}` | | the step's slot; `slot.component` is the id of the lab component bound to it | no |
| `slots.<id>.*` | | the same keys, for any slot of the run (`slots.controller.component`) | no |
| `stage_slots.<id>.stage` | | the lab stage a stage slot is bound to | no |
| `component.{id, host, label, role, extends, stage, vars, input_dir, output_dir, remote_root, state}` | | the lab component bound to the step's slot: `id` is its inventory name, `stage` its lab stage, `slot` the slot it is bound to | the component itself |
| `remote_root` | | the lab component's remote root | the component's |
| `stage.{id, type, vars, components.<host>, roles.<role>}` | | the lab stage of the step's lab component | the component's lab stage |
| `lab.components.<host>`, `lab.stages.<stage>` | | yes | yes |
| `via.{id, host, vars}` | | | in a probe or command with `via`: the component it runs on |
| `run.{id, dir, priority}`, `phase.id` | | yes | no |
| `params.<name>` | | in a sub-pipeline: its parameters; in a lab command: its own parameters only (defaults of the class, `with:` of the step); in exploit criteria: those of the sub-pipeline and the step's `with:` | in a command run by hand: the defaults of its parameters |
| `succeeded('<step>')`, `failed`, `errored`, `skipped`, `verdict` | | in `if:` | no |

`input_dir` and `output_dir` are the same in `slot` and `component`: `<remote_root>/<slot>/input` and `/output` on the lab component (under `<remote_root>/.tsq/<run>/` for a shared or unlocked component). A step with no slot (a `run` or `python` on the sequencer host) has no `slot`, `component` or `stage` key. The Editor completes these keys after `{{` in every field rendered with them, with this help.

**Examples.**
- The address of the host a step runs on: `{{ component.host }}` (its own slot's lab component).
- The address of the host bound to another slot, `my_slot`: `{{ lab.components[slots.my_slot.component].host }}`. `slots.my_slot.component` is the id of the lab component the run bound to that slot, and `lab.components.<id>` gives its `host`, `role`, `label` and `vars` (`{{ lab.components[slots.my_slot.component].vars.port }}`). In a sub-pipeline step or an `env`, the same: `env: {PEER: "{{ lab.components[slots.my_slot.component].host }}"}`.
- A component of the step's stage by its role, without naming a slot: `{{ stage.roles.stage_server.host }}`.
- A value that only depends on the datapack (a timeout of a dictionary): `{{ power.switchoff_timeout_s }}`, the same in templates and commands.

These host addresses are run-time keys: an input template cannot read them (it is rendered at generation, before the run binds the slots). A file that needs one gets it from a step at run time, for example `sed -i "s/@PEER@/{{ lab.components[slots.my_slot.component].host }}/" {{ component.input_dir }}/app.conf` after the deploy.

To try an expression before writing it, open **Keys…** on a slot of the Datapacks page and press **Evaluate** beside its text field: the text is then a key expression (with or without its `{{ }}`), evaluated on Enter on the keys shown (*Config and runtime*: at generation; *Runtime-only*: in the commands, on the lab component the slot would be bound to now), with its value or the error a template would give. Without Evaluate, the text filters the keys by name and value.

**Keys checked before generating.** Before a datapack is generated, the Datapacks page checks the keys the steps will
read.

- For each step, on the lab component its slot would be bound to, the templates of its command (the lab's `do:`
  command, or its own `run:`, `env`, `wait_for`, `http`, `python`...) are read against the keys of the table above.
- A key that no dictionary nor run-time key defines is listed: the step would fail on it.
  (`keys: phase 'test_run', step 'start': command 'start' of slot 'dut' (dut_1) reads 'component.vars.port', ...`)
- A key given a `default` (`{{ component.vars.args | default('') }}`) or tested with `is defined` is not listed.
- The pipeline editor's expanded view lists the same keys.
- In the Generate dialog, the keys set by hand count as defined (they are frozen in `context.yml` with the others).
  The undefined keys of the commands are proposed there to be set by hand, like those of the templates. Not the keys
  of the run (`component.*`, `slot.*`...), which the run gives and a key set by hand cannot replace.

The same checks warn about inputs that never reach their component: a slot the pipeline acts on whose configuration generates input files, while no step deploys them on it (`do: deploy`, a command implemented as the built-in `deploy`, or a `push`), is listed (`inputs: slot 'analysis': 3 input(s) generated for it, but no step deploys them ...`). The files are still in the datapack, but the lab component does not get them.

**The keys explorer of a slot.** The **Keys…** button of each slot of the Datapacks page (logical configuration) opens
it, before any datapack is generated. It has two tabs:

- **Config and runtime**: the dictionary and built-in keys that its template files and its commands share (with the
  generation-only `slot.*`, `slots.<id>.*` and `read_input()` of templates);
- **Runtime-only**: the keys only its commands have, on the lab component the slot would be bound to now
  (`component.vars.*`, `stage.*`, `lab.*`, `run.*`, `slot.*` in its run-time form...).

In both:

- the keys show as trees to browse and filter, each copied as `{{ key }}` with a click;
- each value says where it is set (a dictionary file, built in, the lab inventory: groups, stage or host) and, when it
  overrides one set at a lower level, that value and where it was set;
- they are computed only when it is opened; values only a run knows (its id, folders) are shown as `<...>`.

An input template is rendered at generation, before any run binds its slots to the lab, so a run-time key there (`component.*`, `stage_slots.*`, `stage.*`, `lab.*`) is an error that says so, with the way out: `slot.*` in the template, or the value passed from a pipeline step (its `env` or command). The Editor's template preview shows the same message, and completes only the generation keys in a template.

## 9. Queue, scheduling and locking

**Priority.** Each run has a priority, an integer from 0 to 100 (default 50), given at submission (`tsq submit --priority 80`) and changeable while queued (`tsq priority <run> 90`). The queue is ordered by priority, then by submission time. Optional aging (`priority_aging: +1 per 30 min`, off by default) keeps low-priority runs from waiting forever.

**Scheduling.** Whenever resources are released, a run is queued, or a component recovers, the scheduler walks the queue in order. For each run it tries to bind the stage slots and ad hoc slots of its first phase to free lab stages and components (section 8.1). A resource is free when it is not `broken`, `offline` or in maintenance, and each of its components is free for its lock mode:
- an `exclusive` component is free when no other run holds it;
- a `shared` component is free unless another run holds it exclusively.

A stage in maintenance or on hold is not used. A stage some of whose components are in maintenance, on hold, `broken` or `offline` is still used when its other components can take the slots of the stage slot: those components are left out of the run (`left_out` in its binding), neither locked, nor self-tested, nor given a slot, so they stay free for their maintenance or holder.

A lower-priority run may start while a higher-priority one waits, but only on resources the waiting run cannot use (backfilling), so priority is respected without leaving the lab idle. Among several free candidates, the stage used last by the same test definition is preferred, then the least used one.

**Concurrency.** Runs that bind to different stages and ad hoc components run at the same time. In the example inventory, a `bench` datapack runs on `bench_1` and holds the two simulations of `lab_srv`. A second one can only bind `bench_2` once simulations are free too: with a second pair (two more ad hoc components with the same roles), both run together, sharing `lab_switch`, while a third one waits for a stage.

**Locking.**
- The granularity is the **stage** for components that belong to a stage, and the **component** for ad hoc components.
- Everything a run needs for a phase is locked in **one database transaction**, all or nothing, so there are no partial holds and no deadlocks.
- A component shared by two stages of the same run is locked once. A component shared with a stage held by another run makes this run wait, unless the component is `shared`.
- Locks are recorded per run, stage and ad hoc component, with who holds them and since when.

**Per phase.** At the end of a phase, the resources the next phase doesn't use are released, and those it does use stay held. Optionally, a run can pre-reserve the resources of all its phases at activation (`reserve: all`), so it isn't stuck between phases.

**A phase that cannot start.** Before a later phase, the run binds and locks what the phase adds. While that is not possible, the run keeps what it holds and waits:
- **for resources**, checked again every 2 s: the phase starts as soon as they are free;
- **after a failed self-test** of what the phase adds (when `selftest.before_each_run`): what failed is given back (marked `broken` or `offline`, section 7.6), and the phase checks again 60 s later: with another stage or component when one is free, else once what failed passes a self-test (by itself when it turns idle again, or with Retry now). After `selftest.max_attempts` failures, the phase does not start and the run ends with the verdict `error`.

The Run page says which phase waits, since when, why (one line per missing resource or failed check), and when it is checked again. **Retry now** (`POST /runs/<id>/retry`) checks at once: it tests again what failed its self-test, or walks the queue again for a run that has not started yet.

**Visibility.**
- `tsq queue` shows each waiting run with its priority and what it waits for (no free `bench` stage: `bench_1` held by run A, `bench_2` broken).
- `tsq stages` and `tsq components` show stages and components with their monitored state, lock state and holder.

## 10. Running a datapack

1. **Submit**: `tsq submit pack.zip [--priority N]`, or a datapack posted through the REST API (UI, CI).
   - Intake verifies the BagIt checksums (`datapack --verify`) and unzips into `runs/<run_id>/`.
   - It reads the pipeline, commands, resources needed and `context.yml` from the zip only.
   - It validates them against the lab inventory: stage types, roles, slot classes, commands.
   - The run state is `queued`.
2. **Activate**: binding and locking (section 9), a check that `storage.min_free_space` is available, then the platform self-test of every locked component (section 7.6). The run state goes `waiting_resources → reserved → selftest → running`. A self-test that fails here puts the run back at the head of the queue, until `selftest.max_attempts`.
3. **Phases**:
   - Before a phase, the kernel copies its `inputs` and binds and locks its resources if they aren't held yet.
   - The engine builds the step DAG and starts every step whose `needs` are met, as asyncio tasks, one command at a time per component unless `detach`.
   - Each step's output (stdout and stderr together, as it comes) goes to `runs/<id>/logs/<phase>/<step>[<component>].log` and to the event bus: the Run page shows it live under the step, and the **Files** tab lists it under `logs/`. At the end of the run the log of a step run on a slot moves to `data/<slot>/output/steps/<index>_<step>.log`, numbered in execution order on that slot, its place in `logs/` a symbolic link to it, so both the pipeline's view and the component's view of the logs stay (section 10.1).
   - What the sequencer does with the run goes to `runs/<id>/logs/sequencer.log`, written as it goes: the run's states (queued, waiting for lab resources, running...), each phase started, waiting or ended, each step's state with its slot, reason and via, and the sequencer's warnings and errors about the run (tracebacks included). A run that seems stuck says there where it is, without the tsqd log.
4. **Finally**: the `finally` steps of each phase always run, with their own timeout. The phase's resources are released afterwards, unless the next phase uses them.
5. **Verdict**, one of three, computed from the steps (those with `continue_on_error` excepted):
   - `succeeded`: every step gave its expected result;
   - `failed`: at least one step ran but did not give its expected result, typically an unexpected exit status, and no step is in `error`;
   - `error`: at least one step crashed or could not complete (section 8.3), or the run was cancelled or killed. The test outcome is then unknown, not negative.

   The status of each phase and step is kept.
6. **Results**: the run folder becomes the results datapack (section 10.1), whose baseline gets the `run` part (section 5.3). The run record stays in the database as history.

State machines:
- run: `queued → waiting_resources → reserved → selftest → running → cleaning → done`, or `cancelled` while still queued; a done run carries its verdict, and an aborted run (`tsq cancel`, `tsq kill`) gets the verdict `error`;
- step: `pending → ready → running → succeeded | failed | error | skipped`, with the reason of an `error` kept (crash, timeout, killed, transport).

### 10.1 Results: retrieved data in the datapack

Everything retrieved from the components becomes part of the datapack contents. The **results datapack** is the run folder, packed with the same layout as the datapack it came from:
- `data/<slot>/input/`: the inputs, unchanged;
- `data/<slot>/input_modified/`: the inputs a collect found modified or added on the component (see **Inputs checked at collect** below), the run then non-conform;
- `data/<slot>/output/`: everything `collect` retrieved, whatever its size or format (logs, CSV, binary records, pcap
  files...), and the step logs of that slot, so a component's outputs and what its commands printed travel together.
  - `steps/<index>_<step>.log` is the log of each step run on that slot (its stdout and stderr, with the sequencer's
    `[tsq ...]` lines), moved there at the end of the run.
  - `logs/<phase>/<step>[<slot>].log` becomes a symbolic link to it. Where links cannot be made (as on Windows without
    the right), it is a copy; the results zip holds the content under both paths, and a run folder unpacked again from
    it has two copies.
  - `<index>` numbers the steps of the slot from 1 in execution order (by start time, then in the order they were
    reached), zero-padded to 3 digits (more for a slot of over 999 steps). So the names sort as the steps ran, loop
    iterations, included steps and `finally` steps among them.
  - `<index>_<phase>.<step>.log` is used when the same step id ran on the slot in several phases.
  - A file of that name already collected under `steps/` is left in place, that log staying in `logs/` only.
  - Runs stored before this layout keep their `step_<step>.log` files directly in `output/`, and are browsed as they
    are.
  - The steps of no slot, such as an exploit step without one, stay in `logs/` only.
  - Written after the last step, it is not there for the phase inputs, exploit steps or `collect` filters of the run
    itself;
- `logs/`: the log of every step, and `logs/sequencer.log`, what the sequencer did with the run;
- `selftest.yml`, `run.yml` (states, verdict, step statuses) and the completed `baseline.yml`.

The BagIt manifests are recomputed over all of it, so `datapack --verify` checks the outputs too. It is written to `storage.results` as `<run>/<datapack>_results.zip`, with the `_NONCONFORM` suffix when flagged (section 5.3); the run folder keeps the same datapack submitted several times apart.

Large raw data, such as pcap captures of a long run, is handled without loading it in memory:
- **Transfer**: `collect` streams files over SFTP, computes their SHA-256 on the fly, and resumes an interrupted
  transfer.
  - Each lab component can restrict what it collects (`collect: {include, exclude, max_size}`), for example to leave
    scratch files on the target.
  - While it runs, the step tells its progress: the total size is listed first, then a line in its log at each tenth
    (`received 120.0 MiB of 480.0 MiB (25%), 31.2 MiB/s`), and a progress bar on the running step in the Run page, on
    its card and above its log. `pull` does the same.
  - A transport of a plugin whose `get` takes no `progress` copies without.
- **What was moved, slot by slot**: once a built-in `deploy` or `collect` is done, the Run page lists the files it
  deployed or collected for each slot of the step, with their size, in the details of the step (pipeline view and Steps
  tab).
  - One section per slot (the one picked open), each with the slot's file count and total size and where they went
    (`data/<slot>/input` to `<host>:<remote_root>/<slot>/input`, or back to `data/<slot>/output`).
  - Each file opens in the **Files** tab.
  - A collect lists what it kept after the component's `include` and `exclude`.
  - Up to 500 files are listed per slot, the rest counted.
  - The step records it in `run.yml` as `files` (`action`, `dir`, `remote`, `count`, `bytes`, `list` of
    `{path, size, sha256}`, `more`).
- **Inputs checked at collect**: a built-in `collect` on a slot whose inputs the run deployed also reads the slot's
  input folder back from the component, and compares each file (size and SHA-256) with the one deployed.
  - A file modified, added or removed there makes the run **non-conform**: a line in its non-conformities, the
    `_NONCONFORM` results zip. Each change is named in the collect's log.
  - The original stays in `data/<slot>/input/`, and the collected version of a modified or added file is kept in
    `data/<slot>/input_modified/`, so both travel in the results.
  - The Run page then shows a banner, the collect step lists the changed inputs with their size before and after, and
    the **Files** tab lists them above the tree and marks them in it.
  - Opening one shows both sizes and checksums and, for a text file (a CSV included), a diff of the whole contents of
    both versions, then its table or quick plot as usual. A binary file shows its sizes and checksums.
  - The collect records it in its `files` as `inputs` (`checked`, `conform`, `dir`, `modified_dir`, `remote`, `count`,
    `changed`, `list` of `{path, state, size, sha256, collected_size, collected_sha256}`, `more`).
  - The run record and `run.yml` record it as `inputs` (`conform`: true, false, or null when no slot was checked;
    `checked`: the slots; `modified`: `{slot, path, state, size, sha256, collected_size, collected_sha256,
    collected_path}`), for reports and tools.
  - A component with very large inputs can turn it off with `collect: {check_inputs: false}` (or the host's
    `tsq_collect`).
- **Packing**: zip64, so files and archives over 4 GB work. Files over `storage.large_files.threshold`, and formats that are already compressed (`.gz`, `.zst`, `.pcapng.gz`...), are stored without compression, which keeps packing fast and lets the UI read them from the zip directly.
- **External mode**: with `large_files.mode: external`, files over the threshold stay next to the zip, in `<datapack>_results.data/`, and the zip lists them in BagIt's `fetch.txt` with their size and checksum. The bag stays complete and verifiable, without one huge archive to copy around.
- **Limits**: a run is not activated when less than `storage.min_free_space` is free, and collected outputs over `storage.max_run_output` end the run in `error`, after `finally`. Both are shown in the UI before they bite.

During the run, the outputs are already in the run folder as they are collected, and can be browsed from the CLI (`tsq files <run>`) and the UI (section 13.1).

**After the run**, the run folder is kept `storage.retention.runs` (30 days by default), then removed; the results zip
stays.

- Browsing the files of a run whose folder is gone (the **Files** tab of the Run page, `tsq files <run>`) unpacks the zip
  back into the run folder. It is then kept another `retention.runs` from that moment: the viewers, the plots and the
  exploit runs on its data work as before.
- With `large_files.mode: external`, the files the zip leaves out are linked from `<datapack>_results.data/` (a hard
  link, no copy, on the same file system), and marked **🔗 external** in the file tree.
- A zip is not unpacked when it would leave less than `storage.min_free_space` free: its files are then read from the
  zip itself.
- The **Results zip** button downloads the zip; `tsq files <run> --results` reads it.

### 10.2 Campaigns

A **campaign** runs a list of test definitions together: the datapack of each one, built with the same dataset versions, queued at once under one **campaign run**, and summed up in one report. The campaign file (`<name>.campaign.yml`, in the tests repository) gives its test definitions (each with an optional setup configuration and priority), a default priority, the **routing tags** its runs need, and the version of every dataset its test definitions import ([datapack README](../datatools/datapack/README.md#campaigns)).

1. **Generate**: `datapack <file>.campaign.yml` builds one folder with every datapack and a `campaign.yml` manifest, or nothing when one fails. Every dataset its test definitions import must be listed in the campaign, which replaces the version each test definition writes. The datapacks record that version as pinned by the campaign, and the campaign file as a source, so they stay conform when the file is on a clean tag and each version is a tag of its source.
2. **Submit**: `tsq submit-campaign <folder> [--priority N] [--wait]` (`POST /campaigns`). Every datapack is checked as `tsq submit` would check it, with the routing tags, and they are all queued, or none is when one is refused. They get a campaign run id (`c<date>-<time>-<hex>`), their own run ids, and the priority of the campaign or of their test definition. The campaign's expected baseline, if any, replaces the test definitions' own.
3. **Routing**: the campaign's `stage_tags` are added to the tags of every stage slot (or of the stage slots of a given stage type), and its `component_tags` to the slots of each role named. Binding (section 9) then picks only resources carrying all of them. A stage's or component's id is one of its tags, so `stage_tags: [bench_2]` runs everything on `bench_2`. The tags are recorded in the run record, `run.yml` and the `run` part of the results baseline (`routing`). The datapacks themselves are unchanged: the same datapack can be routed elsewhere.
4. **Runs**: each run goes through the queue as any other: priorities, backfilling and locking are unchanged, and runs of a campaign may run in parallel on different resources. Cancel, kill and repost act on one run; `tsq campaign <id> --cancel` (`POST /campaigns/{id}/cancel|kill`) on every run of the campaign that has not ended.
5. **Verdict and report**: the campaign run is `queued` while none of its runs has started, `running` while one has not ended, then `done` with the worst verdict of its runs (`error` > `failed` > `succeeded`; a cancelled run counts as `error`). Its report is then written to `storage.results/campaigns/<id>/report.html`. A reposted run reopens its campaign run, whose report is written again when it ends.
6. **Run a datapack again**: when a run of the campaign went wrong for a reason outside the test (a bench not set up
   right, a cable missing).
   - **Run again** on its row of the campaign page or on its Run page (`tsq rerun <run>`, `POST /runs/{id}/rerun`)
     queues a new run of the same datapack zip, unchanged: same routing, priority and expected baseline.
   - It takes the place of the ended run in the campaign, which keeps that one as an earlier attempt. The campaign's
     state, verdict and counts are those of each datapack's last attempt, and its page and report list the earlier
     attempts with their verdicts and links.
   - Only the last attempt, once ended, can run again.
   - Changing the datapack before running it again is not supported yet.
   - A run outside a campaign is posted again with **Re-post** instead, which replaces it.

The **report** gives, for each run:

- its test definition, verdict, duration, and the stage or components it ran on;
- the checks of its exploit steps (met out of total, and those not met);
- its first failed step, with its reason, and its non-conformities;
- links further: the Run page, the log of the failed step, each exploit report, and the results zip.

It also gives the campaign's git state, conformity, dataset versions and tags.

- The UI shows it as a page (`#/campaigns/<id>`), and `GET /campaigns/{id}/report` serves it as a self-contained HTML
  page (`?download=true`: as a file).
- Verdicts and counts are those of the runs as reviewed (section 10.5), with a DRAFT banner while a review is open.
- The **Export** button gives the synthetic report or the complete one.

### 10.3 Requirements coverage

Tests can say which **requirements** they verify, and `reqs` shows how well a set of tests or a campaign covers them ([SPEC §5.5](SPEC.md#55-requirements-coverage)). The requirements stay in their own tool (Polarion, DOORS, Jama, a wiki...): a plugin gives access to it through a small read-only API. Three backends are built in: `yaml` reads a YAML file of the tests repository, `reqif` a ReqIF export (`.reqif`, or `.reqifz`) of any requirements tool kept in it, and `rest` any tool with a JSON REST API, its fields picked with jq expressions.

```yaml
# requirements.yml, at the root of the tests repository: the requirements themselves (one source, 'reqs')...
label: Train requirements                        # OPTIONAL the name shown for them (with sources: each its own label)
nodes: {SYS: System, SYS/BRAKE: Braking}        # OPTIONAL labels of the tree
requirements:
  REQ-12:
    path: SYS/BRAKE
    title: Stopping distance
    description: The train stops within 30 m from 10 m/s.
    rationale: Safety margin of the track.
    tags: [critical]
    status: approved                             # deleted or rejected: linking it is a problem

# ...or where they come from, when there are several sources or a plugin's backend
default: reqs
sources:
  reqs: {backend: yaml, options: {file: reqs/requirements.yml, url: "https://wiki/reqs#{id}"}}
  sys: {backend: reqif, options: {file: reqs/system.reqifz, url: "https://doors.example/rm/{id}"}}
  jama: {backend: jama, options: {url: https://jama.example/rest}, credentials: {token: env:JAMA_TOKEN}}
```

**REST** (`backend: rest`): any tool with a JSON REST API, configured in the sources file alone. Its options give:

- the base URL;
- the authentication, with the names of the credentials: `auth: {bearer: token}`, `{basic: [user, password]}`,
  `{header: {X-Api-Key: token}}` or `{query: {api_key: token}}`;
- how to list every requirement: `list: {url, items, next}`.
  - `items` is a [jq](https://jqlang.org/manual/) expression giving the requirements of an answer.
  - Pagination with `next` (jq giving the next page's URL), or `{{ page }}` / `{{ offset }}` in the URL.
- optionally, how to get some by id: `get: {url, items}`, with `{{ ids }}` or `{{ id }}` in the URL;
- a jq expression per field of a requirement:

```yaml
sources:
  alm:
    backend: rest
    credentials: {token: env:ALM_TOKEN}
    options:
      base: https://alm.example/api/v2
      auth: {bearer: token}
      list: {url: "/projects/12/items?type=requirement&page={{ page }}", items: ".data[]"}
      get: {url: "/items?ids={{ ids }}", items: ".data[]"}
      fields:
        id: .fields.documentKey
        title: .fields.name
        description: .fields.description
        path: '[.location.folder[]?.name] | join("/")'      # the tree: the paths of the requirements
        status: .fields.status.name
        tags: '[.tags[]?.name]'
        version: .version                                     # default: a hash of the content
      url: https://alm.example/items/{{ id }}
```

A long jq expression can be written over several lines (a YAML `|` block, such as a `def` before the expression). In the Editor's form, the jq fields start as one line and grow with what is typed, Enter adding a line; the URL fields grow too, wrapping a long URL (without line breaks). The form writes a value of several lines back as a `|` block.

**Variables** (`vars`, on any source): `{{ name }}` in its options, `$name` in the rest backend's jq expressions.

- A value can be a Jinja2 expression of the datapack keys, so `datapack --set` and campaign keys set it.
- Give a fallback for where there are none, with Jinja2's `default` filter: `{{ sut.branch | default('main') }}` (the
  Editor's coverage view, `reqs`).
- A **mandatory** variable must have a value, and is the context of the requirements: shown in the coverage matrices
  and reports (`alm: branch=main, version=3.2`), and recorded in the datapack with every variable as resolved. Give one
  to a branch or a version, when the tool has them.

**Dynamic tags** (`dynamic_tags`, on a source or a class): tags given to the requirements whose title, description,
rationale or comments hold one of their words or phrases (`Maturity Warning: [TBC, TBD, to be defined, to be completed]`).

- **Matching** is on whole words and case independent. A space in a phrase matches any white space, and HTML tags are
  ignored.
- **Regular expressions**: a word written `/.../` is one (Python `re` syntax), searched anywhere in the texts (no
  whole-word rule: add `\b` where needed), case independent: `Draft: ["/TBD_\\w+/"]` finds `TBD_Blablabla`. In the
  list form, write regular expressions holding a comma as list items, not in a comma-separated string.
- **When**: they are found when the requirements are read. With a rest source, texts read by a details call only where
  a requirement is read in full (generation, a requirement opened).
- They are not part of a requirement's version, so a rule changed marks nothing "changed since".
- **Where they show**: the Requirements view, with ⚑ (it can show only the requirements with one); the coverage reports
  (CSV: a last column); the datapack records them with the requirements.
- **Colors**: `Open question: {words: [TBC, open point], color: "#c0392b"}` (`#rgb` or `#rrggbb`), used by the
  Requirements view and the HTML report.

**Servers down**: when a requirements server cannot be reached (refused, timed out, 502/503/504):

- tsq waits for it once, then does not call it again for 30 s (doubling up to 5 min), so pages and reports stay fast;
- the requirements a server answered are kept on the machine (`~/.cache/testsuit`, or `$TSQ_CACHE`). A datapack
  generated while it is down uses them, each marked `stale` with the time it was read, and warns. Only a requirement
  never read before fails the generation;
- the same goes for issue servers: the Issues subtab shows the list last read and says since when, and the run pages
  show bound issues as last seen.

**In the Editor:**

- Source and class panels start folded, showing their backend or class, label and values. A click, a Test or a link to
  one opens it; past 6 sources, a filter box finds them.
- In its matrix, a path of more than 5 requirements starts folded (a click on the path unfolds it), unless a search or
  a tag filter is on.
- Its **↻ Refresh** button reads the sources again at once, the rest sources without their cache (`cache:` of a step or
  of the details), even for answers still within their time.
- While the requirements are read, the Requirements view shows the progress (the sources read, the calls to their
  servers), and a datapack generation logs it (`[REQS]` lines, the calls at most every 2 s).
- The Requirements view has a quick search (id, title, texts, path, tags: every word must match), a Tags column, and a
  tree folded at first ("unfold all" opens it).

**Classes** (`classes`): a source written once and used by several sources, such as the same requirements tool for
different subsystems.

- A class has a backend, options, credentials and a label, like a source, plus **class variables** (`vars`, each
  `{mandatory, value: a default, help}`) that each source of the class gives a value to.
- `{{ name }}` uses them in the options and credentials (`credentials: {token: "env:ALM_TOKEN_{{ subsystem }}"}`), and
  `$name` in jq.
- A source of a class sets only its `label` and those values (`brakes: {class: alm, vars: {subsystem: BRAKE}}`).
  Nothing else of the class can be overridden.
- The Editor's **Detach** turns such a source into a source of its own: a full copy of the class that no longer follows
  it.
- The reverse, **Make a class…** on a source, moves its backend, options, credentials and label to a new class (its
  variables become the class variables), and leaves the source as a source of that class with the same values.
- In the Editor, a source picks a class in its Backend list (`class:alm`).
- A test of a class asks for test values of its variables each time; they are remembered in the browser, and never
  written in the file.
- The datapack records the class each source used and its version (a hash of the class).

**Steps** (rest backend): calls made before the others, each extracting variables with jq for the next ones; a variable gives one value at most (several: an error), none gives it empty, or an error when it is mandatory (a fallback: jq's `//`, `.id // 0`). `cache` keeps an answer that long (a call that takes long, such as the whole system):

```yaml
sources:
  alm:
    backend: rest
    vars:
      branch: {value: "{{ sut.branch | default('main') }}", mandatory: true}
      subsystem: Power unit
    options:
      steps:
        - url: /systems?branch={{ branch }}
          cache: 1h
          extract:
            subsystem_id: {jq: '.items[] | select(.name == $subsystem) | .id', mandatory: true}
      list: {url: "/subsystems/{{ subsystem_id }}/items?page={{ page }}", items: ".data[]"}
```

In URLs, values are URL-encoded; in a body, a string made of one `{{ name }}` keeps the value's type. `{id}`, `{ids}`, `{page}` and `{offset}` (one brace) still work.

**Details calls** (rest backend): when the list gives only part of a requirement, `details` makes calls per
requirement, each adding fields with jq on its answer (a later call wins; `id`, `path` and `version` come from the list
only).

- **When**: only for the requirements needed in full: those test definitions link, at datapack generation (so the
  snapshot has their whole text), and one opened in the Requirements tab. Never to list the requirements, build the
  tree or compute the coverage, whose cost stays one list.
- `item_vars` takes variables from each list item for their URLs (an internal id the API wants, when the displayed one
  is `id`).
- `cache` keeps each answer that long. A requirement whose version changed is read again, so give the list a
  modification field (`version: .updated`) when the tool has one.
- At most 8 calls at once; a 404 leaves that call's fields out:

```yaml
    options:
      list: {url: "items?project=12&page={{ page }}", items: ".data[]"}
      fields: {id: .key, title: .name, path: .folder, version: .updated}
      item_vars: {item_id: .id}
      details:
        - url: "items/{{ item_id }}"
          fields: {description: .data.text, rationale: .data.custom.rationale}
          cache: 1d
        - url: "items/{{ item_id }}/comments"
          fields: {comments: '[.data[].body] | join("\n\n")'}
          cache: 1h
```

**In the Editor's form**, **Fields** is one table: each field with where it is read (the list item, or a details call)
and its jq expression.

- `id`, `title` and `path` are always there (`id`, `path` and `version` from the list only); the other fields when
  given; **Add a field…** for more.
- A details call no field is read from is not made.
- **Test on a requirement…**, above the table, runs the steps and reads the whole list, then proposes its requirements.
  For the one picked, it shows each field's value (or its jq error) under its expression, from the list item or its
  details call, with the variables (the steps' included), the item variables, the list item itself, and every call
  made, steps first.
- When a version comes from no field, it is a hash of the list's fields, so a requirement compares the same with or
  without its details. A change of a detail alone then shows only with a modification field.

Credentials are never written in the sources file: each is `env:<VARIABLE>`, an environment variable, or `file:<path>`, the content of a file (trailing white space dropped; a relative path is relative to the sources file, so keep such files out of the repository), the way Docker and Kubernetes give secrets (`file:/run/secrets/alm_token`).

**Test connection**, on each source of the Editor's form, reads it as datapack generation does (with the credentials of the sequencer host's environment), as it is in the form (saved or not), and shows how many requirements and nodes it found, the variables as resolved (steps included) and the first requirements, or the error.

**To debug a rest source**, each call to the server is listed under the result.

- Each shows the call (`step 2`, `list, page 3`, `get`), its status, its method and its full URL as sent (variables
  substituted, the query parameters of `auth` added).
- On demand: its request headers and body, and the answer (indented JSON, its first 16,000 characters), with what a
  step extracted, or how many items a page held and its next page's URL.
- Credentials are masked (`***`) everywhere: in the URL, the headers (`Authorization: Bearer ***`), the answer and the
  errors.
- The failing call is opened.

The test buttons (they call the server: a step's `cache` is not used):

- **Test this step…**, on each step, runs that step (and the earlier ones, whose variables it reads), and shows its
  call, its answer and the variables it extracted, or why it extracted none or several.
- **Test the first page…**, on the list call, runs the steps then the first page of the list. It shows how many items
  it held, the requirements their fields give, and the first item as the field expressions read it.
- **Test on the first requirement…**, on each details call, runs the list's first page, then that call for its first
  requirement, and shows the item variables and the fields it gives.

Outside the Editor too, an error of the rest backend names the call, its method and its full URL, credentials masked
(`rest backend: step 1: GET https://alm.example/api/v2/systems?branch=dev&api_key=***: HTTP 404 Not Found: ...`).

**ReqIF** (`backend: reqif`): the OMG interchange format that DOORS, DOORS Next, Polarion, Jama, Codebeamer and most
other tools export.

- **Workflow**: export the requirements to the tests repository and commit the file. Export again when they change (a
  test that verified a requirement whose text changed since shows *changed since*).
- **Tree**: each specification of the file is a top node of the tree, each heading in it a node under it, and each
  other object a requirement in the node of the headings above it.
- **Attributes**: the id, title, text (XHTML, kept as text), rationale, status and comments are read from the usual
  attributes (`ReqIF.ForeignID`, `ReqIF.Name`, `ReqIF.Text`, `ReqIF.ChapterName`, `Status`...).
- **Options**, listed with their help in the Editor's form:
  - name other attributes when a tool uses its own (`id_attribute`, `title_attribute`, `description_attribute`,
    `heading_attribute`, `status_attribute`, `tags_attribute`...);
  - pick specifications (`specifications`);
  - tell headings and requirements by their type (`heading_types`, `requirement_types`);
  - take the version from an attribute or the date of the last change (`version_attribute: LAST-CHANGE`; default: a
    hash of the content).

Links use the same key at both levels, `reqs`: on the test definition (`reqs: [REQ-12, jama:SYS-4@3]`), verified by the run verdict, and on any check of the criteria (`reqs: [REQ-12]` beside its `description`), verified by that check. `@3` pins the version the test was written against.

**In input files**, links are tags in comments, the way Doxygen and [Spexygen](https://github.com/QuantumLeaps/Spexygen)
write them:

- `@uid{TC-12}` names a test case, and each `@tr{REQ-12, jama:SYS-4@3}` after it (up to the next `@uid` of the file, or
  an `@enduid`) lists requirements it verifies. A `@tr` outside any `@uid` is the file's.
- `@uid{TC-12, its title}` gives the test case a title.
- Spexygen's code forms work the same way: `@code_uid{...}` or `@code_alias{...}` names a test case, up to the next one
  or an `@endcode_uid`.
- Other Spexygen tags (`@uid_bw_trace{...}`, `@uid_fw_trace{...}`, `@code_litem{...}`, `@code_bw_trace{...}`,
  `@code_fw_trace{...}`, `@test`) are left alone, and so is what precedes a tag on its line (`#`, `//`, a `- ` list
  item).

Any text file works, whatever its language:

```python
# @uid{TC-12}
# @tr{REQ-12, REQ-14}
def test_braking_distance(): ...

def tc1(ctx):
    """!
    @code_alias{TC-FEEDER-10, test case 1}
    @code_litem{Description}
    @test
    In MODULE_A Mode NONE, shall not do anything
    @code_bw_trace{brief}
    - @tr{REQ_SYS_001}
    - @tr{requirement-uid-1}
    @code_fw_trace{1}
    @endcode_uid
    """
```

Generation scans the input files of the datapack, as generated, and records each link with its file and line (`TC-12 (data/bench/input/run.py:41)` in the matrices). They are verified by the run verdict, like the test definition's: a script reports no result per test case. A test case id used twice in a datapack is a problem, like an unknown requirement. The Editor flags an unknown, deleted or rejected requirement at its line as you edit the file.

1. **Generation** fetches every linked requirement once and keeps it in the datapack (`definition/requirements.yml`), so reports and coverage work offline on the text that was tested. An unknown, deleted or rejected requirement fails the generation; `--nocheck` forces it, and the datapack is then non-conform. A pinned version that changed since is a warning. The Editor shows the same problems on the test definition.
2. **Coverage**: `reqs matrix <targets>` reads test definitions and campaign files (linked only), datapack zips, and results zips or folders of them (verified). Each requirement gets a status per test and overall: `passed`, `failed`, `error`, `partial` (some links passed, others skipped or not run), `skipped`, `not run`, or `uncovered`. The current version of each requirement is read from its source, and a test that verified an older one is marked *changed since* (in the UI, ⟳ beside its badge; `--offline`: snapshots only).
3. **Matrices**: requirements × tests (rolled up per path node; each requirement with the tests that cover it, **Covered by**) and tests × requirements (each test, its test definition and each check, with the requirements they verify), as text, YAML, CSV (`--view reqs|tests`) or an HTML page (`--format html`) with links to the requirements and, with `--sequencer <url>`, to the runs and their exploit reports.
4. **Uncovered**: `reqs uncovered <targets> --paths SYS/BRAKE -r` lists the requirements under those nodes (and their descendants with `-r`) that no target links; `reqs matrix ... --paths` adds them to the matrix.

`reqs tree`, `reqs list <path> [-r]` and `reqs show <id>...` browse the sources.

**In the UI** (section 13.1), the same statuses and matrices:
- the **Requirements** tab of a run: the requirements its test definition and checks verify, with the run's live step states;
- the **Requirements** section of a campaign run's page, and of its synthetic report: coverage over all its runs, one column per run;
- the **Requirements** subtab of **Datapacks** (Editor mode).
  - **Sources**, as cards on the left, as the test definitions and campaigns are: each with its label, name and backend,
    and which one is the default (the source of a reference without a `<source>:` prefix).
  - With several, **All sources** (first, and what is shown until a source is picked, or when the card picked is
    clicked again) shows every source, each a top node of the tree and of the paths. A source picked shows only its
    requirements, and only the links of the tests to them.
  - **The path tree** of what is picked, under the cards, each node with its counts and worst status. A node shows its
    requirements (with or without its sub-nodes), their text on a click, and which test definitions and checks cover
    them (**Covered by**, each test a link to its run).
  - **Coverage** is verified by the latest ended run of each test definition. The page says so above the matrix, and
    its column is **Coverage (latest runs)**. A click on a status (or **Latest runs…**) opens the runs it comes from:
    each test definition, its latest run (a link that opens it), when it ended, its verdict and its status for the
    requirement. A test definition never run counts as linked only.
  - Uncovered requirements are listed too. A campaign filter keeps the test definitions of one campaign.
  - At the top right, as **Edit** and **Generate…** for a test definition: **Edit** opens the source shown in the
    Editor (its YAML requirements, or its entry in the sources file), and **Report** gives the matrices as one HTML
    page, each in a new browser tab.
  - The report covers what the page shows (every source or the one picked, the campaign, the node picked with or
    without its sub-nodes), and says it under its title (*Covers every source: … · node … · every test definition*).

**Long texts**: a requirement's description, rationale and comments are Markdown, or HTML as a tool's API sends it (a text holding HTML tags). The Requirements tab renders HTML from an allowlist of tags (paragraphs, lists, tables, links, emphasis, code, headings): scripts, styles, forms, event attributes and `javascript:` links are left out. A requirement with no title shows the first line of its description, without its tags.

**Editing `requirements.yml`** (Editor mode): the file opens in a form, as test definitions do (and in the YAML view).

- **Sources** lists each source with:
  - its backend, picked among those the loaded plugins register, with their description and capabilities;
  - its label, and its options (those the backend declares proposed with their help);
  - its credentials, each read on the sequencer host from an environment variable (`env:JAMA_TOKEN`) or a file such as
    a Docker secret (`file:/run/secrets/jama_token`);
  - which one is the default.

  **Use several sources…** turns a file holding the requirements into the source `reqs` of a sources file (its label
  going with it).
- **Tree** gives a label to each node.
- **Requirements** is a table of the requirements of the built-in YAML backend, filtered by id, path, title or tag. One
  line each: id, path picked in the tree (its node's label as a tooltip), title with the tags beside it, status. A
  click unfolds tags, description, rationale, comments, version and link. A file holding the requirements itself has
  its **Label** under Sources.
- A file named by the `file` option of a `yaml` source opens in the same form.
- **Problems** listed by the Editor: a backend no plugin registers, a file that is not there, an unknown field, and (as
  warnings) a credential whose variable is not set, or whose file cannot be read, on the sequencer host.

Elsewhere in the Editor:

- The overview of a test definition in **Datapacks** (before generating) has a **Requirements** section: the
  requirements it covers, each with its title, path, status and link, and what verifies it (the run verdict, or the
  checks of its criteria), with the problems generation would report.
- In the test definition form, the **Requirements** field proposes every active requirement of the sources when
  clicked, searched by id, title or path as you type (`GET /edit/sessions/{id}/requirements/search`).
- The Requirements subtab of Datapacks has **Edit…** to open it, or **Create requirements.yml…** when there is none.

A backend declares what the form proposes with class attributes: `description` (one line), `options_help` and `credentials_help` (each `{name: help}`).

The REST endpoints are `GET /runs/{id}/requirements`, `GET /campaigns/{id}/requirements` and `GET /edit/sessions/{id}/requirements` (JSON), each with `/report` for the HTML page.

### 10.4 Operator controls

A test with a person in the loop may need a step run again even though it succeeded, or the run taken on by hand past a step ([SPEC](SPEC.md) section 9.7). These act on the phase whose steps run now, from the Run page or the command line:

- **Run again** on a step (its side panel when selected, or the banner of a paused step; `tsq step <run> <step> run-again`): the step and every step that needs it run anew; those still running are stopped first. The earlier records are kept (`replaced_steps` in `run.yml`), the new ones show their pass (**pass 2**), and the step log goes on.
- **Accept…** on a running, failed or error step (`tsq step <run> <step> continue --reason "<why>"`; once named Continue anyway, then Accept and go on): a reason is required. The step ends `succeeded` with that reason and the steps it held back run; the run is then **non-conform**, its non-conformities naming the step, who and why.
- **Step-by-step mode** (the **Step mode** selector of the Run page, from the queue on;
  `tsq step-mode <run> off|each|breakpoints [--breakpoint <step>]... [--clear <step>]...`).
  - **Modes**: **pause after each step**, or **at breakpoints**. Breakpoints are those the pipeline writes
    (`breakpoint: always` or `on_error`, section 8.3; the run starts in this mode then), and those ticked with the
    **Breakpoint** box of a selected step: any step of a run not ended, started or not (a later phase included).
    Unticking a written breakpoint clears it for this run (`--clear`).
  - **A paused step** has ended. A banner says so, and its card in the run graph blinks (**⏸ waits for you**, still
    with reduced motion asked by the system), with:
    - **Continue** (once named Next): the steps after it go on. After a failure, the failure is kept and the steps
      that need it are skipped;
    - **Run again**;
    - for a step that did not succeed, **Accept…** (counted as succeeded, the run non-conform).
  - Back to **off**, the paused steps go on.
  - **Breakpoint timeout**: a pause waits at most `[sequencer.breakpoints] timeout` (`3600s` by default; `0` or
    `"off"`: no limit). Its banner says when (**⏱ the run ends in error in 42 min without an answer**, in red in its
    last 5 minutes). Without an answer by then, the steps of the phase still to run are skipped (`breakpoint timeout
    after step <step>`), its `finally` steps run, the later phases do not, and the run ends in error. Its reason says
    so (`breakpoint timeout: nobody pressed Continue within 1h at the breakpoint after step test_run:flash ...`). The
    Run page shows it in a red **⏱ Breakpoint timeout** banner, the step's card is tagged **⏱ breakpoint timed out**,
    and the run report has a **BREAKPOINT TIMEOUT** banner and marks the step's rows.
  - The time paused counts in the phase and pipeline `timeout`. A run ended by one says which one, and whether a
    step was paused then (`timeout: phase test_run did not end within its phase timeout (10min) while paused at the
    breakpoint after step test_run:flash`).
  - **The pauses show before they happen**: above the run graph, **Breakpoints to come** lists the steps not ended yet
    that the run will pause after (a click selects one). Their cards carry the tag, a breakpoint ticked for the run
    outlined, and every step still to come is tagged **⏸ each step** when it pauses after each step.
  - **All runs** and the campaign page flag paused runs (**⏸ paused**, blinking).
  - A run that waits for a person, paused or with a manual operation to do, blinks in the breakpoint's color: its card
    in the **Queue** (with **Waits for you: open the run**), its row in **All runs**, and the row of its campaign there
    (still, but highlighted, with reduced motion asked by the system).
- Every action is listed under **Operator actions** on the Run page, kept in `run.yml` (`interventions`: when, what, on which step, who, why) and in the campaign view and report.

### 10.5 Reviews and exported reports

A person can judge a result after the run: a check not met that is known and harmless (a bench slower than the real one), a step that succeeded for the wrong reason. Accepting or rejecting it no longer stays inside one exploit report: it is a **review** of the run, at any level.

- **What**: on the Run page (or `tsq review`), **Accept** a check, a step or the verdict that failed, **Reject** one that succeeded or failed, or **Comment** on it. Accept and Reject ask why (mandatory), and optionally a comment and a reference (a ticket). An `error` cannot be accepted: its outcome is unknown, run it again.
- **Who and when**: every entry records who (the user logged in, with the testsuit app's login on; else the user the authenticating reverse proxy names, else the name given, remembered in the browser; `--by` or `$TSQ_USER` for the CLI), when, why, and the status it changed. The journal is `review.yml` next to the results; entries are never changed: **Revoke** one, with a reason.
- **What it changes**: nothing in the results zip nor in `run.yml`, which stay as they ran. The run *as reviewed* is computed from them: an accepted check makes its exploit step succeed when it was the only one not met, the verdict follows from the steps (a run cancelled keeps its `error`), and the campaign's verdict from its runs. The raw verdict is always shown beside it (✎), in All runs, the campaign page and report, the run report, the requirements coverage, and the exploit report (a banner, the checks reviewed). Accepting a failure does not run the steps it held back: a warning says so.
- **Sign-off**: **Sign off** closes the review (the reports say *Final* instead of *DRAFT*); signing off the campaign run signs off its runs. **Reopen** (with a reason) allows more entries.
- **Run again**: the reviews of the earlier attempt that still fit (same target, same raw status) are offered on the new run's Review tab, to **Reapply** in one click. A repost archives the review under `reviews-archive/`.

**The report of a run**: the **Report…** button at the top of the Run page (the only place it is: not on the Review nor the Requirements tab) lets you tick the **sections** it holds, whether each one opens **collapsed**, and their options; the choice is remembered in the browser. **Open** shows it in a new tab, **Export** builds it in the background as one file, its SHA-256 shown once it is ready. The sections, always in this order:

| Section | What it shows | Options |
|---|---|---|
| Review synthesis | verdict as reviewed, review state, sign-off, comments on the run, non-conformities, operator interventions | `journal`: every entry of the review journal (on by default) |
| Test description | the test definition's description (empty when it has none) | `inline_remote`: remote contents written in the report (self-sufficient) instead of fetched when it opens; local contents are always in it |
| Configuration | a diagram of the stages and components the run used (no sequencer arrows), each with its slot, assigned role and serial number, and a table: component, assigned role, role description, serial number. Hovering a row highlights the component in the diagram (and the other way round) | |
| Issues | the known issues of its failures, and the issues pinned to its components while it ran | |
| Criteria | the checks of its exploit steps, as reviewed | `logs`: the exploit steps' logs (error and warning lines), and their logs and exploit reports as pages of an export |
| Pipeline steps | every step: state, duration, exit status, reason and review | `logs`: every log in figures with its first error and warning lines (on by default), each a page of an export |
| Baseline | testsuit and plugin versions (at generation and at the run), the lab's repository, commit and tag, the datapack workspace's sources and datasets, keys and versions set by hand, mismatches with the expected baseline, component versions. Local changes in the lab or the datapack workspace are flagged, the run not conform, and **Show the differences** unfolds them | |
| Input and output files | every input, output and modified input file of each slot, its size and SHA-256 (the results' BagIt manifest), and whether each input is the one generated (unchanged, or modified on the target) | `contents`: a preview of each file, a page of an export |
| Requirements | requirements × tests and tests × requirements, the coverage by path | |

`tsq export <run> --sections review.journal,configuration,steps.logs.collapsed` picks them on the command line (`id[.option][.collapsed]`, comma-separated); `GET /runs/{id}/report?sections=...` likewise. Without logs, exploit reports nor previews the export is the report alone, one HTML file.

**The header of a report**: run reports, campaign reports and test plans start like the exploit_runner report: the `title` and `logo` of testsuit.toml, as in the UI's top bar (when it sets neither: a logo a plugin set with `set_default_report_logo()`, else testsuit's), the title in a frame with its verdict, the banners, then a table of what the report is about (the run, its datapack, when it ran and on what, its results). While its review is open, a **DRAFT** watermark crosses the page.

**Checksum of a report**: a report or a test plan downloaded comes with its **SHA-256**, shown in the dialog once the file is ready (with **Copy**), and printed by `tsq export`. Send it with the file, by another channel: whoever receives the file runs `sha256sum <file>` (`Get-FileHash` on Windows) and gets the same value when the file is unchanged. Reports carry no seal nor signature.

**The test plan of a test definition**: **Test plan…**, beside **Generate…** on the Datapacks page, gives what the test
will do before any datapack is generated or run.

- It is read from the test definition as written in the workspace (local changes included, and said).
- It is the counterpart, before the test, of the run report: for a review, or to send to whoever approves the test.
- Its sections are picked as those of a run report (remembered apart from them):
  - **Test description**: the description document;
  - **Logical configuration**: stage slots and slots with their role, slot class and configuration, a diagram and a
    table;
  - **Input files**: what each slot receives, and from what;
  - **Pipeline**: each phase and step, sub-pipelines expanded, with what it does, what it waits for, its conditions and
    comment cards (option: how the lab implements each command now);
  - **Criteria**: each check of the criteria the exploit steps name (type, description, requirements);
  - **Requirements**;
  - **Baseline**: the workspace's commit, the datasets with the versions the next generation would take, the software
    versions;
  - **Dictionaries** (collapsed by default).
- The problems that would block generation are listed at its top.
- **Open** shows it in a new tab (print it from there as a PDF); **Download** gives it as one HTML file and shows its
  SHA-256, to send with it.
- `GET /edit/sessions/{id}/testplan?testdef=<path>[&sections=...]`; SPEC §5.2.2.

**Exported reports**: the **Export** button of a campaign run, or `tsq export --campaign <id>`, builds in the background, with a progress bar (a badge in the top bar while it runs; Cancel), then downloads (the export of a run is made of its sections, above):
- **synthetic**: the campaign report alone, one HTML file, its links to the sequencer;
- **complete**: everything from the campaign down, readable offline: each run's report and review, its own log (what the sequencer did) and its step logs, exploit reports as reviewed, plots of its input files, its requirements coverage. It is **one HTML file**, nothing to unzip: the pages are compressed inside and opened on demand. Over 300 MB, or with the results zips, it is a zip instead; `tsq view <zip>` opens it in the browser without unpacking. Logs over 2 MB keep their first and last 2000 lines and every line between that looks like an error or a warning.

The same results and reviews give the same export, kept and not built again.

### 10.6 Issues: failures bound to GitLab, GitHub, Jira or Redmine

A failure often has a cause known elsewhere: a bug of the firmware, of the bench, a requirement still open. The sequencer binds such failures to the **issues** of the project's issue tracker, so that they are reported once, found again on the next run, and seen from the requirements they affect.

```yaml
# issues.yml, at the root of the tests repository (as requirements.yml; tickets.yml, its former name, is still read)
default: bench
sources:
  bench:    {backend: gitlab, options: {url: https://gitlab.example.com, project: test/bench},
             credentials: {token: env:GITLAB_TOKEN}, labels: [tsq]}
  firmware: {backend: gitlab, options: {url: https://gitlab.example.com, project: fw/controller},
             credentials: {token: env:GITLAB_TOKEN}}
  infra:    {backend: gitlab, options: {url: https://gitlab.example.com, group: lab-infra},   # every project of a group
             credentials: {token: file:/run/secrets/gitlab}}
  jira:     {backend: jira, options: {url: https://acme.atlassian.net, project: BENCH},
             credentials: {email: env:JIRA_EMAIL, token: env:JIRA_TOKEN}}
  gh:       {backend: github, options: {repo: acme/simulator}, credentials: {token: env:GITHUB_TOKEN}}
  lab:      {backend: redmine, options: {url: https://redmine.example.com, project: lab, tracker: Bug},
             credentials: {api_key: env:REDMINE_KEY}}       # markup: markdown when the server formats in Markdown
routes:                                # where a new issue goes: the first that matches, else default
  - {source: firmware, step: "firmware:*"}
  - {source: firmware, criteria: "criteria/firmware/*"}
requirements:                          # how an issue names the requirements it is about
  labels: "req:{id}"                   # a label per requirement (and given to the issues tsq creates)
  text: true                           # the id of a known requirement in its title or text
  jira_links: true                     # Jira: a link to the requirement's own issue
```

- **Only some issues**: `filter` keeps, of what a source's tool holds, the issues tsq lists, searches and matches to requirements; every condition given must hold:

  ```yaml
  sources:
    bench:
      backend: gitlab
      options: {url: https://gitlab.example.com, project: test/bench}
      credentials: {token: env:GITLAB_TOKEN}
      filter:
        state: open                     # open, closed or all
        labels: [bench]                 # all of them; any_labels: one of them; not_labels: none of them
        not_labels: [wontfix]
        text: "speed|counter"           # a regular expression in the title or text (not_text: not in it; title: in the title)
        updated_after: 90d              # a date (2026-01-31) or a time ago (d, w, m, y); created_after, created_before, updated_before
        assignees: [carol]              # authors too; projects: [fw/*] for a group source
  ```

  State and labels are asked of the tool; the rest is applied to what it returns (at most 5,000 issues read for one search). An issue named by its reference is read whatever the filter.
- **Classes**: as for requirements, what several sources share is written once, with variables each source gives:

  ```yaml
  classes:
    corp:
      backend: gitlab
      description: the company GitLab, one project per team
      options: {url: https://gitlab.example.com, project: "{{ team }}/bench", verify: certs/corp-ca.pem}
      credentials: {token: "env:GITLAB_TOKEN_{{ team | upper }}"}
      filter: {labels: ["{{ team }}"], updated_after: "{{ since }}"}
      vars:
        team: {mandatory: true, help: the team's GitLab group}
        since: {value: 1y}
  sources:
    firmware: {class: corp, label: Firmware, vars: {team: fw}}
    hardware: {class: corp, vars: {team: hw, since: 90d}}
  ```

  A source of a class gives only its label and the values of the variables (a mandatory one without a value, or a variable the class does not declare, is refused); `{{ name }}` works in the label, options, credentials, labels and filter. A direct source may have its own `vars` too.
- **Many issues**: a source's list (up to 10,000 issues) is read in the background, 100 at a time.
  - The first ones show at once, with the progress (`Reading lab: 1,300 of 3,000 issues`, the total as the tool gives
    it).
  - Once read, it is refreshed every few minutes with only the issues updated since (one or two calls), read whole
    again every 6 hours or with **↻ Refresh**, and kept on the machine (`~/.cache/testsuit`), so a restart shows it at
    once.
  - The Issues subtab and the Editor's list show pages of 100, found by words of their key, title, labels or assignees,
    or only those naming requirements or bound to results.
  - A plugin backend whose `search` takes `since` gets the same refreshes.
- **Several projects, several tools**: each source is one project (or a GitLab group, a GitHub organization: its projects together); references name it: `firmware#42`, `jira#BENCH-12` (or `BENCH-12`), `#42` for the default source, or the issue's URL.
- **Credentials**: as for requirements, `env:` or `file:` only, read on the sequencer host, and those of **one** way to
  sign in (the Editor's form asks which: **Sign in with**; a file mixing two is refused).
  - **TLS**: `verify: false` for a server with a self-signed certificate (not checked: a network you trust only), or
    `verify: <CA bundle file>` (relative to `testsuit.toml`'s folder on the sequencer) for one signed by your company's
    CA.
  - **GitLab**: a personal, project or group access token (`api` scope; `read_api` to read only).
  - **GitHub**: a fine-grained token (Issues: read and write), a classic one (`repo`), or an App installation token.
  - **Jira**: Cloud, the account's email and an API token; Server and Data Center, a personal access token.
  - **Redmine**: the API access key of an account (My account; the REST API enabled in Administration > Settings >
    API), or its user and password. Redmine has no labels (an issue's tracker and category stand for them), so its
    issues name their requirements in their text, which tsq's issues do.
  - The datapack carries `issues.yml` (`definition/issues.yml`), so the sequencer knows the sources of each run.
- **Report a failure**: ◉ **Issue…** beside a check not met, a failed step or the verdict, on the Run page
  (`tsq issue <run> --on <target> --create`).
  - The issue is pre-filled: where it goes by the routes, the title, a text with the run, where it ran, links to its
    report, exploit report and log, the requirements of the failure, the lines of its log that look like errors,
    labels.
  - Every field is editable before it is created, since a log can hold a secret.
  - The issue is created with the sequencer's token, the text saying who reported it, or in your own name with your
    token (never kept).
  - Issues already about the failure are shown first: one bound to it, or one with its fingerprint (a hidden mark in the
    text) opened earlier.
- **An improvement**: a green run's header has **Issue…** too, for an issue that is not a failure (a test to extend, a margin to watch): the draft has the run's links, its title to write.
- **Its type**: the dialog has a **Type**, as the tool has them. GitLab: the scoped labels `type::bug`, `type::feature`... of the project or its group when there are some (the issue gets that label), else GitLab's own types (issue, incident, task). GitHub: the organization's issue types. Jira: the project's issue types. Redmine: the project's trackers. Proposed: the source's default (else a bug) for a failure, an improvement (or feature, story, task) for a green run.
- **Which types**: **Test connection** on a source (Issues subtab, or the `issues.yml` form) lists the types a new issue can have, with their icons, where they come from (GitLab `type::` labels or GitLab's own types, the GitHub organization's, the Jira project's, the Redmine trackers), the type proposed for a failure and for a green run, and how many of the issues read have each type.
- **Its icon**: ◉ is in the colour of the issue's type: the colour the tool gives it (a GitLab `type::` label, a GitHub issue type), else red for a bug, blue for an improvement or feature, purple for a task, else green when open. A Jira issue shows its type's own icon when your browser can load it. A closed issue is faded; its type is shown on hover.
- **Bind an existing issue**: its reference or URL, or one searched (`tsq issue <run> --on <target> --link firmware#42`).
- **Known issues**: a binding is to the check, step or verdict of the **test definition**, not to one run: the next run that fails there shows the issue beside the failure (its state read again from the tool every few minutes), on the Run page, its Issues tab, the campaign page and report, and the run reports. **Unbind** (with a reason) ends it. Accepting a known failure stays a review (section 10.5): the issue's reference is a good reason.
- **Requirements**: an issue is about the requirements its failure verifies (the links of the check, of the step's checks, of the test definition for the verdict), and those it names itself (a label `req:REQ-12`, `REQ-12` in its title or text, a Jira link). The Requirements subtab marks each requirement with its open issues (◉ 2) and filters on them; a requirement opened lists them, with why each is about it.
- **Issues of the lab's components**: an issue can also be **pinned** to one or several components of the lab (a board
  that resets when hot, a power supply out of calibration), from the component's details on the Infra tab.
  - **Pin an issue…** picks a workspace (a tests repository whose `issues.yml` gives the sources; the one used last is
    proposed), then an open issue searched there or its reference or URL, the components it is about (this one, and any
    other), and an optional note.
  - The component's details list its open pinned issues (their state as last seen; **Refresh** reads them again from
    the tools), with the other components each is pinned to, and **Unpin…** (from this component or all of them, with
    a reason).
  - Its card on the diagram and its row in the table show how many (◉ 2).
  - A closed issue leaves these lists by itself.
  - The reports of the runs list the issues pinned to the components they used while they ran.
  - Pins are the sequencer's, kept in `storage.results/issues/pins.yml` (with their history: who pinned and unpinned,
    when, why), not in a repository.
  - For code (a report, a plugin): `seq.issues.component_issues(<component>, start=None, end=None, refresh=False)` gives
    a component's open pinned issues, or, with `start` and `end` (ISO times), those pinned to it at some time in
    between, whatever their state.
- **Datapacks, Issues** (a subtab next to Requirements):
  - the sources as cards, each with **Test connection** (the calls made, credentials masked);
  - the issues of one source or all (open, closed, all; searched by the tool, or found among those listed; pages of
    100), each with the requirements it names and the results it is bound to;
  - **Edit** opens `issues.yml` in the Editor, and **Create issues.yml…** when there is none. Its **Form** edits:
    - the classes (their variables, and the sources that use them);
    - each source: backend or `class:<name>`, label, the options its backend takes, TLS check (the usual authorities, a
      CA bundle, or none), how it signs in and those credentials only, labels, its filter (a condition per row: **Add a
      condition**, regular expressions and dates checked as typed), its variables, its own requirement rules. With
      **Test connection** as in the form, saved or not;
    - the default source;
    - the routes, in order, with a **Try** line that shows the source a failure would go to;
    - the requirement rules (the context gives the backends: `issue_backends`).

## 11. Abort and kill

- **`tsq cancel <run>`**: a queued run leaves the queue. On a running one, pending steps are cancelled and running steps get their `stop` command; after a grace period, the kill below follows.
- **`tsq kill <run>`**: no grace. The `kill` command of every running step, then the `finally` steps (at least `collect`, to keep the logs), then the locks are released.
- **Wherever the run is**: an abort answers at once.
  - Its `stop` and `kill` commands are each bounded in time (`stop` by the grace period, `kill` likewise).
  - A phase waiting to start stops waiting.
  - The `finally` steps running when a cancel arrives go on (they are the cleanup). A kill stops them, so a `finally`
    step that hangs cannot keep a run `running`.
  - A kill of a run already killed that still has not ended stops its execution at once (its results are still packed).
  - A run that nothing runs any more (its execution died, or was lost) is ended by a cancel or kill, its locks
    released.
  - A step that hits an internal sequencer error ends in `error` instead of staying `running`.
- **Remote processes** on `linux_system` components start in a process group of their own, recorded in a pid file:
  - `setsid -w sh -c ...` (ssh) or a new session (local), the group id written to `<remote_root>/.tsq/<run>/<component>/<step>.pid`;
  - `kill -KILL -<pgid>` for each pid file kills whole process trees, even when the ssh session is gone, and a group is alive while `ps` lists a member that is not a zombie;
  - it needs nothing on the target but a POSIX shell, `setsid` and `ps`; a component that prefers systemd units overrides `start` and `kill`;
  - a target without `setsid -w` (BusyBox has a `setsid` without `-w`, some embedded images none) needs nothing more: the sequencer finds it out at the first command, runs the commands as they are and writes `t<pid>` in the pid file; a kill then collects that process and all its descendants (through `/proc`) and signals them together. The connection test's *shell* step says which way a component goes.
- **Other lab components** override `kill`: stop the actuator controller through its own protocol, `virsh destroy` a VM, reload a switch configuration.
- **`tsq repost <run>`** (or Re-post in the run view of the UI): an ended run (done or cancelled) goes back to the queue under the same run id, with the same priority. Its outputs are removed (the run folder and the results zip) and the datapack is unpacked again from the zip that was posted, after the same check against the lab as a new post.
- **Daemon restart**: runs found `running` are marked `error`, then their `kill` and `finally` steps run, then their locks are released. This runs in the background: tsqd serves the API and the UI meanwhile, the `finally` steps are bounded by the phase `timeout` (10 minutes without one), and a kill ends such a run at once. `tsq release <stage | component>` is the audited manual escape hatch.

## 12. Extension points

Through `testsuit.plugins` (entry points or `TESTSUIT_PLUGINS`), next to the existing registrations:

| Registration | Purpose | Built in |
|---|---|---|
| `register_transport(name, cls)` | how to talk to a component: `run(cmd, env, timeout, detach)`, `put`, `get`, `signal`, `is_alive` | `ssh` (AsyncSSH), `local`, `http` |
| `register_role(name, definition)`, `register_component(name, definition)` | lab roles and components defined in Python rather than in the YAML library | `component`, `linux_system` |
| `register_state_probe(name, fn)` | new kinds of `status` probes | `run`, `http` |
| `register_step_type(name, cls)` | new step kinds | `run`, `push`, `pull`, `delay`, `wait_for` |
| `register_ready_check(name, fn)` | new `wait_for` kinds | `state`, `tcp`, `http`, `file`, `log`, `cmd` |
| `register_generator(name, fn)` | datapack `method: generate` (section 5.1) | none |
| `register_issue_backend(name, factory)` | issue sources (section 10.6): a factory `(options, credentials, base_dir)` returning a `IssueBackend` with `search`, `get`, and per its capabilities `create`, `comment`, `remote_link`, `projects` | `gitlab`, `github`, `jira` |
| `register_req_backend(name, factory)` | requirements sources (section 10.3): a factory `(options, credentials, base_dir)` returning a `ReqBackend` with `tree()`, `list(path, children)`, `get(ids)`; read-only unless it declares the `write` capability | `yaml`, `reqif`, `rest` |

Components of any type are handled this way. A managed switch is driven through an SSH, REST or SNMP transport and its own component, the actuator controller through its UDP protocol, a board through a `labgrid` transport, and a component managed by playbooks through an `ansible` step type. A package such as `examples/toytrain` ships, in its `plugin.py`, its file formats, criteria and importers, and would add its transports, roles and components the same way.

## 13. Interfaces: CLI, REST API, UI, GitLab runner

**CLI** (`tsq`), working against a local or remote daemon:

```
tsq submit <datapack.zip> [--priority N] [--wait] [--follow]
tsq submit-campaign <folder> [--priority N] [--wait]        # a generated campaign, as one campaign run (section 10.2)
tsq campaigns | tsq campaign <id> [--cancel | --kill]       # campaign runs, and one with its runs
tsq priority <run> <N>                                      # change the priority of a queued run
tsq validate <datapack.zip | testdef.yml> [--lab lab.yml]   # resources, pipeline, commands, fully expanded
tsq run <datapack.zip> --local                              # no daemon: dev mode, foreground
tsq queue                                                   # waiting runs, priorities, what they wait for
tsq runs [--state running] | tsq show <run> | tsq logs <run> [--step S] [-f]
tsq cancel <run> | tsq kill <run> | tsq repost <run>
tsq rerun <run>                                             # run a datapack of a campaign again, the earlier run kept (section 10.2)
tsq manual <run> [--step S] [--tick N]... [--bypass N REASON]... [--nonconform] [--done [--comment C] | --fail WHY | --redo-from S]   # a manual operation (section 8.3)
tsq step <run> <step> next | run-again | continue [--reason R]   # operator actions on a step of the running phase (section 10.4)
tsq step-mode <run> off | each | breakpoints [--breakpoint S]... [--clear S]...  # pause after each step, or at breakpoints
tsq stages | tsq components                                 # monitored state, lock state, holder
tsq hold | release | maintenance | resume <stage | component>
tsq selftest [<stage | component>]                          # platform self-test on demand (section 7.6)
tsq files <run | datapack.zip> [<path>] [--get]             # browse or download a datapack's contents
tsq review <run> [--accept | --reject <target> --reason R | --comment C [--on <target>] | --revoke N --reason R
                 | --sign-off | --reopen --reason R | --reapply]   # review a run (section 10.5); target: run, step:<phase>:<step>, check:<step>::<check>
tsq review --campaign <id> [--comment C | --sign-off | --reopen --reason R]
tsq issue <run> [--on <target>] [--create [--source S] [--yes] | --link <issue>]   # its failures and known issues; report or bind one (section 10.6)
tsq issue --unbind N --reason R
tsq export <run | --campaign id> [--synthetic | --sections S] [--with-results] [-o F]   # export its report, with a progress bar
tsq view <report.zip>                                       # open an exported report zip without unpacking it
tsq lab status | reload [--pull [<rev>]]                   # inventory git state; reload on demand (section 6.1)
tsq config                                                  # settings in use, and where each comes from
```

`--wait` returns the run verdict as exit code (0 succeeded, 1 failed, 2 error), and `--follow` streams the logs: what scripts and CI need.

**REST API** (FastAPI, OpenAPI generated):
- `POST /runs` (multipart zip, priority), `GET /runs`, `GET /runs/{id}`, `PATCH /runs/{id}` (priority), `POST /runs/{id}/cancel|kill|repost`, `GET /runs/{id}/logs/{step}`;
- `POST /runs/{id}/manual/{step}` (answer a manual operation: `{check, done}` ticks a check, `{check, bypass: true, comment, nonconform}` bypasses it (`nonconform: true`: the run is then non-conform), `{check, comment}` comments it, `{note}` the global comment, `{outcome: done|failed}` ends it, `{outcome: redo, from}` redoes it from an earlier step, `by` names who), `POST /runs/{id}/rerun` (run a datapack of a campaign again); a run lists the manual operations it waits for in `awaiting_manual`, and a re-run names the run it replaces in `rerun_of`;
- `POST /runs/{id}/control` (`{mode: off|each|breakpoints, breakpoints, cleared}`), `POST /runs/{id}/steps/{step}/next|run_again|continue` (`{reason, by}`): operator controls; a run lists its `paused` steps, its `control` and its `interventions`;
- `GET /stages`, `GET /components`, `POST /stages/{id}|/components/{id}/hold|release|maintenance|resume`;
- `POST /components/{id}/connection`: the SSH connection test of the Lab view (section 6, `tsq_ssh_jump`), `{ok, steps: [{host, address, step, ok, detail, command, fixes, ms}], by_hand}`;
- `GET /components/{id}/probe` (the report of the probe going on now when there is one, `running`, with its steps so far, the last one being the one that runs; else the last probe's report: what was tested, on which host and transport, each command and its answer, the rule that matched and why, plus the last self-test), `POST /components/{id}/probe` (probe now, and return the new report);
- `GET /runs/{id}/files/{path}` (list or download, with HTTP range requests for large files), the same for queued datapacks and results;
- `POST /selftest`, `GET /lab` (inventory, roles, git state), `POST /lab/reload`;
- `GET /lab/view` (the Lab diagram: links between components deduced from the lab configuration, their pictures, the active runs and the step each component runs now), `GET /lab/icons/{component}` (the image file of its `tsq_icon`), `GET|PUT /lab/layout` (the arrangement of the Lab diagram saved for everyone: positions and opacities; an empty one is the automatic layout);
- `POST /campaigns` (multipart: the `campaign.yml` manifest and its datapacks, priority), `GET /campaigns`, `GET /campaigns/{id}` (the campaign run, its runs at a glance), `GET /campaigns/{id}/report[?download=true]` (the synthetic report, HTML), `POST /campaigns/{id}/cancel|kill` (section 10.2); a run of a campaign carries `campaign_run` and `routing`;
- `GET /runs/{id}/requirements[/report]`, `GET /campaigns/{id}/requirements[/report]` (requirements coverage, JSON or HTML, section 10.3);
- `GET|POST /runs/{id}/review`, `GET|POST /campaigns/{id}/review` (reviews, section 10.5), `GET /runs/{id}/report[?sections=...&download=true]` (the run report, as reviewed, its SHA-256 in `X-Content-SHA256`), `GET /reports/sections` (its sections and options), `GET /runs/{id}/exploit/{step}/report` (an exploit report, its checks as reviewed);
- issues (section 10.6):
  - `GET /runs/{id}/issues` (its failures and their known issues), `POST /runs/{id}/issues/draft` (a new issue,
    pre-filled), `POST /runs/{id}/issues` (`{action: create|bind}`), `GET /runs/{id}/issues/search`;
  - `GET /issues/bindings`, `POST /issues/bindings/{id}/unbind`;
  - `GET /issues/workspaces` (the workspaces and the issue sources of their `issues.yml`),
    `GET /issues/search?workspace=&source=&q=` (open issues to pin);
  - `GET /issues/pins?component=&workspace=&closed=&removed=&refresh=`, `POST /issues/pins`
    (`{workspace, issue, components, note}`: pin an issue to components), `POST /issues/pins/{id}/unpin`
    (`{component?, reason}`);
  - `GET /components/{id}/issues?start=&end=&refresh=` (the issues pinned to a component);
- `POST /runs/{id}/export` (`{sections, include_results}`, or the former `mode`), `POST /campaigns/{id}/export` (`{mode: synthetic|complete, include_results}`), `GET /exports/{id}` (its progress), `POST /exports/{id}/cancel`, `GET /exports/{id}/download`;
- `GET /events` (Server-Sent Events: run, campaign and component state changes, log lines, reviews, issues bound, exports and their progress);
- `GET /runs/{id}/pipeline` (phases and steps after sub-pipeline expansion, with their `needs`, and the comment cards of each phase and of the sub-pipelines it uses, each with `text`, `step`, `color`, `group` (the `uses` step id, empty for the phase's own) and `part` (`steps` or `finally`): the run graph of the UI);
- Editor mode only (section 13.2):
  - `GET /edit/repositories/{id}/diff[?download=true]` (its local changes: files and patch, or the patch as a file), `POST /edit/repositories/{id}/revert` (`paths` relative to its folder, or all), `GET /edit/repositories/{id}/archive` (its folder as a zip);
  - `POST /edit/repositories` (add a tests repository: `url`, `branch` (required, cloned alone), `name`, `path`, and the user's credentials for this clone only), `DELETE /edit/repositories/{id}` (only a clean one), `GET /edit/repositories/{id}/status` (git state, local changes, commits ahead and behind, last push from the Editor, a stamp of its files), `POST /edit/repositories/{id}/pull` (credentials optional);
  - `GET /edit` (repositories, sessions, last pushes), `POST /edit/sessions` (scratch clone of a repository, or `local: true` to edit it in place), `GET|DELETE /edit/sessions/{id}`;
  - `GET /edit/sessions/{id}/files`, `GET|PUT|DELETE /edit/sessions/{id}/files/{path}` (a `GET` gives the file's `version`, a hash of its content; a `PUT` of `data` merges it into the file, keeping its comments; a `PUT` with `base: <version>` is refused, 409 with the file as it is now in `current`, when the file is another version), `GET .../version/{path}`, `POST .../rename`, `POST .../upload/{path}` (an image, multipart: a component's `tsq_icon`), `GET .../raw/{path}` (a file as it is);
  - helpers: `GET .../context` (lab roles and components, stage types, workspace contents), `GET .../schemas` (JSON Schemas with help and the lab's choices), `POST .../validate`, `.../flatten`, `.../palette`, `.../keys`, `.../preview`, `.../exploit_keys` (the keys the criteria of an exploit step read that nothing defines), `POST /edit/reachability`;
  - `POST .../synthesis` (a test definition's stage slots and slots, inputs, dictionaries and baseline datasets with the versions their importer lists), `POST .../baseline` (set a dataset's version where it is written);
  - `GET .../testplan?testdef=&setup_config=&sections=[&download=true]` (the test plan of a test definition, its SHA-256 in `X-Content-SHA256`, section 10.5), `GET /edit/testplan/sections` (its sections and options);
  - `GET .../issues` (the sources of `issues.yml`, section 10.6), `GET .../issues/list?source=&state=&q=&find=&only=&offset=&limit=` (a page of their issues, `total` found, with the requirements each names and the results it is bound to), `POST .../issues/test` (`source`, and `data`: the file as in the form, else as saved: its open issues read, or the error, and each call, credentials masked);
  - `GET .../requirements[/report]?source=&campaign=`: the requirements tree and coverage of the Requirements subtab
    (section 10.3).
    - With `issues`: the open issues of each requirement (section 10.6).
    - `source_cards` lists each source: `name`, `backend`, `label`, `default`. No `source`, with several: every source,
      each a top node.
    - The report also takes `node` and `children`, and says what it covers.
  - `POST .../requirements/test`: read one source, its count, nodes and first requirements, or the error.
    - Takes `path`, `source`, optional `spec` (the source as being edited), `upto` (`step:<N>` or `list`).
    - `expr` (and `on`): Debug, any jq expression on that stage's answer, its values or error, the rest backend's calls
      up to that stage.
    - Returns `calls`: each call to the server, credentials masked. At most 30 s of calls, then it stops with that
      error;
  - `POST .../datapack` (generate), `GET .../datapack/{name}[/files/{path}]`, `POST .../datapack/{name}/submit`;
  - campaigns: `POST .../campaign/synthesis` (its test definitions, the datasets they import against the versions it pins, its routing against the lab, its problems), `POST .../campaign/jobs` (generate it in the background; followed as a datapack generation, `GET .../datapack/jobs/{job}`), `GET .../campaign/{name}/files/{zip}`, `POST .../campaign/{name}/submit`;
  - `GET .../diff`, `POST .../push` (the user's credentials in the request body, required, never stored), `POST .../rebase`; then `POST /lab/reload` with a revision.
  - the criteria editor, on the session's folder (routes of `testsuit.exploit.editor.routes`, also served by the
    exploit mode of the testsuit app under `/x/criteria`):
    - `GET .../criteria` (scenarios, unit-test files and cases, last results), `GET .../criteria/describe?scenario=`;
    - `GET|PUT .../criteria/files/{path}` (with `base`: 409 when the file changed);
    - `POST .../criteria/lint` (`path`, `text` not saved yet), `.../criteria/keys`, `.../criteria/params`;
    - `POST .../criteria/utests/jobs` (`utests`, `cases`), `GET .../criteria/utests/jobs/{job}[/files/{path}]`,
      `POST .../criteria/utests/jobs/{job}/stop`, `POST .../criteria/utests/last`.
  - the Criteria subtab of the Exploit tab (`testsuit.exploit.editor.routes.exploit_routes`, also served by the exploit
    mode under `/x/exploit`):
    - `GET /exploit` (roots, results folder), `GET /exploit/browse?path=`;
    - `GET /exploit/testdef?path=`: the test definition holding a scenario picked, and its dictionaries, proposed with it;
    - `GET /exploit/config?path=`: an exploit_runner configuration picked as a scenario (its sessions, their test runs
      and own data, its dictionaries and data);
    - `POST /exploit/keys` (`scenarios`, `dictionaries`; `keys`: defined (flat, and as a `tree` with their `origins`),
      read, missing, set by hand);
    - `GET|POST /exploit/runs` (refused while a key the scenarios read has no value), `GET /exploit/runs/{id}[?log=true]`,
      `POST /exploit/runs/{id}/stop`, `GET /exploit/runs/{id}/files/{path}`.
  - its Plot subtab (`testsuit.exploit.editor.routes.plot_routes`, also served by the exploit mode under `/x/plot`), on
    the folders of the Exploit tab only:
    - `GET /plot/plotly.js`, `GET /plot/readable?path=`, `POST /plot/sources`, `POST /plot/figure`,
      `POST /plot/export/html`, `POST /plot/export/csv`;
    - `GET /plot/runs/{id}/{path}`: whether a file of a run is a data file the Plot page opens (`path` on the host,
      `format`, `fields`; 404 when no data loader reads it);
    - `GET /plot/datapacks/{sid}/{name}/{path}`: the same for a file of a datapack generated in an editing session,
      extracted from its zip.

The kernel never depends on the UI below: it is a web front end on the REST API.

- It is served by the **testsuit app** ([README](../../../README.md#the-testsuit-app)), not by `tsqd`. `testsuit` with
  the `sequencer` mode in its `testsuit.toml`:
  - starts `tsqd` as a child process (on `sequencer.listen`, `127.0.0.1:8640` by default, reading the `[sequencer]`
    settings of the same `testsuit.toml`);
  - watches it, starts it again when it ends by itself, and stops it with itself;
  - passes its REST API through under `/seq/` of its one port (`ui.listen`, `127.0.0.1:8650`), the event stream
    included.
- With `sequencer.url`, it uses a tsqd running elsewhere instead.
- Only that port is exposed, or put behind a reverse proxy
  ([README, Behind a reverse proxy](../../../README.md#behind-a-reverse-proxy): `ui.base_path`, `ui.public_url`,
  `ui.trusted_proxies`).
- The `tsq` command line reaches tsqd through it too: `tsq --server http://<host>:8650/seq`.
- The title and logo of the UI are `title` and `logo` of `testsuit.toml`.
- Its **Configuration** tab shows the state of tsqd (with its log and **Restart tsqd**), its settings as `tsq config`
  prints them, and the plugins it loaded.

### 13.1 UI

| Use case | What the UI offers |
|---|---|
| Post a datapack | upload a zip, set its priority and an optional expected baseline; see at once whether it is valid, conform, and which stage types it waits for |
| See the lab at a glance | the **Diagram** subtab of the Infra tab, its default, laid out top-down: each stage an area holding its components, the ad hoc components (and those shared by stages) outside every stage area, the components of an area that share an address (`ansible_host`) in a box of that address; each component a card with its picture (`tsq_icon`), name, state and the number of open issues pinned to it (section 10.6); pointing at it floats a detailed card beside it (role, host, serial number, description, lock, hold or maintenance, last probe, the command it runs now), a click opens its details (its open pinned issues among them, with **Pin an issue…**) and actions, a click on its state its probe report; the run holding a stage on its title (datapack, state, phase); the links between components drawn with horizontal and vertical lines, hopping over the ones they cross: *probe* from the component a probe or command runs through (`via`), *cmd* from the component a command, probe or variable names, *link* for `tsq_links`; a link's details give each probe or command behind it, as it runs (the keys of the lab rendered, each value showing its key when pointed at, as for the commands run by hand), in full. A click on a link type of the legend hides or shows the links of that type (kept in the browser). A click on a stage title or a link gives its details and actions, on a run opens it. **Arrange…** lets a user move cards and stage areas and set a component's opacity (its links follow), saved on the sequencer for every user (`GET|PUT /lab/layout`) until **Automatic layout**. A card outside every stage (or its address box) placed over a stage area is drawn beside that area. The **Table** tab lists them one per row |
| Manage and monitor components | stages and components with their monitored state, lock state and holder, self-test results, history of state changes; hold, release, maintenance, resume and self-test buttons. The note entered with a hold or a maintenance shows with it while it lasts: on the card in the Diagram (one line, all of it when the card is pointed at) and on the stage title, and in full in the Table. Clicking a component's state opens its probe report: what was tested (probe kind, host, transport, each command), the system's answer and exit status, the state rules with the one that matched, why the state is what it is (a failed self-test keeping it broken, with the failed checks, their command and answer), and a *Probe again* button: the report is cleared at once and each step shows as it starts, then its answer, while the probe runs; in the table, a component being probed says so |
| Follow a campaign | **All runs** groups the runs of a campaign under one row: its name, a progress bar (runs done out of all, coloured by verdict), its verdict once done, folded once done and open while it runs. Its page (`#/campaigns/<id>`) gives the counts by verdict, one row per run (verdict, duration, where it ran, checks met, first failed step, non-conformities) with links to the run, the step's log, the exploit reports and the results zip, the pinned dataset versions and the tags; **Report** and **Download** give the synthetic report as an HTML page; **Cancel all** cancels its runs that have not ended; **Run again** on an ended run queues its datapack again, unchanged, the earlier attempt kept under it (greyed in All runs) |
| Do a manual operation | a run whose pipeline waits for a person (a `manual` step, section 8.3) is flagged **✋ manual op** in All runs, in the Queue and on its campaign page, its row and card blinking; its Run page opens a dialog with what to do (Markdown and pictures) and the checks to tick or bypass with a reason, comments on each and on the whole, then **Done**, **Failed** or **Redo from** an earlier step |
| Take a run step by step | the **Step mode** of the Run page pauses after each step or at breakpoints: a banner per paused step with **Continue**, **Run again** and **Accept…**, its card blinking in the run graph; the breakpoints still to come listed above it; the same actions on the selected step of the running phase; **⏸ paused** in All runs, in the Queue and on the campaign page, the run's row and card blinking; the **Operator actions** list on the Run page; a **Breakpoint** box on any selected step, started or not, and the breakpoints the pipeline writes (`breakpoint: always` or `on_error`), tagged on the step cards |
| Follow requirements coverage | the **Requirements** tab of a run, the **Requirements** section of a campaign run and its report, and the **Requirements** subtab of Datapacks (section 10.3): statuses per requirement and per test, matrices both ways, links to the requirements, runs and exploit reports |
| Review results | **Accept**, **Reject** or **Comment** a check, a step or the verdict on the Run page; its **Review** tab: the journal, Revoke, Reapply from the earlier attempt, Sign off, Reopen; the campaign page's Review section; the verdict as reviewed (✎) and the raw one everywhere (section 10.5) |
| Bind failures to issues | ◉ **Issue…** beside each failure of a run: a new issue pre-filled (GitLab, GitHub, Jira, Redmine) or an existing one; its known issues beside it, an **Issues** tab; the **Issues** subtab of Datapacks; ◉ per requirement (section 10.6) |
| Share a test plan | **Test plan…** on the Datapacks page, beside **Generate…**: tick its sections, **Open** it or **Download** it (its SHA-256 shown, to send with it), before any datapack is generated |
| Export a report | **Report…** on the Run page: tick its sections (collapsed or not, their options), **Open** it or **Export** it (its SHA-256 shown once ready). **Export** on a campaign page: synthetic or complete. With or without the results zips, a progress bar and Cancel, then the download; a top-bar badge while exports run |
| Manage and monitor the queue | queued datapacks in order, with priority (editable), age and what each waits for; cancel |
| Monitor running datapacks | the pipeline as a graph of phases, sub-pipelines and steps, with live states and logs, each phase's finally steps in a lane of their own after its steps, and the comment cards of each phase (read-only, in their color, under its frame, a pinned one naming its step and linked to it by a dashed line) and of each sub-pipeline (at the bottom of its frame); cancel and kill, re-post an ended run, or run an ended run of a campaign again (its earlier attempt kept); a click beside the steps closes the details of the step picked; a running `delay` step shows a bar and a countdown on its card, a `collect` (or `pull`) the bytes received out of the total; sub-pipelines are drawn as a stack of violet cards with a layers icon, apart from the steps and the dashed finally lane; **Edit** (Editor mode) opens the test definition of the run in the Editor when a tests repository still has it (as it is now); on its **Resources** tab, a component an operator keeps out says why after its state (**idle (maintenance)**, **idle (hold)**: red while idle), and the state of a component (idle, broken...) opens the Infra tab in a new browser tab on that component's probe report (what was tested, what it answered, why this state) |
| Access a datapack's contents | before the run (queued: inputs, definition, keys, baseline), during the run (inputs, outputs collected so far, logs) and after it (the results datapack): a file tree with viewers for text, YAML, CSV and logs, and downloads for the rest, large files included. A viewer shows the first 5 MB of a file, the rest not even downloaded (a data file of GBs opens at once): **Load 5 MB more** adds the next part, **Load whole file** the rest of a file of 50 MB at most; the viewer shows 50 MB at most, **Download** (or the Plot tab) is for the rest. A CSV table shows 1000 rows, **Show 1000 more rows** more of what is loaded. A JSON file gets a **jq expression** field: Enter filters the file with jq (jq 1.8, compiled to WebAssembly, run in the browser in a worker, stopped after 10 s), the result shown instead of the file, jq's message when the expression is wrong; jq reading the whole file, a file shown in part is loaded whole first (50 MB at most). The expressions that worked on a file are kept in the browser (localStorage, the last 20 for each file name) and offered on every file of the same name, of any run; **Forget** removes one. Its **?** button opens a jq cheatsheet: the expressions most needed on JSON files and on logs of one JSON value per line (read a field, keep the values matching a condition, lists, counting and grouping the lines with `[., inputs]`), each run with a click. The parts are HTTP range requests (`Range: bytes=a-b`, answered 206), files of a results zip or a generated datapack included. A file generated from a template lists the keys it used and the dictionary of each (from `datapack.yml`); each `{{ expression }}` output is underlined, and hovering it shows the expression and the keys it read (from the datapack's `values.json`, written since this was added: older datapacks have the list only). Text written by `{% if %}`/`{% for %}` alone has no hover, a loop variable shows its expression with no key, and a file changed by a postprocess or that a filter makes impossible to locate (such as `length` of a value) keeps the list only |

### 13.2 Editor mode

An optional mode of the same UI, enabled with `server.editor` (on by default; it writes files in the workspaces, so turn it off on a server nobody should author tests on). It edits the YAML files the CLI tools read, and adds nothing the files cannot express: whatever it does can also be done with a text editor and git.

**Where it is.** Two entry points replace a separate Editor tab:
- **Datapacks** (top-level tab) lists the test definitions of the `server.workspaces` repositories, through an in-place
  session on each.
  - For the one selected it shows, read-only, in this order:
    1. its slots and input files: the stage slots and slots of its logical configuration, with their role, and under
       each slot its input files. Then, marked **missing**, any input its role requires that its configuration does not
       generate (an error to fix before generating);
    2. its criteria;
    3. its pipeline;
    4. its baseline: each dataset, the version in use, the versions its importer lists, and the dictionary key or file
       that writes it. A version is changed in the files in the Editor, or for one generation in **Generate…**;
    5. its dictionaries, with their keys;
    6. the requirements it covers.
  - **Generate…** runs the datapack tool on it; **Test plan…** gives its test plan (section 10.5).
  - **Edit**, beside it, opens that test definition in the Editor, and **Edit workspace files…** (in the workspace bar)
    the whole repository, each in a new browser tab.
  - The versions come from the importer's optional `listVersions()`: tags then branches of the remote for `git`
    (`git ls-remote`), the releases of the store for the toy-train importer.
- **Campaigns**, the second subtab of **Datapacks** (next to **Test definitions**), lists the campaign files of the
  repository (`*.campaign.yml`). For the one selected it shows:
  - its test definitions (configuration, priority, problems);
  - the datasets they import, with the version each one writes and the one the campaign pins (a dataset not listed in
    the campaign is a problem that blocks generating);
  - its routing tags, checked against the lab;
  - its **Keys**: one row per key its test definitions ask at each generation (`user_keys`), or that the campaign file
    pins (`keys:`, or the `keys:` of an entry for that one only). Keys are shared by name: one value for every test
    definition that asks it, a list of the choices they have in common (none in common is a problem).

  Its actions:
  - **New campaign…** writes a campaign file from the test definitions picked, listing the versions they write today.
  - **Generate and run…**:
    1. asks the keys that are not pinned (**Keys to give**: remembered in the browser for the campaign; with none
       remembered, a key starts from the value last given to it in the Generate form of one of its test definitions);
    2. generates every datapack (all or none), and lists them with their keys and conformity;
    3. posts them as one campaign run, then opens its page (section 10.2).
- **Workspaces.** The tests repositories are those of `server.workspaces`, plus those added from the Datapacks tab with
  **Add repository…**.
  - **Adding**: a git URL and a branch (required), with an optional name and the folder of the repository holding the
    datapack definitions. tsqd clones that branch only (`git clone --single-branch`) into
    `<storage.root>/workspaces/<name>`, and lists it in `<storage.root>/workspaces.yml` (URL, branch, folder, who added
    it and when; never credentials).
  - A URL holding a password or token is refused: credentials are typed in the dialog, used for that clone only, and
    never stored.
  - **Remove…** deletes such a clone and its editing sessions, only once it is clean (nothing not committed, no commit
    not pushed). A repository of `server.workspaces` is removed from the configuration instead (**Remove…** is greyed
    out for it).
  - **Download files** gives any workspace's folder as it is now, local changes included, as a zip without its git
    history.
  - These buttons, and **Edit workspace files…**, are under the details of the workspace picked, as they act on it
    only.
  - With the testsuit app's login on, a repository added is **shared** (an admin adds and removes it; everybody sees
    it) or **personal** (an editor adds it for themselves: only they and the admins see it, with the editing sessions
    on it, marked *personal · owner*; they and the admins remove it and download its files). Without login, every one
    is shared. See [README, Workspaces](../../../README.md#workspaces).
- **Local changes.** **Show changes…**, in the workspace bar when a workspace has local changes, lists what is not
  committed against its last commit, file by file with its diff.
  - **Download patch** gives them as a patch to apply at the root of the repository (`git apply`).
  - **Revert this file…** and **Revert all…** (each confirmed by a second click) put the files back as committed and
    delete new ones.
  - Commits are never touched there: the Datapacks tab is not a git client, and offers no merge, reset or branch
    handling (pull is fast-forward only).
  - When there are several, the workspace worked on is picked on the Datapacks tab (one card each: name, branch, URL),
    named in the Editor's session bar (with a switch to another one) and in the **Generate a datapack** dialog.
- **Changes made meanwhile** in a tests repository are followed as the Infra tab follows the lab files.
  - The Datapacks tab asks `GET /edit/repositories/<id>/status` every 2 s, and shows a banner when the files changed
    since it read them (another browser, a hand edit, a pull), with **Read them again**.
  - Its workspace bar (under the card naming the workspace, its branch and URL) shows the revision of the folder and its
    git actions.
  - When the folder has local changes or commits not pushed: **Commit and push…** (the Review and push dialog of its
    in-place session).
  - When a newer revision was pushed from the Editor (a scratch clone), or the upstream branch is ahead as last fetched:
    a chip, and **Pull…** highlighted. **Pull…** is always there (`POST /edit/repositories/<id>/pull`: fetch, then
    fast-forward only).
  - Local changes not committed stay as they are, unless upstream changed one of those files: then nothing is pulled,
    and the dialog says which files to commit and push, or revert, first.
- **Edit**, on the Infra tab (violet with a pencil, as the other Edit buttons that open the Editor), opens the lab repository in the Editor, in place.
- **Commit and push…**, on the banner saying the lab folder has local changes, reviews those changes and commits and
  pushes them through the in-place lab session.
  - It shows on every page, in Editor mode, on a branch or on a detached HEAD such as a tag. Without the Editor, the
    banner says to turn on `server.editor`.
  - It is the same dialog as **Review and push**, in the user's name, with their own credentials, used for this push
    only and never stored.

**Leaving a session**, with its back link or **Close**, returns to the tab it belongs to: Infra for the lab repository,
Datapacks for a tests repository. Leaving a lab session asks whether to reload the lab: from the folder as it is for an
in-place session, from the latest pushed commit (`tsq lab reload --pull`) for a scratch clone.

The Editor home (`#/edit`, linked as **Editing sessions** on the Configuration tab) still lists every session and can
open a scratch clone.

**Exploit.** A tab of its own when the Editor is on and the exploit mode of the testsuit app is off.

- With the exploit mode on, its own **Tools** tab serves instead: its subtabs **Criteria** (exploit_runner), **Plot**
  and the tools (Extract, Inspect...), with no criteria editor of its own (the criteria are edited on the Datapacks
  tab), and the data of the runs offered in their pickers.
- **Its Criteria subtab** runs exploit_runner on the tsqd host, as the exploit mode of the testsuit app does
  ([exploit README](../exploit/README.md#running-exploit_runner-from-the-web-ui)), with:
  - scenarios of the workspaces (scenario folders or files, or exploit_runner configurations);
  - dictionaries, and keys explored and set by hand (those the scenarios read and no dictionary gives a value, defining
    them nowhere or leaving them empty, are required);
  - data of the runs (`storage.runs`).

  Each run is kept in `<storage.root>/exploit/`.
- **Its Plot subtab** (`#/exploit/plot`) is the Plot page of the exploit mode
  ([exploit README](../exploit/README.md#plotting-data-by-hand-the-plot-page)) on the same folders: the data of the runs
  (the **Runs** folder of its picker) and the workspaces, nothing else of the host.
  - A data file of a run, in its **Files** tab, gets a **Plot…** button opening it there in a new browser tab, added to
    the data sources with its fields shown (plotted at once when it has 3 fields or fewer, its times left out).
  - A small one (3 fields or fewer, its times left out, of 2 to 100k values) is also plotted right in the file viewer,
    a quick look above its text. This is for a file the data loaders read (their registry, the formats of plugins
    included), once its loader lists its fields; for a run past its retention too, the Files tab unpacking its results
    zip again (section 10.1).
  - The files of a datapack just generated (the **Generate a datapack** dialog) get it too: the file is extracted from
    the zip first, under `<storage.root>/plot/datapacks` (kept a day).
  - The fields loaded for plotting stay in tsqd's memory so that a figure redraws fast, 2 GB of them at most (the
    oldest go first). A field of a data file of GBs is loaded again when it is plotted after others.

**Room to work.** On a small screen the side panels give their room to the form.

- The file tree, the help and problems panel, and the list on the left of a form (stages and components, roles and
  classes, configurations and slot classes) each collapse to a thin rail (« in their corner). » or a click on the rail
  opens them again.
- Each one's choice is remembered in the browser. With none, the help and problems panel starts collapsed below 1250 px
  wide, the file tree below 1100 px, and a form's list below 1200 px.
- The session bar shows the files changed in the session (and not pushed, for a scratch clone) as a warning.

**Configuration.** The settings in use, each with where its value comes from (`GET /config`, as `tsq config`), then the **Plugins** of tsqd (`GET /plugins`, `testsuit.plugins.plugins_report()`): each one found (an entry point of the group `testsuit.plugins`, `TESTSUIT_PLUGINS`, or `plugins` of `[sequencer]`), its package and version, whether it loaded (else the error), and what it registered while it loaded, by kind (data file formats, mexploit criteria, datapack importers, step types...). A plugin installed or declared after tsqd started is listed as *not loaded*. In the testsuit app, those of tsqd and those of the app's own process are one table, by plugin name (all its sources), with a status per server only when they differ.

**Where it works.** An editing session works either in place, on the folder of the repository being edited (the lab repository, or one of `server.workspaces`), or in a scratch clone of it, on the branch it was opened on, so that a half-done change never reaches the running lab. On the Editor home, `in place (no clone)` is ticked by default; untick it for a scratch clone. `POST /edit/sessions` clones unless it is given `"local": true`.

**In place.** A session that edits the folder itself:
- The files are saved where the sequencer reads them. A lab change still applies only on **Reload**; a test definition is used the next time a datapack is generated.
- The folder need not be a git work tree. When it is, the session works on the checked-out branch, and review and push
  commit and push only the edited folder, in the user's name: other changes of that working copy are left alone.
  - **From a detached HEAD** (a lab checked out on a tag, as `require_tag` wants it), the changes are committed on top of
    that commit and pushed to the upstream default branch: `origin/HEAD`, else `main` or `master`, else the only branch
    fetched (as in a clone of one branch such as `git clone -b lab --single-branch`; the fetch refspecs are followed).
  - The Review and push dialog says so, and the folder stays detached, on the pushed commit (on the new tag, when one is
    pushed with it).
  - When that branch moved past the commit, the push is refused, and **Rebase on the latest revision** replays the
    changes on it first.
- Rebase replays the working copy's own commits on the upstream branch; it never drops them.
- **Pull…**, in the session bar of a workspace session (scratch clone or in place, on a branch), brings the session to the latest commit of its branch: it fetches with the user's credentials (optional, for this fetch only), then puts the changes not pushed on top (`POST /edit/sessions/<id>/rebase`, the same as **Rebase on the latest revision**); where upstream changed the same lines, the files are left with conflict markers to fix. The open file then says it was changed elsewhere, and offers to load it. The Datapacks tab has its own **Pull…** for the workspace's folder (below).
- One in-place session per repository at a time; opening it again returns the same session. Closing it keeps the files.
- Several browsers can share a session (an in-place one always is), with no user accounts: each save names the version of the file it started from, and is refused when the file changed since (another browser, a pull, a hand edit). The Editor also looks at the version of the file it shows every 2 s. Either way it saves nothing more and asks which version to keep: **Load that version** (the changes not saved are dropped) or **Overwrite it with mine**.

**Lab inventory.**
- Forms for stages, ad hoc components and their variables, with a YAML view next to them.
- **Roles** and **Components** views of a library file:
  - a role lists its commands with what each does, its parent's commands and the hosts that take it;
  - a component shows each implementation with the component it comes from, its status probe and self-test, and the
    hosts extending it;
  - renaming one makes the inventories and the other library files of its folders follow;
  - a command a component implements itself can be copied or moved to another component of the session's library files
    (written there with its comments kept), or copied to the same component under another name. When the target
    already has one of that name, the copy takes a free name (`stop_2`) unless the user chooses to replace it.
- Helpers: when creating a host, the roles it can take (those of the stage first) and the components it can extend; its resolved commands, each with where it comes from and an **Override** button that copies the implementation in use into the host's own `tsq_commands` to edit it (**Implement** for a command of its role it does not implement); its own implementations list only those it overrides; the stage types; host reachability on demand.
- Every change is validated like `tsq lab reload` and refused if invalid.
- A library file lists its roles and classes as cards: name, what it extends, the start of its description, the commands of a role and the hosts taking it, the roles of a class and the hosts extending it.
- Where a command, a status probe or a self-test check is inherited, the class (or host) it comes from is a link that opens that class on the command, to edit it there. An own command of a class that one of its roles lists says **for role** and links that role; **defined here** is left for those no role lists.

**Datapack definitions.**
- Create a test definition and its setup in one of the `server.workspaces` repositories, or start from an existing one.
- Helpers: the stage types and roles of the lab; the slot classes; input files by method (template, copy, generate), with a preview of a rendered template.
- **Generate** runs the datapack tool on the server, as `datapack <testdef>` would. The UI shows the generated contents
  and baseline, and can post the datapack to the queue at once.
  - **Keys set by hand** gives values for this generation only (`datapack --set`).
    - Each row says whether it sets a key no dictionary defines (the datapack stays conform) or overrides a defined one
      (the datapack is non-conform), with the value it replaces and the dictionary it comes from.
    - They are remembered in the browser for each test definition. One with none remembered starts from those set the
      most recently for another test definition of the repository.
    - The undefined keys that its templates (after a failed generation) and the commands of its steps read come as rows
      to fill in.
  - **Keys to give** has a field for each key the test definition asks at each generation (`user_keys`: free text, or a
    list to pick from), remembered in the browser too. Generating waits until each is given. The test definition form
    declares them (**Keys given at each generation**).
  - **Baseline versions** lists each dataset of the baseline with the versions its importer lists.
    - A version picked there is used for this generation only (`datapack --dataset-version id=version`); nothing is
      written to the files. A version is changed in the files in the Editor.
    - One other than the version written keeps the datapack conform when it is a tag of its source (the importer
      confirms the imported data is that tag: a git tag, a release), and makes it non-conform otherwise (a branch, a
      commit).
    - Both are recorded under `versions_set_by_hand` in its `datapack.yml` and `baseline.yml`.

**Pipelines.** Create a pipeline or update an existing one, in a test definition or in a shared sub-pipeline file (`pipeline.include`, section 8.4):
- a graph view of phases, sub-pipelines and steps, where `needs` are the edges: add, remove and connect steps, group steps into a new sub-pipeline, or expand a `uses` step to see its steps;
- the phases listed in the order they run (each after the phases it needs), reordered by dragging one (or **◀ earlier** / **later ▶**): when each phase runs after the one before it, `needs` follow the new order; otherwise a move putting a phase before one it needs is refused;
- a palette of what a step can do on each slot, built from the commands its lab role offers, with the implementation of each bound host (`deploy`, `start`, `ready`, `install`...), plus `run`, `python`, `http`, `delay`, `wait_for` and the plugin step types; the resources of each phase are proposed from the setup's stage slots and slots;
- a form per step for its options (`timeout`, `expect`, `if`, `retries`...), with the YAML view kept in sync; on a `do:` step, **Command details…** shows the command of each of its slots: what their role offers, and how each lab component that can be bound implements it (what it runs, its defaults, where it is defined, its comments), each with **Edit**, opening the lab in the Editor on that command;
- comment cards (section 8.3), like sticky notes on the graph of a phase or a sub-pipeline:
  - **comment** in the palette (*anywhere*) adds one in the middle of the graph shown;
  - a click selects it and edits, in the panel on the right, its text (Markdown), its width, its color (a swatch per
    named color, or any other one) and the step it is pinned to (**Pinned to**, or nothing for a free card; the card
    stays where it is);
  - dragging it moves it (its `x`/`y` are written in the file, from its step when it is pinned); Delete, or **Delete**
    in its panel, removes it;
  - a card pinned to a step that is deleted stays, free, where it was. One pinned to a step that is renamed follows the
    new id, and one pinned to steps grouped into a sub-pipeline is pinned to the `uses` step that replaces them;
  - they are never run. The run page (and the pipeline preview of the Datapacks tab) shows the cards of each phase under
    its frame and those of each sub-pipeline at the bottom of its frame, read-only, in their color, a pinned one naming
    its step;
- validation as `tsq validate` (cycles, unknown ids, components outside the phase), and a flattened view of the whole pipeline with every command expanded for the chosen setup configuration.

**Criteria.** The criteria of a test definition (its mexploit scenarios, `criteria/<name>/*.mexploit.yml`) and their
unit tests (`criteria_utests/<name>/utests.yml`) open in the criteria editor. It is the same one the exploit mode of the
testsuit app serves on a folder
([exploit README](../exploit/README.md#the-web-ui-the-exploit-mode-of-testsuit-and-the-sequencers)).

- Open it with **open the criteria editor** in the **Criteria** section of a test definition on the Datapacks tab (the
  criteria its exploit steps check, per step with the data each reads, the last result of their unit tests, and the
  scenarios no step uses), or **Open in the criteria editor** on such a file in the Editor.
- It completes and checks the scenarios as they are typed, with the keys of the test definition.
- It runs their unit tests on the tsqd host (one `mxp` process per case).
- Its changes are saved in the session and pushed with the rest.

**Help while filling the files.** Defining roles, components, inventories, pipelines and templates takes knowing a lot of names, so every form helps with them:
- each field shows its help in the panel on the right when pointed at or focused, starting with the name of its key in the YAML file (`tsq_label`), written from the same JSON Schemas the YAML view uses (`editor_schemas.py`);
- every name field proposes the values that make sense where it is, each with what it is: the roles with their commands and users, the components a host can extend, the roles of the stages of a type, the stage types with the stages that have them, the commands a step can run on the components it targets (with the role that offers each command), the keys a template can use with their values and the file each comes from;
- what the tests ask of the lab and the lab does not have yet (a role, a stage type) is listed in the inventory form and offered when creating a component;
- wizards start from what exists: a new stage slot copies another with its slots renamed; **Add from the lab** creates a setup's slots and slot classes for every role of a stage type; a new test definition comes with a pipeline that deploys, starts and waits for each slot of its setup configuration in the order of their `needs`, and stops and collects them in `finally`;
- in a form field whose value is rendered with keys (a command, a delay, a timeout, a file to wait for, a step's target...), typing `{{` opens the keys available there, with a quick search: the run-time keys (`component.*`, `run.*`, `params.*`...) and, in a test definition's pipeline, its datapack keys with their values and files. A key the list does not know can still be written as typed;
- the YAML view has completion and hover help from the schemas (monaco-yaml) and the server's problems as markers; templates complete the datapack keys after `{{` and show a preview rendered for a component.

**Applying a modification.** The same for the three kinds of edits:
1. The UI shows the diff against the branch and asks for a commit message, and optionally a tag.
2. It asks the user for git credentials to push: a username with a password or access token, or the passphrase of an
   SSH key.
   - They are used for this push only, kept in memory for the time of the request, and never stored or logged.
   - The UI always asks for them, and tsqd refuses a push (and its tag) without them. It never pushes with tsqd's own
     credentials, nor through an ssh-agent or a credential helper of its account.
   - A `url.<base>.insteadOf` or `pushInsteadOf` rule of git's configuration (one that puts a token of tsqd's account
     or of the host in the URL) does not apply to these pushes, pulls and clones: the remote's URL is used as
     configured, the rest of git's configuration (proxy, certificates) as is.
   - A rule rewriting the whole URL, or a remote URL holding a password or token itself, is refused with what to
     remove.
   - The commit author is the user, not the sequencer.
3. It commits and pushes. If the push is rejected (the branch moved meanwhile, or the credentials lack the right), nothing is applied: the UI shows why, and the user can rebase on the latest revision and try again.
4. Nothing is reloaded at this point. For the lab, the UI shows that a newer configuration exists (its commit, tag and author) next to the one in use, with a **Reload** button. Reload is `tsq lab reload --pull` on that revision (section 6.1): it fetches it into the lab folder, validates it, and applies it to the next activations. Datapack definitions are not loaded by the sequencer at all: they are used when a datapack is next generated from them.

**Access.** Without the testsuit app's login, the kernel has no access control (SQ-22): with the Editor enabled, the UI should then sit behind a reverse proxy with authentication. With it (`[auth]` of `testsuit.toml`, [README, Login and app roles](../../../README.md#login-and-app-roles)), every route of tsqd checks the user's OIDC access token and app role (guest, editor, admin) itself.

**GitLab runner (future).** gitlab-runner's **Custom executor** turns the sequencer into a GitLab runner without implementing the runner protocol:
- `config` declares the builds dir;
- `prepare` checks that `tsqd` is reachable;
- `run` executes the job script, which builds the datapack (`datapack testdef.yml`) and calls `tsq submit --wait --follow`, so the run log becomes the job trace and the verdict becomes the job status;
- `cleanup` cancels the run if the job was cancelled.

Results zips become job artifacts. Runner tags can name stage types, and CI variables can set the priority.

**Auth.** Optional OIDC login ([README, Login and app roles](../../../README.md#login-and-app-roles)): the testsuit app logs users in and passes their access token on; tsqd checks it on every route (signature against the provider's keys, issuer, audience, expiry), with three app roles mapped from OIDC roles. Off, the kernel has none (single-team lab, behind the lab network or a reverse proxy). `tsq` sends `$TSQ_TOKEN`.

## 14. Building blocks and dependencies

Checked against every requirement on 2026-10-23: [benchmark](benchmark.md#6-last-check-2026-10-23), section 6.

| Layer | Choice | Why | Alternative |
|---|---|---|---|
| Language | Python ≥ 3.10 | same as testsuit; reuse of datapack, exploit_runner, plugins | - |
| Schemas | Pydantic v2 | validated YAML, JSON Schema for editors and the UI | jsonschema |
| Templates | Jinja2 3.1 (`testsuit.datatools.datapack.templating`) | one syntax for datapack, dictionaries, lab components and pipeline | - |
| Lab inventory | Ansible YAML inventory format, own loader | standard topology format, Ansible optional | own schema |
| Concurrency | asyncio | DAG execution, state probes, timeouts, cancellation | anyio |
| SSH, SCP, SFTP | AsyncSSH | async, pure Python, signals, keepalive, `~/.ssh` keys and agent | Fabric / Paramiko |
| Remote process control | `setsid` + pid file per step (systemd units through a component's own commands) | kill whole trees, nothing to install on the targets | `systemd-run --user`, tmux |
| State store | SQLite (`sqlite3`, standard library), WAL mode, locks taken in one `BEGIN IMMEDIATE` transaction | queue, locks, states, history; zero administration; shared by `tsqd` and `tsq run --local` | SQLAlchemy, for Postgres later |
| API | FastAPI + uvicorn, SSE | REST + OpenAPI for UI and CI | Flask |
| CLI | argparse (like the other testsuit tools), plain text tables, requests | consistent with existing CLIs, no new dependency | rich, Typer |
| CI integration | gitlab-runner Custom executor | official runner, no protocol to implement | - |
| DAG ordering | `graphlib.TopologicalSorter` (standard library) | cycles detected, ready steps in order | networkx |
| Git (lab folder, Editor) | the `git` command (subprocess) | git state, scratch clones, commit and push with per-push credentials (`GIT_ASKPASS`, `SSH_ASKPASS`) | GitPython, pygit2, dulwich |
| YAML written back | ruamel.yaml (already a dependency) | keeps comments and key order when the Editor saves a file | - |
| Large results | `zipfile` (zip64, files streamed from disk), BagIt `fetch.txt`, Starlette range requests | results zips beyond 4 GB without loading them; downloads that resume | `stream-zip` |
| UI and Editor (separate build, `ui/`) | React 19 and Vite, React Flow (@xyflow/react) with ELK.js, Monaco with monaco-yaml, jq-wasm | pipeline graph, YAML with schema completion and validation, diff view; jq filters on the JSON files; forms written for each file kind, with help and choices from the JSON Schemas | htmx with server templates, for a lighter monitoring-only UI |
| Authentication | optional OIDC login of the testsuit app (`[auth]`), or a reverse proxy (for example oauth2-proxy) | app roles guest, editor, admin, checked by testsuit and by tsqd on every route | - |
| Optional backends | ansible-runner, labgrid, Jumpstarter; OpenHTF as a step type for measurements with instruments | as plugins only | - |

New dependencies go to an optional extra, `testsuit[sequencer]` (`asyncssh`, `fastapi`, `uvicorn`, `python-multipart`), so datapack and exploit users are not affected. Jinja2, Pydantic, PyYAML and requests are already dependencies; Server-Sent Events are a plain streaming response.

## 15. Package layout

```
src/testsuit/sequencer/
  README.md, benchmark.md
  util.py             # durations, sizes, Jinja2 rendering of commands (StrictUndefined, native values)
  config.py           # the [sequencer] settings of testsuit.toml: defaults, sources
  inventory.py        # Ansible-format loader, variable precedence, stages, ad hoc components, roles
  library.py          # lab roles and components, 'extends' chains, command resolution (7.4)
  registry.py         # plugin registrations: transports, roles, components, state probes, step types, ready checks
  lab.py              # lab folder git state, inventory reload, pull with rollback
  model.py            # pydantic: pipeline, sub-pipelines, phases, steps; resources needed; flattening, validation
  intake.py           # verify zip, unzip, load the embedded definition and context, check against the lab
  store.py            # SQLite: runs, campaign runs, locks, resources (state, maintenance, hold), usage, events
  campaigns.py        # campaign runs: their runs at a glance (earlier attempts of re-runs), verdict, synthetic report
  issues.py          # issues bound to results (10.6): bindings, known issues, drafts, the tools' issues cached
  review.py           # reviews of results (10.5): the journal, its rules, the run as reviewed, the exploit report overlay
  runreport.py        # the report of one run, as reviewed
  reportlinks.py      # where report links lead: the sequencer, or the pages of an exported report
  export.py           # exported reports: synthetic, complete (one HTML file or a zip), logs trimmed, file previews
  runreport.py        # the report of a run, made of its sections; reportsections.py: which, in what order, options
  reportparts.py      # its configuration diagram and table, issues, baseline with local changes, files and checksums
  exploitstep.py      # the exploit action: criteria of a pipeline, exploit_runner on outputs of the run
  manualstep.py       # the manual action: its checks and pictures, the operator's answers
  scheduler.py        # binding, backfilling, aging, queue order
  monitor.py          # state probes, expected vs probed state, platform self-test (7.5, 7.6)
  engine.py           # steps (run, do, delay, wait_for, manual, push, pull, plugins), step DAG, retries, finally
  sequencer.py        # intake, scheduling loop, run lifecycle, per-phase locking, abort, restart recovery
  results.py          # results datapack, large files, fetch.txt
  transports/         # local, ssh (AsyncSSH, SFTP), process groups and pid files
  api.py              # FastAPI app: the REST API
  editor.py           # Editor mode: sessions on scratch clones or in place, file kinds, checks, helpers, generate, push, rebase
  editor_api.py       # its REST routes (server.editor)
  editor_schemas.py   # JSON Schemas of the files, with help, filled with the lab's choices
  yamledit.py         # YAML written back keeping comments, key order and layout
  daemon.py           # tsqd entry point
src/testsuit/app/      # the testsuit app: testsuit command, testsuit.toml, its server (UI, /seq/ passed through), the tsqd it starts; ui/: the built web UI (not in git)
  gitlab/             # Custom executor scripts (config, prepare, run, cleanup)
src/testsuit/cli/tsq.py
src/testsuit/issues/   # issue trackers: issues.yml, the gitlab, github, jira and redmine backends, issues about results (10.6)
src/testsuit/datatools/datapack/   # + generators.py (5.1), component needs (5.2), baseline.py (5.3)
ui/                    # web UI sources (React, TypeScript): npm run build writes src/testsuit/app/ui
  src/pages/           # queue, runs, run (pipeline graph, logs, files), lab, configuration
  src/editor/          # sessions, forms per file kind, pipeline graph editor, templates, wizards, push
  e2e/smoke.mjs        # every page and editor view rendered in a headless Chrome against a running tsqd
docs/diagrams/         # the figures of this document: PlantUML sources (*.puml), rendered SVG, render.sh
```

Tests (`tests/sequencer_t.py`):
- end-to-end runs on a bench of local processes: verdicts, queue and parallel stages, backfilling, cancel, kill, self-test failure and requeue, maintenance, restart recovery, shared locks between `tsqd` and `tsq run --local`;
- `tsqd` on a free port, driven by `tsq` (`submit --follow`, files with range requests, stages, self-test);
- the ssh transport against an in-process AsyncSSH server (commands, SFTP, killing a process tree);
- issues (`tests/issues_t.py`): `issues.yml` (its classes, variables and filters; `tickets.yml` still read), the GitLab, GitHub, Jira and Redmine backends against a fake server (tokens masked), drafts and fingerprints, requirements named by issues, bindings and known issues on the sequencer, `tsq issue`, the Editor's pages of issues;
- reviews and exports (`tests/review_t.py`): the review rules and their effect on steps, verdicts, campaign runs, reports and coverage, sign-off, reapply on a re-run, the synthetic and complete exports, export jobs and their progress events, log trimming, `tsq review` and `tsq export`;
- run reports (`tests/runreport_t.py`): picking and folding sections, the configuration, baseline (the lab's local changes) and files sections, exports holding only the pages asked, the SHA-256 of an export;
- test plans (`tests/testplan_t.py`): the sections of a test definition's plan, picked and folded, its checks and problems, and its routes (its SHA-256 header; `ui/e2e/smoke.mjs` downloads it from the dialog);
- the Editor (`tests/editor_t.py`): comment-keeping YAML edits, sessions on clones of a bench repository with a bare upstream (checks, palette, flattened pipeline, keys, template preview, generate, push with a tag, a rejected push then rebase, an invalid lab refused), and its REST routes;
- the web UI (`ui/e2e/smoke.mjs`, CI job `ui`): typecheck, build, and every page and editor view rendered without error against `tsqd` on the emulated toy train;
- still to do: an end-to-end run of `examples/toytrain` in emulated mode (section 6.2), once host builds of the toy-train applications exist (the release store only holds placeholders).

## 16. Implementation plan

Steps 1 to 10 are done (section 18).

1. **Datapack refinements**: `method: generate` with registered generators, component `needs`, and the baseline with its check against an expected baseline. Small, independent, testable on their own.
2. **Models and validation**:
   - `testsuit.toml` and the lab folder's git state;
   - Pydantic models for the lab inventory, roles and components, resources needed, pipeline and sub-pipelines;
   - `tsq validate` printing the binding candidates and every command fully expanded (the main debugging tool for YAML authors).
3. **Local runner**: `tsq run --local` with the engine, the `linux_system` component and the `local` and `ssh` transports, one run at a time, file locks per component. Already usable on one stage, and enough to run the emulated toy train (section 6.2), together with a host build of the toy-train applications and simulations.
4. **Daemon**: SQLite store, priority queue, binding, backfilling, atomic locking, REST API, CLI as a client.
5. **State monitoring and self-test**: status probes, expected vs probed states, `wait_for: state`, availability, self-test before each run.
6. **Robust abort**: systemd-run/setsid process control, kill, restart recovery.
7. **Results**: phase `inputs`, streamed collect, results datapack with large files, exploit_runner as a pipeline step.
8. **Plugins**: transports, roles and components, state probes, step types, ready checks; ansible and labgrid adapters if needed.
9. **GitLab Custom executor** scripts.
10. **UI** (separate, later): monitoring and datapack contents first, then the Editor mode.

## 17. Open points

Defaults are proposed for each; none blocks the start.

1. **Shared lock mode.** Default: `exclusive`; `shared` only for components declared passive (clock, monitoring). Should a switch be `shared` (traffic of several stages) or `exclusive` (configuration pushed per run)? Proposed: `exclusive` when a pipeline deploys its configuration, `shared` otherwise.
2. **Preemption.** Default: none, a running datapack is never interrupted by a higher-priority one; priority only orders the queue.
3. **Reservation of later phases.** Default: resources are locked phase by phase; `reserve: all` holds all of them from activation.
4. **Recovery of broken components.** Default: a component becomes available again as soon as its probe reports a healthy state; `tsq maintenance` keeps it out until `tsq resume`.
5. **Large outputs.** Default: `large_files.mode: zip`, one self-contained results zip; `external` is opt-in for labs whose captures make archives impractical.
6. **Self-test failure.** Default: the run goes back to the queue (up to `max_attempts`). The alternative, ending the run in `error` at once, suits labs with a single stage of each type, where requeueing only delays the failure.

## 18. Implementation status

Where the code differs from this document, and why:

| Topic | In the code | Why |
|---|---|---|
| Local runs | `tsq run --local` uses the same SQLite store as `tsqd` (not file locks), and only runs its own datapack | one arbiter for the locks, so a dev run and the daemon never take the same stage |
| Remote processes | `setsid` + pid files, no `systemd-run` (section 11) | works on any Linux target, including the emulated toy train; a component can still use systemd through its own commands |
| Store | `sqlite3` from the standard library, no SQLAlchemy | the schema is five tables; one less dependency |
| Results | `storage.results/<run>/<datapack>_results.zip` | the same datapack can be submitted several times |
| Pid files | `<remote_root>/.tsq/<run>/<concrete component>/` | components sharing a remote root (emulated mode) keep their states apart |
| Steps without a component | run on the sequencer host, in the run folder | used for checks between steps; the analysis itself stays a component (`role: sequencer`) |
| `finally` steps without `needs` | run in the order written: each after the one before it, unless that one already waits for it (through its `needs`), then it runs first | a `kill` before a `collect` is the usual intent; a step never waits for a step that waits for it |
| Abort | `cancel` runs `stop` on every component with a live process of the run, then `kill`; `kill` runs `kill` at once; then the current phase's `finally` | a detached process counts as running even when its step is done |
| Editor saves | every change is saved in the session's clone as typed, valid or not, with its problems listed; an invalid lab is refused at push | a half-typed file is a normal state while editing; the clone never reaches the running lab |
| Editor forms | written for each file kind, not generated from the schemas (react-jsonschema-form) | the help needs the lab's names in context: types with their commands, roles per stage type, commands per component |
| Generator scripts (5.1) | get every resolved key in their JSON file, so no key is recorded for them in `datapack.yml` | only a registered generator's reads can be tracked |

The main operations are in the [cheat sheet](#annex-a-cheat-sheet).

Not done yet:
- `collect` resuming an interrupted transfer, checksums computed during the transfer, and `collect: {max_size}` (`include` and `exclude` work);
- the `http` transport;
- the end-to-end emulated toy-train run in CI (section 15).

## Annex A. Cheat sheet

The main operations, on the [toy-train example](../../../examples/toytrain/README.md) in emulated mode (section 6.2): every component is a local process, so this runs on any Linux host. Commands run from `examples/toytrain`; `TESTSUIT_CONFIG` saves giving `--config testsuit.dev.toml` to each of them. On the lab, the configuration is `/etc/testsuit/testsuit.toml` ([testsuit.lab.toml](../../../examples/toytrain/testsuit.lab.toml)) and the setup configuration is the test definition's own (`sim_bench`).

**Install** (from the root of the repository):

```bash
(cd ui && npm ci && npm run build)            # the web UI (Node 22), served by tsqd; skip it for the CLI only
pip install -e ".[sequencer]"                 # testsuit with tsq and tsqd
pip install -e "examples/toytrain[test]"      # the toy-train plugin: importer, criteria, formats
cd examples/toytrain
export TESTSUIT_CONFIG=$PWD/testsuit.dev.toml
tsq config                                    # every setting, and where it comes from
tsq lab status                                # inventory, git state of the lab folder, stages, components
```

**Build a datapack**, then check it against the lab:

```bash
datapack datapack/testdef/front_contact/testdef.yml --setup-config emulated --nocheck   # zip in .work/datapacks/
ZIP=$(ls -t .work/datapacks/toytrain_front_contact_*.zip | head -1)
datapack --verify $ZIP                        # checksums
datapack --check-baseline baseline_expected.yml $ZIP   # conformity (a --nocheck datapack is not conform)
tsq validate $ZIP                             # binding, phases and every command, fully expanded
tsq validate datapack/testdef/max_speed/testdef.yml --setup-config emulated   # straight from a test definition
tsq files $ZIP data/pilot/input               # browse its contents
```

**Start the daemon** (REST API on `listen`, here 127.0.0.1:8640; OpenAPI at `/docs`):

```bash
tsqd &                                        # or: tsqd --config testsuit.dev.toml --log-level debug
tsq components                                # monitored state, lock mode, holder
tsq selftest                                  # self-test of the whole lab, or: tsq selftest train_emu
```

**Post a datapack and follow it:**

```bash
tsq submit $ZIP --priority 70 --follow        # steps and logs live; exit code 0 succeeded, 1 failed, 2 error
tsq submit $ZIP --baseline baseline_expected.yml --wait   # quiet, the verdict as exit code
tsq submit $ZIP                               # just queue it
tsq queue                                     # waiting runs, priority, what each waits for
tsq priority <run> 90                         # a queued run's priority
tsq runs [--state running]                    # runs, newest first (a unique prefix of a run id is enough)
tsq show <run>                                # state, binding, verdict, every step
tsq logs <run>                                # steps and their logs; one log: tsq logs <run> --step test_run:up.start_tm -f
tsq cancel <run>                              # stop commands, then kill, then finally (collect)
tsq kill <run>                                # kill at once, then finally
tsq repost <run>                              # an ended run back in the queue, its outputs cleaned
```

**Run a campaign** (section 10.2): every test definition, the same dataset versions, one campaign run:

```bash
datapack datapack/campaigns/toytrain_emulated.campaign.yml --nocheck   # one folder in .work/datapacks/
tsq submit-campaign $(ls -td .work/datapacks/toytrain_emulated_* | head -1) --wait   # exit code: the worst verdict
tsq campaigns                                 # campaign runs, newest first
tsq campaign <id>                             # its runs: verdict, checks, first failed step
```

**Without a daemon** (one datapack in the foreground, same storage and locks):

```bash
tsq run $ZIP --local --follow
```

**Results:**

```bash
tsq files <run>                               # run folder: data/<slot>/{input,output}, logs/, run.yml, selftest.yml, baseline.yml
                                              # (past retention: unpacked again from the results zip, kept another period)
tsq files <run> data/telemetry/output/telemetry.csv --get
tsq files <run> --results --get               # the results zip (<run>_results.zip)
datapack --verify <run>_results.zip
```

They are kept in `storage.results/<run>/<datapack>_results.zip`, with `_NONCONFORM` when the baseline does not match.

**Web UI** (section 13.1): build it once, then start the testsuit app, which starts its own tsqd (stop the one started above first, or it is used as it is):

```bash
(cd ../../ui && npm ci && npm run build)      # once, Node 22: builds the UI into src/testsuit/app/ui/ (already done by Install above)
testsuit --config testsuit.dev.toml &         # tsqd on its [sequencer] settings (Editor on) and the exploit mode on datapack/: opens http://127.0.0.1:8650/ui/
testsuit status                               # its modes, the state of its tsqd; testsuit stop stops both
(cd ../../ui && TESTSUIT_URL=http://127.0.0.1:8650 npm run dev)   # UI development: hot reload on http://127.0.0.1:5173, API proxied to testsuit
(cd ../../ui && TESTSUIT_URL=http://127.0.0.1:8650 npm run e2e)   # every page and editor view rendered in a headless Chrome (CHROMIUM=<path> if needed)
```

On the lab, `testsuit.toml` turns on the sequencer mode (`modes = ["sequencer"]`, its settings in the `[sequencer.*]` tables: [testsuit.lab.toml](../../../examples/toytrain/testsuit.lab.toml)) and its one port is put behind a reverse proxy with authentication.

- **Runs** (subtabs **Queue** and **All runs**; the tab opens on **All runs** when no run is waiting or running) and **Infra** (the lab): post a datapack, follow a run on its pipeline graph with live states and logs, browse its files; hold, maintenance, self-test and reload buttons. A small warning tag on the Infra tab's icon says that a component (not in maintenance) is in an unexpected state: broken, offline, in error, or another state than the one its inventory expects; pointing at it names them.
- **Editor** (`server.editor: true`; section 13.2): open a session on the lab or on `datapack/`, edit the inventory, lab roles and components, setups, test definitions, pipelines and templates in forms with their help on the right, then **Generate a datapack** to try the change and **Review and push…** to commit it in your name.

**Lab operations:**

```bash
tsq maintenance train_emu --note "rewiring"   # out of scheduling; tsq resume train_emu brings it back
tsq hold calc_tm                              # keep a component for yourself; tsq release calc_tm
tsq release train_emu                         # also frees a lock left by a run (audited)
tsq lab reload                                # re-read the inventory; --pull [<rev>] fetches the lab repository first
```

The example's release store only holds placeholders of the toy-train applications, so until host builds of them exist, a run of these datapacks stops at the self-test (the simulation is not installed under `~/.toytrain-emu/sim/venv`) or at the first `start`, with verdict `error`. Everything above still works on it, results included.
