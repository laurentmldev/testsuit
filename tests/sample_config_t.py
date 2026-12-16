# Copyright (C) 2026 Laurent Millet-Lacombe
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This file is part of testsuit.
# testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
# General Public License as published by the Free Software Foundation, either version 3 of the License,
# or (at your option) any later version.
# testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
# implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
# Public License for more details.
# You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
# see <https://www.gnu.org/licenses/>.

"""The sample testsuit.toml (testsuit/app/samples/) keeps up with the configuration: every setting of the schema is
in it, each with its explanation, every built-in type of source and destination has an example with all its fields,
and the local variant bundled by the portable Windows edition is the sample with its local settings turned on."""
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from testsuit.app import sample_config
from testsuit.app.config import AppConfig, load_config
from testsuit import remotefiles
from testsuit.datasources import BUILTIN_DESTINATIONS, BUILTIN_SOURCES, Catalog

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - Python 3.10
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_TEXT = sample_config.SAMPLE.read_text(encoding="utf-8")
INTERNAL = {"file", "given", "sources", "destinations"}   # not settings of the file, or checked by type below


def full() -> dict:
    return tomllib.loads(sample_config.uncomment_all(SAMPLE_TEXT))


def model_paths(model: type[BaseModel], prefix: str = "") -> list[str]:
    """Every setting of a model, as dotted paths (nested models walked, Optional ones too)."""
    paths = []
    for name, field in model.model_fields.items():
        if name in INTERNAL:
            continue
        args = (field.annotation, *getattr(field.annotation, "__args__", ()))
        sub = next((a for a in args if isinstance(a, type) and issubclass(a, BaseModel)), None)
        keyed = next((a.__args__[1] for a in args if getattr(a, "__origin__", None) is dict
                      and isinstance(a.__args__[1], type) and issubclass(a.__args__[1], BaseModel)), None)
        if keyed is not None:          # a table of tables of a model ([grafana.orgs.<key>]): in one of them
            paths += model_paths(keyed, f"{prefix}{name}.*.")
        elif sub is not None:
            paths += model_paths(sub, f"{prefix}{name}.")
        else:
            paths.append(f"{prefix}{name}")
    return paths


def has(data: dict, path: str) -> bool:
    part, _, rest = path.partition(".")
    if not isinstance(data, dict):
        return False
    if part == "*":                    # any key of the table
        return any(has(v, rest) for v in data.values())
    return part in data and (not rest or has(data[part], rest))


def test_the_sample_as_it_is_is_valid(tmp_path):
    path = tmp_path / "testsuit.toml"
    path.write_text(SAMPLE_TEXT, encoding="utf-8")
    config = load_config(path)
    assert config.modes == ["exploit"] and config.auth is None


def test_every_setting_is_turned_on_valid():
    AppConfig.model_validate(full())        # an unknown key (extra="forbid") or a wrong value fails here


def test_every_setting_of_the_schema_is_in_the_sample():
    data = full()
    missing = [p for p in model_paths(AppConfig) if not has(data, p)]
    assert not missing, ("add these settings to src/testsuit/app/samples/testsuit.toml (with 2-3 lines of "
                         "explanation), then run python -m testsuit.app.sample_config: " + ", ".join(missing))


def test_every_setting_has_an_explanation():
    """Each commented setting or section follows an explanation, or another setting of the same group."""
    lines = SAMPLE_TEXT.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("#[") and not lines[i - 1].startswith("# "):
            pytest.fail(f"line {i + 1}: '{line}' has no explanation above it")


# the built-in types (a plugin's types are documented by the plugin)
BUILTIN = {"sources": {**BUILTIN_SOURCES, "s3": remotefiles.S3_TYPE, "nextcloud": remotefiles.NEXTCLOUD_TYPE},
           "destinations": BUILTIN_DESTINATIONS}


@pytest.mark.parametrize("kind", ["sources", "destinations"])
def test_every_type_has_an_example_with_all_its_fields(kind):
    data = full()
    catalog = Catalog(data.get("sources"), data.get("destinations"), ROOT)
    entries = catalog.entries(kind)
    assert not [e.error for e in entries if e.error]
    for typ, spec in BUILTIN[kind].items():
        examples = [n for n, raw in data[kind].items() if raw.get("type") == typ]
        assert examples, f"add an example of the {kind[:-1]} type '{typ}' to the sample"
        given = {k[:-5] if k.endswith("_file") else k for n in examples for k in data[kind][n]}
        missing = [f["key"] for f in spec.fields if f["key"] not in given]
        assert not missing, f"the example of the {kind[:-1]} type '{typ}' lacks the fields: {', '.join(missing)}"


def test_the_local_variant_is_up_to_date():
    assert sample_config.LOCAL.read_text(encoding="utf-8") == sample_config.local_variant(SAMPLE_TEXT), (
        "run python -m testsuit.app.sample_config after changing the sample")


def test_the_local_variant_is_for_a_personal_local_use():
    config = load_config(sample_config.LOCAL)
    assert config.modes == ["exploit"]
    assert config.loopback_only and config.ui.browser
    assert config.exploit.remote is False and config.auth is None
    assert not config.sources and not config.destinations
    assert set(config.given) == {"modes", "ui", "exploit", "tools"}


def test_the_windows_zip_bundles_the_local_variant():
    build = (ROOT / "installer/portable/build.sh").read_text(encoding="utf-8")
    assert "src/testsuit/app/samples/testsuit-local.toml" in build
    launcher = (ROOT / "installer/portable/testsuit.cmd").read_text(encoding="utf-8")
    assert "testsuit-local.toml" in launcher and r"%APPDATA%\testsuit\testsuit.toml" in launcher



def test_the_windows_zips_unzip_in_appdata():
    """Every zip holds testsuit/install: unzipped in %APPDATA% as they are, they give %APPDATA%\\testsuit\\install."""
    build = (ROOT / "installer/portable/build.sh").read_text(encoding="utf-8")
    assert 'FOLDER="testsuit/install"' in build
    smoke = (ROOT / "installer/portable/smoke.ps1").read_text(encoding="utf-8")
    assert 'Join-Path $Out "testsuit\\install"' in smoke

def test_the_samples_are_packaged():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"samples/*.toml"' in pyproject


def test_the_examples_hold_the_samples_as_they_are():
    """examples/config/ has copies of the sample testsuit.toml and of the tsdata job file, to start from."""
    from testsuit.cli import tsdata
    assert (ROOT / "examples/config/testsuit.toml").read_text(encoding="utf-8") == SAMPLE_TEXT, (
        "copy src/testsuit/app/samples/testsuit.toml to examples/config/testsuit.toml")
    assert (ROOT / "examples/config/tsdata-job.yml").read_text(encoding="utf-8") == tsdata.SAMPLE_CONFIG, (
        "run: tsdata sample-config --overwrite examples/config/tsdata-job.yml")
