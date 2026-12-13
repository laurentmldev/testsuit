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


"""The sections of a run report (SPEC section 11.2), in their order: which ones a report holds, which ones it shows
folded, and their options. A selection is written ``id[.flag...]`` items separated by commas, e.g.
``review.journal,description,configuration,steps.logs.collapsed``: the sections listed, in the report's own order;
``collapsed`` folds a section when the report opens; the other flags are the section's options."""
from __future__ import annotations

from dataclasses import dataclass, field

from testsuit.sequencer.util import SequencerError


@dataclass(frozen=True)
class SectionDef:
    id: str
    title: str
    help: str
    options: dict[str, str] = field(default_factory=dict)      # name -> what it adds
    default: bool = True                                       # in the report unless left out
    collapsed: bool = False                                    # folded when the report opens, by default
    on: tuple[str, ...] = ()                                   # the options on by default


SECTIONS: tuple[SectionDef, ...] = (
    SectionDef("review", "Review synthesis", "the verdict as reviewed, the state of the review and its comments, "
               "the non-conformities and the operators' interventions",
               {"journal": "every entry of the review journal"}, on=("journal",)),
    SectionDef("description", "Test description", "the description of the test definition (empty when it has none)",
               {"inline_remote": "remote contents written in the report (self-sufficient), not fetched when it opens"}),
    SectionDef("configuration", "Configuration", "the stages and components the run used, with their role and "
               "serial number: a diagram and a table"),
    SectionDef("issues", "Issues", "the issues of the run's failures and those pinned to its components"),
    SectionDef("criteria", "Criteria", "the checks of the exploit steps, as reviewed",
               {"logs": "the exploit steps' logs and exploit reports"}),
    SectionDef("steps", "Pipeline steps", "every step: state, duration, exit status, review",
               {"logs": "the logs: the run's own and each step's, in figures with their error and warning lines (and "
                        "in full in an export)"}, on=("logs",)),
    SectionDef("baseline", "Baseline", "testsuit and plugin versions, lab and datapack workspace versions, the test "
               "definition's baseline, local changes and their differences"),
    SectionDef("files", "Input and output files", "every input and output file with its size and checksum, and "
               "whether the inputs were left unchanged", {"contents": "a preview of each file (exports)"}),
    SectionDef("requirements", "Requirements", "the requirements cover matrix and its inverse"),
)
BY_ID = {s.id: s for s in SECTIONS}
COLLAPSED = "collapsed"


@dataclass
class Section:
    id: str
    collapsed: bool = False
    options: frozenset[str] = frozenset()

    def has(self, option: str) -> bool:
        return option in self.options


class Selection:
    """The sections a report holds, in the report's order. ``catalog``: the sections such a report can hold (a
    subclass gives those of another report, as ``testplan.PlanSelection``)."""
    catalog: tuple[SectionDef, ...] = SECTIONS

    def __init__(self, sections: list[Section]):
        order = {s.id: i for i, s in enumerate(self.catalog)}
        self.sections = sorted(sections, key=lambda s: order[s.id])
        self._by_id = {s.id: s for s in self.sections}

    def __contains__(self, section_id: str) -> bool:
        return section_id in self._by_id

    def get(self, section_id: str) -> Section | None:
        return self._by_id.get(section_id)

    def has(self, section_id: str, option: str) -> bool:
        s = self._by_id.get(section_id)
        return bool(s and s.has(option))

    def __str__(self) -> str:
        return ",".join(".".join([s.id, *sorted(s.options), *([COLLAPSED] if s.collapsed else [])]) for s in self.sections)

    def as_dict(self) -> dict:
        return {s.id: {"collapsed": s.collapsed, "options": sorted(s.options)} for s in self.sections}

    @classmethod
    def default(cls, everything: bool | None = None) -> Selection:
        """The sections in by default, with their default options (everything True: all their options, as the former
        complete export; False: none, as the former synthetic one)."""
        return cls([Section(s.id, s.collapsed, frozenset(s.options) if everything else frozenset()
                            if everything is False else frozenset(s.on)) for s in cls.catalog if s.default])

    @classmethod
    def parse(cls, value) -> Selection:
        """A selection from its text (``id[.flag...]``, comma-separated), a list of such items, a mapping
        ``{id: {collapsed, options: [...]}}`` (``include: false`` leaves it out), or None (the default)."""
        if value is None or value == "":
            return cls.default()
        if isinstance(value, cls):
            return value
        items: list[Section] = []
        if isinstance(value, dict):
            for sid, spec in value.items():
                spec = spec if isinstance(spec, dict) else {"include": bool(spec)}
                if spec.get("include", True) is False:
                    continue
                items.append(_section(str(sid), [*(spec.get("options") or [])]
                                      + ([COLLAPSED] if spec.get("collapsed") else []), cls.catalog))
        else:
            parts = value.split(",") if isinstance(value, str) else list(value)
            for item in parts:
                item = str(item).strip()
                if item:
                    sid, *flags = item.split(".")
                    items.append(_section(sid, flags, cls.catalog))
        seen = set()
        for s in items:
            if s.id in seen:
                raise SequencerError(f"report section '{s.id}' given twice")
            seen.add(s.id)
        return cls(items)


    def title(self, section_id: str) -> str:
        return next(s.title for s in self.catalog if s.id == section_id)


def _section(sid: str, flags: list[str], catalog: tuple[SectionDef, ...] = SECTIONS) -> Section:
    by_id = {s.id: s for s in catalog}
    d = by_id.get(sid)
    if d is None:
        raise SequencerError(f"unknown report section '{sid}' (known: {', '.join(by_id)})")
    options = set()
    collapsed = False
    for f in flags:
        f = str(f).strip()
        if f == COLLAPSED:
            collapsed = True
        elif f in d.options:
            options.add(f)
        elif f:
            raise SequencerError(f"report section '{sid}' has no option '{f}' (options: "
                                 f"{', '.join([*d.options, COLLAPSED])})")
    return Section(sid, collapsed, frozenset(options))


def describe(catalog: tuple[SectionDef, ...] = SECTIONS) -> list[dict]:
    """The sections, for the UI: {id, title, help, options: [{id, help}], default, collapsed}."""
    return [{"id": s.id, "title": s.title, "help": s.help, "default": s.default, "collapsed": s.collapsed,
             "options": [{"id": k, "help": v, "default": k in s.on} for k, v in s.options.items()]} for s in catalog]
