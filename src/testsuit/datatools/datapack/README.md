# datapack: test inputs, generated and packaged

The `datapack` command turns a **test definition** into a **datapack**. A datapack is a zip that holds the input files of every slot the test needs, generated from templates, imported datasets and YAML keys, plus a record of where each one comes from. It is self-sufficient: running it, by hand or with the [test sequencer](../../sequencer/README.md), needs nothing but the zip.

[examples/toytrain/datapack](../../../../examples/toytrain/datapack) is a complete example: a setup with three calculators and two simulations, and two test definitions.

## Usage

### Build a datapack

```sh
datapack testdef/max_speed/testdef.yml
```

| Option | What it does |
|---|---|
| `--nocheck` | Accept test definition and setup folders that are not a clean git tag, and datasets whose version cannot be confirmed. The datapack is named `..._DRAFT` and is not conform. |
| `-o, --output-dir DIR` | Where to write the zip (default: the key `datapack.output_dir`). |
| `-c, --setup-config NAME` | Use another configuration of the setup than the test definition's `setup_config`, for example to build the same test for another platform (`--setup-config emulated`). |
| `--lenient` | Skip, with a warning, the inputs whose source is missing or empty (implies `--nocheck`). The skipped inputs are listed in `datapack.yml`. |
| `--set KEY=VALUE` | Set a key by hand for this build, over the dictionaries (repeatable; `a.b=value` for a nested key). Setting a key no dictionary defines keeps the datapack conform. Overriding a defined key makes it non-conform (section [Keys set by hand](#keys-set-by-hand)). |
| `--dataset-version DATASET=VERSION` | Import a dataset in this version for this build, instead of the one the setup writes (repeatable). Nothing is written to the files. A version other than the written one keeps the datapack conform when it is a tag of the source (the importer confirms it: a git tag, a release), and makes it non-conform otherwise (a branch, a commit); it is recorded under `versions_set_by_hand` in `datapack.yml` and `baseline.yml` (`dataset_versions={...}` from Python, **Baseline versions** in the Generate dialog). |
| `--baseline EXPECTED` | Compare the new datapack with an expected baseline and report each difference (section [Baseline](#baseline)). |

The contents are also left unzipped in `.current_datapack/` next to the test definition, to look at them.

### Check a datapack

```sh
datapack --verify  build/max_speed_..._20261104_101500.zip                       # checksums intact?
datapack --check-baseline baseline_expected.yml build/max_speed_..._20261104_101500.zip   # conform?
```

Both return 1 when something is wrong, so they fit in a CI job.

### From Python

```python
from testsuit.datatools.datapack.datapack_tools import datapack, verify_datapack, read_baseline

zip_path = datapack("testdef/max_speed/testdef.yml", nocheck=True, setup_config="emulated")
assert not verify_datapack(zip_path)
print(read_baseline(zip_path)["datapack"]["conform"])
```

`datapack()` raises `DatapackError` with a message that names the file and the field at fault.

## The files a test author writes

A test definition names its setup and the setup configuration it uses:

```yaml
# testdef/max_speed/testdef.yml
id: toytrain_max_speed
name: Max speed
description_file: description.md       # OPTIONAL: its description document (Markdown), see below
setup_file: ../../setup/toytrain_setup.yml
setup_config: sim_bench
dictionaries: [scenario.yml]           # its own keys, relative to this file
reqs: [REQ-12, jama:SYS-4@3]           # OPTIONAL: the requirements it verifies (its checks can list their own)
pipeline: ...                          # for the test sequencer: kept as written, not rendered
```

A setup describes what a family of tests needs:

```yaml
# setup/toytrain_setup.yml
id: toytrain_setup
dictionaries: [globals.yml]            # shared keys, relative to this file

datarepositories:                      # datasets imported before generating, by an importer
  - id: toytrain
    path: "{{ setup.path }}/../.work/datarepo"
    purge_after_days: 90                # datasets no datapack used for 90 days are deleted (default; 0: never)
    datasources:
      - id: software
        importer: toytrain-release      # registered by a plugin; built in: git
        source: "{{ setup.path }}/../release_store/toytrain-sw"
        datasets:
          - id: toytrain_sw
            version: "{{ toytrain_sw_version }}"
            postprocess: [finalize]     # processors run on the imported folder

slot_classes:                            # the inputs of each kind of slot, by configuration
  pilot_app:
    configurations:
      standard:
        inputs:
          - source: templates/pilot.yml            # rendered with Jinja2 (method: template, the default)
            target: pilot.yml
          - source: "{{ toytrain_sw.path }}/pilot/" # copied as is
            target: app/
            method: copy
          - source: templates/profile.yml          # produced by a generator
            target: profile.bin
            method: generate
            generator: profile-compiler   # a registered generator (illustrative)
            options: {step_mps: 0.05}

configurations:                        # what a test uses: its slots, of these types
  sim_bench:
    stage_slots: {train: {type: toytrain}}  # for the test sequencer: slots bound in one lab stage
    slots:
      pilot:     {name: CALC-Pilot, slot_class: pilot_app, configuration: standard, stage_slot: train, role: pilot}
      telemetry: {slot_class: telemetry_app, configuration: standard, stage_slot: train, role: telemetry,
                  needs: [pilot]}      # generated after pilot, can read its inputs
```

**Fields for the test sequencer.** `stage_slots`, `stage_slot`, `role`, `tags` (on a slot or a stage slot: the lab
component or stage must have them all) and the test definition's `pipeline` are for the test sequencer. The datapack
tool checks them and keeps them as written ([sequencer README](../../sequencer/README.md), sections 7 and 8).

- The role binds a slot to a lab component, and the lab role gives its commands.
- A stage slot groups slots that must be bound in the same lab stage.
- A setup's slot classes therefore only declare inputs: `extends` and `commands` there are refused, with what to write
  instead.

The former names are refused, with the current one: `component_types` and `slot_types` (now `slot_classes`), a configuration's `components` (now `slots`), `stages` and `realms` (now `stage_slots`), a slot's `stage` and `realm` (now `stage_slot`) and its `type` (now `slot_class`).

[model.py](model.py) holds the schemas of both files. Unknown fields are errors, to catch typos.

### Keys

Every string of these files, and every template, can use keys with Jinja2: `{{ train.speed_limit_mps }}`, `{% include "x" %}`, loops and filters. Keys come from YAML dictionaries, in this order, each overriding the ones before:

1. the setup's `dictionaries`;
2. the imported datasets: `<dataset id>.path` and `<dataset id>.version`, plus the keys of a `dataset.yml` in the dataset folder when the importer or a processor writes one;
3. the test definition's `dictionaries`;
4. the keys set by hand (`--set`), if any;
5. the built-in keys, which always win:
   - `testdef.{id, name, file, path, setup_file, setup_config}`;
   - `setup.{id, name, file, path, configuration}`;
   - `datapack.{name, user, host, timestamp, nocheck}`;
   - while the files of a slot are rendered, `slot.{id, name, slot_class, configuration, input_dir}` and, for the slots it `needs`, `slots.<id>.input_dir`.

A key can reference other keys (`output_dir: "{{ testdef.path }}/../datapacks"`), resolved on first use, so a dictionary may reference one loaded after it. A value made of a single expression keeps its type, so lists and numbers can be shared too. An undefined key is an error, and so is a circular reference. A dotted name (`bench.version: v1.2`) is read as nested keys.

### Keys set by hand

`datapack testdef.yml --set train.speed_limit_mps=12 --set operator.name="J. Doe"` gives values for one build, without touching a dictionary (`manual_keys={...}` from Python, **Keys set by hand** in the Editor's Generate dialog). A value is read as YAML: `12` is a number, `true` a boolean, `[a, b]` a list; quote it to keep it as text. It can reference other keys, like a dictionary value.

What a key set by hand does depends on whether a dictionary or a dataset already defines it:

| The key is | The datapack | Why |
|---|---|---|
| not defined | stays **conform** | It fills a value the definition leaves open (an operator name, a serial number). Nothing that was written and tagged is replaced. |
| defined | is **non-conform** | The value under configuration control was replaced: the datapack is no longer what its tagged sources describe. |

Both are recorded in `datapack.yml` and in `baseline.yml`, under `keys_set_by_hand`: the key, its value, whether it overrides, and for an override the value it replaced and the dictionary it came from. A built-in key cannot be set by hand.

**Keys given at each generation.** A test definition can declare keys that the user gives each time, instead of a dictionary: `user_keys`, by dotted name, each with a `description` and, optionally, the `choices` it can take (otherwise free text):

```yaml
user_keys:
  operator.name: {description: who runs the test}
  bench_mode: {description: how long the scenario runs, choices: [fast, full]}
```

- The generation refuses to start until each is given (`--set operator.name="J. Doe" --set bench_mode=full`).
- A value outside its `choices` is refused.
- They are set by hand like any other key: recorded under `keys_set_by_hand`, and the datapack stays conform, since no
  dictionary defines them.
- The Editor's Generate form has a field for each (a list to pick from for `choices`), and its checks count them as
  defined.

### Description document

`description_file` names a Markdown file that describes the test: what it checks, the bench, the procedure.

- It is rendered with the keys at generation, as the test definition's fields (write `{% raw %}{{ }}{% endraw %}` for
  literal braces).
- It is shipped in the datapack under `definition/description/`, with every local file it shows. So the Run page and
  the run report show it as it was when the datapack was generated:

```markdown
# Max speed on {{ bench.name }}

The train must reach {{ scenario.max_speed }} km/h in less than {{ scenario.max_time }} s.

![The bench](images/bench.jpg)                       <!-- a picture of the tests repository -->
![Track plan](https://wiki.example.org/track.png)     <!-- a picture on the web: left as a link -->
See the [calibration sheet](docs/calibration.pdf).    <!-- a linked file: shipped too -->

@include{docs/safety.md}                              <!-- Markdown: included, its keys rendered -->
@include{{{ speed_profiles.path }}/profile.csv}        <!-- a text file of a dataset of the baseline -->
@include{workspace:specs/STS-12.docx}                 <!-- an Office document, from the repository root -->
@include{https://example.org/spec.pdf}                <!-- a PDF on the web -->
```

- **References.** A picture `![alt](...)`, a link `[text](...)` or an include `@include{...}` (alone on its line) names
  a web address or a local file.
  - A local file is relative to the file that names it, absolute, `workspace:<path>` (from the root of the tests
    repository) or `file://`.
  - A dataset of the baseline is reached by its key, `{{ <dataset>.path }}/<path>`.
  - What code blocks and code spans show is not a reference.
- **Local files** are copied into the datapack and their reference rewritten to the copy. A missing one fails the
  generation, and the Editor reports it on the test definition. Web addresses are kept as they are.
- **Includes** show, each with a link to download it:
  - Markdown: included, its own references relative to it;
  - text: a code block;
  - a picture;
  - a PDF: its pages as pictures, with pypdfium2;
  - an Office document (Word, Excel, PowerPoint, OpenDocument): converted to PDF by LibreOffice when it is installed,
    else shown by mammoth, openpyxl or python-pptx when installed (`pip install "testsuit[docs]"`);
  - any other file is linked.
- **Remote contents** are either links fetched by the page when it opens (a web server that does not allow it leaves
  the link), or fetched by the server and embedded, for a self-sufficient document (the **Show the remote contents**
  box, the report's choice).
- Raw HTML in the Markdown is shown as text.

### Inputs

Each input of a slot class puts `source` at `target` in the slot's input folder:

| `method` | What it does |
|---|---|
| `template` (default) | Renders the file, or every file of a folder, with the keys. |
| `copy` | Copies the file or folder as it is. |
| `generate` | Runs a generator: a registered one (`register_generator`), or a script of the setup folder called as `<script> <source> <target> <keys.json>`. |

- `source` is a file, a folder or a glob pattern, absolute or relative to the test definition folder, then to the setup folder. A glob always gives a folder.
- `optional: true` skips an input whose source does not exist.
- `postprocess` runs processors on the target. Built in: `replace s/<regex>/<replacement>/<flags>`.
- A slot whose inputs depend on another's lists it in `needs`. It is generated after it, and reads its files with `read_input('<id>/<file>')` in a template.

## The datapack

The zip follows the BagIt layout (RFC 8493), so it can be checked with standard tools:

```
<testdef id>_<setup id>_<user>_<date>_<time>[_DRAFT]/
  bagit.txt, bag-info.txt
  manifest-sha256.txt, tagmanifest-sha256.txt   checksums of everything
  datapack.yml        what it was built from: test definition, setup and configuration, git state,
                      datasets, each slot's inputs, and the keys each generated file used
  context.yml         every key, resolved: using the datapack needs no dictionary
  values.json         where each '{{ expression }}' output is in the rendered files, and the keys it
                      read (the UI shows them on hover); left out for a file that cannot be told
  baseline.yml        where the contents come from, and whether the datapack is conform
  definition/         the test definition, setup and dictionaries, as written; the files its pipeline
                      refers to: included sub-pipelines, the criteria of its exploit steps, the
                      pictures of its manual steps (sequencer SPEC sections 6.8 and 6.9);
                      requirements.yml, the requirements it and its checks list, as fetched
  data/<slot>/input/         the generated files
  data/<slot>/output/        empty, for the results
```

### Baseline

`baseline.yml` records:
- the sources: the git origin, commit, tag and cleanliness of the test definition, the setup and each dictionary, and the version of each dataset;
- the tools that processed them, with their versions;
- each generated file, with its checksum and what produced it.

A datapack is **conform** when it was built without `--nocheck`, from clean git tags, with every dataset version confirmed, with no defined key overridden by hand, and linking no unknown, deleted or rejected requirement. `baseline.yml` also lists the keys set by hand (`keys_set_by_hand`), and `--check-baseline` names each overridden key.

An **expected baseline** has the same structure and holds only what must match. A string is a shell pattern (`v1.4.*`), and a value starting with a comparison compares versions (`>=3.2`). A mismatch never stops anything: the datapack, or a run of it, is flagged non-conform. The sequencer adds a `run` part to the baseline of the results.

### Requirements

When the test definition or the checks of its criteria list requirements (`reqs`):

- the generation fetches them from the sources of the `requirements.yml` file at the root of the tests repository, and
  writes them to `definition/requirements.yml`, with the links;
- an unknown, deleted or rejected requirement fails the generation. `--nocheck` forces it, and the datapack is
  non-conform;
- `baseline.yml` records the sources (`requirements`), and the sources file as a source of role `requirements`.

See the [sequencer README, section 10.3](../../sequencer/README.md#103-requirements-coverage) for the sources file and
the `reqs` command.

## Campaigns

A **campaign** is a list of test definitions generated and run together. It is a file named `<name>.campaign.yml`, kept in the tests repository with the test definitions:

```yaml
id: toytrain_regression
name: Toy train regression
description: Markdown text
priority: 50                           # of its runs (default: the sequencer's queue.default_priority)
testdefs:                              # relative to this file
  - ../testdef/max_speed/testdef.yml
  - {testdef: ../testdef/front_contact/testdef.yml, setup_config: emulated, priority: 60,
     keys: {bench_mode: quick}}        # keys pinned for this test definition only
routing:                               # tags the lab resources of its runs must carry, over those of their slots
  stage_tags: [train_1]                # every stage slot; or {<stage type>: [tags]}
  component_tags: {pilot: [rev_b]}    # the slots of that role
datasets:                              # the version of EVERY dataset its test definitions import
  toytrain_sw: v0.3.0
  toytrain_sim: v1.1.0
baseline: ../baseline_expected.yml     # optional: checked on every run, instead of the test definitions' own
keys:                                  # optional: keys pinned for every test definition
  operator.team: night_shift
```

`datapack <file>.campaign.yml` generates the datapack of each test definition, in the order given.

- They go into one folder, `<output dir>/<campaign id>_<user>_<date>_<time>[_DRAFT]/`, with a `campaign.yml` manifest:
  the campaign, its git state, and each datapack with its priority and conformity.
- It is all or nothing: when one datapack cannot be generated, the folder is removed.
- `--nocheck`, `--lenient`, `--set` and `--output-dir` apply to every datapack. `--setup-config`, `--dataset-version`
  and `--baseline` are refused, since the campaign file gives them.
- `tsq submit-campaign <folder>` posts the folder to the sequencer as one campaign run
  ([sequencer README](../../sequencer/README.md), section 10.2).

**Dataset versions.** A dataset has one version in the whole campaign, and the campaign gives it.

- Every dataset a test definition of the campaign imports must be listed under `datasets`; the generation stops on one
  that is missing. No test definition chooses a version on its own in a campaign.
- The campaign's version replaces the one the setup writes (as a version set by hand would, but written in a file under
  git):
- `baseline.yml` and `datapack.yml` record it under `versions_pinned_by_campaign` (`{dataset, version, overrides, was, tag}`), and each dataset source carries `pinned_by: campaign`. Versions cannot also be set by hand.
- The campaign file is a source of role `campaign`, with its git state, and `baseline.yml` names the campaign (`campaign: {id, name, file}`). The keys `campaign.{id, name, file}` are available to the templates.
- The datapack stays **conform** when the campaign file is a clean git tag (like the test definition and the setup) and each pinned version that differs from the written one is a tag of its source. A pinned version that is not a tag (a branch, a commit) makes it non-conform, with the reason.
- A dataset the campaign pins but none of its test definitions imports is a warning.

**Keys.** The keys its test definitions ask at each generation (`user_keys`) are **shared by name**: one value for
every test definition that asks it.
- The campaign file can **pin** a key: `keys:` for every test definition, or the `keys:` of an entry for that one only (over the campaign's). A pinned key is set like a key set by hand, written in a file under git: it is recorded under `keys_set_by_hand` with `pinned_by_campaign: true`. Setting a key no dictionary defines (a `user_keys` one) keeps the datapack conform; overriding a defined key makes it non-conform.
- The keys not pinned are given at generation, for every test definition: `datapack <file>.campaign.yml --set name=value` (the **Generate and run** dialog of the Campaigns subtab). A key the campaign pins in its `keys:` cannot be given at generation; an entry's own `keys:` are kept over the value given, for that entry.
- A value must be one of the `choices` of each test definition that asks it, and the generation stops on a key not given. The manifest records the campaign's `keys`, the `given_keys` and, for each datapack, the `keys` it was generated with.
- A key the campaign pins but none of its test definitions asks is a warning in the Campaigns subtab.

The per-test-definition baseline (the versions written in the dictionaries, shown on the Datapacks page) is unchanged: it applies when a test definition is generated on its own.

## Architecture

```mermaid
flowchart LR
    T[testdef.yml] --> L1[load test definition]
    D1[testdef dictionaries] --> K
    L1 --> L2[load setup]
    D2[setup dictionaries] --> K[Keys]
    L2 --> I[import datasets]
    I -- importers, processors --> R[(data repository)]
    R -- path, version, dataset.yml --> K
    K --> G[generate slots]
    G -- template / copy / generate,<br/>processors --> W[.current_datapack/data]
    W --> P[package: datapack.yml, context.yml,<br/>baseline.yml, BagIt, zip]
```

A build runs in four steps, in `_Builder.build`:

1. **Test definition.** The test definition's dictionaries are loaded, then the file is rendered with them and
   validated. Its `pipeline` is kept as written.
2. **Setup.** The setup's dictionaries are loaded, then:
   - Each dataset of its data repositories is imported into `<repository path>/<dataset id>/<version>/`.
   - When that folder already exists, its version is checked instead. A version that cannot be confirmed is an error,
     unless `--nocheck` is given.
   - Each dataset used is marked as such (a `.<version>.last_used` file next to its folder).
   - The dataset folders of the repository that no build used for `purge_after_days` days (90 by default, `0` to keep
     them all) are deleted, and downloaded again if a later build needs them. A folder downloaded before these marks
     existed starts counting at the first build that sees it.
   - The setup is then rendered and validated.
3. **Slots.** The slots of the configuration are generated in the order of their `needs` (a cycle is an error). For
   each slot, its inputs are rendered, copied or generated into `data/<slot>/input/`, and the keys each file read are
   recorded.
4. **Packaging.** `datapack.yml`, `context.yml` and `baseline.yml` are written, the BagIt manifests are computed, and
   the folder is zipped into `datapack.output_dir`.

| Module | Role |
|---|---|
| [datapack_tools.py](datapack_tools.py) | The build (`datapack()`, `_Builder`), dataset import, BagIt and zip, `verify_datapack()`, `read_baseline()`. |
| [model.py](model.py) | Pydantic schemas of the test definition and the setup. |
| [templating.py](templating.py) | `Keys`: layered YAML dictionaries, lazy resolution, Jinja2 rendering with the keys each file used. Shared with exploit_runner. |
| [importers.py](importers.py), [ADataImporter.py](ADataImporter.py), [GitImporter.py](GitImporter.py) | The importer registry, the importer interface (`retrieve`, `checkVersion`, `getTag`, `getChanges`, optional `listVersions`), and the built-in `git` importer. |
| [processors.py](processors.py) | Processors run on an imported dataset or a generated input: built-in `finalize` and `replace`, registered ones, or scripts. |
| [generators.py](generators.py) | Generators for `method: generate`: registered functions, or scripts given the keys as JSON. |
| [campaign.py](campaign.py) | Campaign files (`Campaign`, `load_campaign()`), their generation (`build_campaign()`, the `campaign.yml` manifest, `read_manifest()`), and the routing tags added to a datapack's needs (`apply_routing()`). |
| [baseline.py](baseline.py) | Tool versions and the comparison with an expected baseline. |
| [procs.py](procs.py) | Runs scripts with their output in the tool's log (the terminal, or the sequencer's live log). |

The command line is in [cli/datapack.py](../../cli/datapack.py). The sequencer's Editor uses the same `_Builder` for its key and template previews, so they match a real build.

## Extending it

A library adds importers, processors and generators with these functions, called from its plugin entry point (see [plugins.py](../../plugins.py)):

```python
from testsuit.datatools.datapack.importers import register_data_importer
from testsuit.datatools.datapack.processors import register_processor
from testsuit.datatools.datapack.generators import register_generator

def register():
    register_data_importer("myserver", MyServerImporter)    # importer: myserver
    register_processor("strip", strip_comments)              # postprocess: [strip]
    register_generator("compile", compile_profile)           # method: generate, generator: compile
```

- **Importer.** A factory `(target_dir, source, version) -> ADataImporter`.
- **Processor.** A function `(target: Path, *args: str)`.
- **Generator.** A function `(source, target, keys, options, slot)`. The keys it reads are recorded in `datapack.yml`, like those of templates.

[examples/toytrain/src/toytrain/plugin.py](../../../../examples/toytrain/src/toytrain/plugin.py) registers the `toytrain-release` importer this way.
