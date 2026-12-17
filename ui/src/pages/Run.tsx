// Copyright (C) 2026 Laurent Millet-Lacombe
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// This file is part of testsuit.
// testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
// General Public License as published by the Free Software Foundation, either version 3 of the License,
// or (at your option) any later version.
// testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
// implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
// Public License for more details.
// You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
// see <https://www.gnu.org/licenses/>.

// One run (sequencer README, section 13.1): its pipeline as a live graph of phases, sub-pipelines and steps,
// the logs of each step, its files before, during and after the run.
import { needs } from "../auth";
import { RunsCoverage } from "./Requirements";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { applyNodeChanges, Background, Controls, Handle, MarkerType, Position, ReactFlow, type Edge, type Node, type NodeProps, type ReactFlowInstance } from "@xyflow/react";
import { get, getText, post, url, useLabels, useResource } from "../api";
import { FileBrowser } from "../files";
import { COMMENT_WIDTH, CommentNode, PinEdge, pinEdge } from "../comments";
import { layout, mergeGroupEdges } from "../graph";
import { ago, attempt, Badge, BreakpointTag, classes, ConsoleText, Elapsed, openInNewTab, setQuery, Spinner, STATE_COLORS, time, useTick, ViaTag } from "../util";
import { Named } from "../kinds";
import { ManualOperations, rerun } from "./Manual";
import { BreakpointTimeoutBanner, breakpointOf, Interventions, PauseBanners, StepActions, StepModeControl, UpcomingBreakpoints } from "./Operator";
import { abort, ACTIVE, PriorityInput, repost, RunStateBadge } from "./Queue";
import { ExportButton, ReviewButtons, ReviewedVerdict, ReviewNotes, ReviewStateBadge, RunReviewTab } from "./Review";
import { RunIssuesTab, TargetIssues, useRunIssues } from "./Issues";
import { tr, trx } from "../i18n";
import { NavIcon } from "../navicons";
import { ShellCode } from "../shell";
import { Rendered } from "./LabGraph";
import { RunDescription } from "../description";
import { barWidth, checksOf, RunProgressView } from "../exploit/progress";

const ENDED = ["succeeded", "failed", "error", "skipped"];
/** The id of a phase's finally lane in the graph (after "phase:<id>/"), a name no step or sub-pipeline can take. */
const FINALLY_LANE = "~finally";
/** The id of the frame around the other steps of a phase that has finally steps: their arrows to the finally lane
 *  merge into one from it. */
const STEPS_LANE = "~steps";

function worst(states: string[]): string {
  for (const s of ["error", "failed", "running", "ready", "pending", "skipped", "succeeded"]) if (states.includes(s)) return s;
  return states[0] || "pending";
}

export function stepKey(phase: string, id: string, slot?: string) {
  return `${phase}:${id}` + (slot ? `[${slot}]` : "");
}

/** The slot a step record ran for ('' for the whole step); runs recorded before slots were named say 'component'. */
export const slotOf = (record: any): string => record?.slot ?? record?.component ?? "";
/** Whether a selected key ('phase:id' or 'phase:id[slot]') is of this step: of it only, not of another step whose id
 *  starts the same ('deploy' and 'deploy_check'). */
export const isOfStep = (key: string | null | undefined, phase: string, id: string): boolean =>
  !!key && (key === `${phase}:${id}` || key.startsWith(`${phase}:${id}[`));

/** The height of a row of slot names on a step card, and the rows shown at most (more are scrolled to). */
const SLOT_ROW = 19;
const SLOT_ROWS_SHOWN = 6;
/** The rows the slot names of a step take on its card (150 px wide): none when it runs on one slot. */
function slotRows(names?: string[]): number {
  if (!names || names.length < 2) return 0;
  let rows = 1, width = 0;
  for (const n of names) {
    const w = n.length * 7 + 17;
    if (width && width + w > 134) { rows++; width = 0; }
    width += w + 3;
  }
  return Math.min(rows, SLOT_ROWS_SHOWN);
}

function StepNode({ data }: NodeProps) {
  const d = data as any;
  // its command runs through another component (a command's via): said on the step itself
  const vias = [...new Set<string>((d.items || []).map((i: any) => i.via).filter(Boolean))];
  // a file being sent (a REST API call's body file) or outputs being received (collect, pull): its progress on the step
  const uploading = (d.items || []).find((i: any) => i.state === "running" && i.progress);
  // a delay running: a bar and what is left of it
  const waiting = (d.items || []).find((i: any) => i.state === "running" && i.delay);
  // an exploit step running: how far exploit_runner is overall (its details show each session and test run)
  const exploiting = (d.items || []).find((i: any) => i.state === "running" && i.exploit);
  return (
    <div className={classes("step-node", STATE_COLORS[d.state] || "muted", d.selected && "selected", d.part === "finally" && "finally",
      (d.items || []).some((i: any) => i.state === "running") && "pulsing", d.paused && "paused-here")}
      title={d.title}>
      <Handle type="target" position={Position.Left} />
      <div className="step-id">{d.label}</div>
      {/* the run waits at its breakpoint now: it blinks, until Continue, Run again or Accept in the banner above */}
      {d.paused ? <span className="chip breakpoint-tag waiting" title={tr("The run waits at its breakpoint: Continue, Run again or Accept in the banner above")}>{tr("⏸ waits for you")}</span>
        : d.timedOut ? <span className="chip breakpoint-tag timed-out" title={tr("Nobody pressed Continue at this breakpoint within the breakpoint timeout: the run ended here, in error")}>{tr("⏱ breakpoint timed out")}</span>
        : d.part !== "finally" && <BreakpointTag mode={d.breakpoint} cleared={d.cleared} by={d.breakpointBy} />}
      {(d.items || []).some((i: any) => i.state === "running" && i.manual && !i.manual.outcome)
        ? <div className="step-action step-manual" title={tr("Waits for a manual operation: open it from the banner above")}>{tr("✋ waits for you")}</div>
        : <div className="step-action">{d.action}</div>}
      {uploading && <UploadBar progress={uploading.progress} compact />}
      {waiting && <DelayBar delay={waiting.delay} compact />}
      {exploiting && <ExploitBar exploit={exploiting.exploit} />}
      {vias.length > 0 && <div className="step-via">{vias.map((v) => <ViaTag key={v} via={v} title={tr("its command runs on {0}, which reaches the component of its slot", v)} />)}</div>}
      {d.items?.length > 1 && (
        <div className="step-items nowheel" style={{ maxHeight: SLOT_ROWS_SHOWN * SLOT_ROW }}>
          {/* each slot of the step is picked here, its log then shown aside (no tabs there: they overflowed with many slots) */}
          {d.items.map((i: any) => (
            <span key={slotOf(i)} className={classes("chip", "slot-pick", STATE_COLORS[i.state] || "muted", d.selected && d.selectedSlot === slotOf(i) && "picked")}
              title={tr("{0}: {1} (click to see its log)", slotOf(i), i.state)}
              onClick={(e) => { e.stopPropagation(); d.onPickSlot?.(slotOf(i)); }}>{slotOf(i)}</span>
          ))}
        </div>
      )}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

function sizeText(n: number): string {
  const units = ["B", "KiB", "MiB", "GiB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return i ? `${n.toFixed(1)} ${units[i]}` : `${n} B`;
}

/** The progress of a transfer of a step, as the sequencer last told it: a file it sends (a REST API call's body
 *  file), or the files it receives (collect, pull). */
export function UploadBar({ progress, compact }: { progress: { sent?: number; received?: number; total: number }; compact?: boolean }) {
  const done = progress.received ?? progress.sent ?? 0;
  const pct = progress.total > 0 ? Math.min(100, Math.floor((done * 100) / progress.total)) : 100;
  const text = progress.received !== undefined ? tr("{0} of {1} received ({2}%)", sizeText(done), sizeText(progress.total), pct)
    : tr("{0} of {1} sent ({2}%)", sizeText(done), sizeText(progress.total), pct);
  return (
    <div className={classes("upload-progress", compact && "compact")} title={text}>
      <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}><div style={{ width: `${pct}%` }} /></div>
      {compact ? <span className="small">{pct}%</span> : <span className="small">{text}</span>}
    </div>
  );
}

/** An exploit step running, on its card: how far exploit_runner is overall (its progress file), the session running
 *  and the checks done in its tooltip; the step's details show the bars of each session and test run. */
export function ExploitBar({ exploit }: { exploit: any }) {
  const p = exploit?.progress;
  const pct = Math.round(p?.percent ?? 0);
  const names: string[] = exploit?.sessions || [];
  const current = (p?.sessions || []).find((x: any) => (x.percent ?? 0) < 100);
  const checks = checksOf(p);
  const text = [
    !p ? tr("exploit_runner is starting") : current ? tr("Session {0} of {1}: {2}", Math.max(1, names.indexOf(current.name) + 1), Math.max(names.length, p.sessions.length), current.name)
      : tr("{0} of {1} session{2} run", p.sessions_done, names.length, names.length === 1 ? "" : "s"),
    checks && tr("{0}/{1} checks", checks.done, checks.total),
    tr("{0}% done (click the step for each session and test run)", pct),
  ].filter(Boolean).join(" · ");
  return (
    <div className="upload-progress exploit-progress compact" title={text}>
      <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}><div style={{ width: barWidth(pct) }} /></div>
      <span className="small mono">{pct}%</span>
    </div>
  );
}

/** "1:05:09", "4:05" or "0:09": a duration left, for a countdown. */
function countdownText(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds));
  const [h, m, sec] = [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60];
  const two = (n: number) => String(n).padStart(2, "0");
  return h ? `${h}:${two(m)}:${two(sec)}` : `${m}:${two(sec)}`;
}

/** A delay step running: how much of it has passed, and a countdown of what is left. */
export function DelayBar({ delay, compact }: { delay: { seconds: number; since: string }; compact?: boolean }) {
  useTick(true);
  const passed = (Date.now() - new Date(delay.since).getTime()) / 1000;
  const left = Math.max(0, delay.seconds - passed);
  const pct = delay.seconds > 0 ? Math.min(100, Math.max(0, Math.floor((passed * 100) / delay.seconds))) : 100;
  const text = tr("{0} left of {1} ({2}%)", countdownText(left), countdownText(delay.seconds), pct);
  return (
    <div className={classes("upload-progress delay-progress", compact && "compact")} title={text}>
      <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}><div style={{ width: `${pct}%` }} /></div>
      {compact ? <span className="small mono">{countdownText(left)}</span> : <span className="small">{text}</span>}
    </div>
  );
}

function FrameNode({ data }: NodeProps) {
  const d = data as any;
  return (
    <div className={classes("frame-node", d.kind, d.state && STATE_COLORS[d.state])}>
      {(d.kind === "finally" || d.kind === "sub" || d.kind === "steps") && <Handle type="target" position={Position.Left} />}
      <div className="frame-title">{d.kind === "sub" && <NavIcon name="subpipeline" size={14} />}{d.label}{d.state && <Badge value={d.state} />}</div>
      {/* a sub-pipeline's arrows, merged into one when they all go to the same place (mergeGroupEdges) */}
      {(d.kind === "sub" || d.kind === "steps") && <Handle type="source" position={Position.Right} />}
    </div>
  );
}

const nodeTypes = { step: StepNode, frame: FrameNode, comment: CommentNode };
const edgeTypes = { pin: PinEdge };

/** About how tall a comment card of the run graph is (its Markdown at 12px, COMMENT_WIDTH wide): the room its
 *  sub-pipeline frame keeps for it, laid out before the card is drawn. */
function commentHeight(text: string): number {
  const perLine = Math.floor((COMMENT_WIDTH - 20) / 6.6);
  const lines = text.trim().split("\n").reduce((sum, line) => sum + Math.max(1, Math.ceil(line.length / perLine)), 0);
  return 14 + lines * 17;
}

export function RunGraph({ pipeline, records, selected, onSelect, onBackground, focus, focusAt = 0.5, control, timedOut, className }: {
  pipeline: any; records: any[]; selected: string | null; onSelect: (key: string, step: any, phase: string) => void;
  /** a click on the graph but on a step: its background, a phase or sub-pipeline frame, a comment card */
  onBackground?: () => void;
  /** the run's step mode: the written breakpoints an operator cleared show struck, the steps it waits after blink */
  control?: any;
  /** the step ('phase:step') at whose breakpoint nobody answered in time: the run ended there, in error */
  timedOut?: string | null;
  focus?: string | null;                         // a step ('phase:step') to bring into view, at the same zoom
  focusAt?: number;                              // where across the graph it is brought: 0.5 the middle, 1/3 its left third
  className?: string;
}) {
  const flow = useRef<ReactFlowInstance | null>(null);
  const box = useRef<HTMLDivElement | null>(null);
  const [nodes, setNodes] = useState<Node[]>([]);
  const [edges, setEdges] = useState<Edge[]>([]);
  const structure = useMemo(() => JSON.stringify(pipeline), [pipeline]);
  const byStep = useMemo(() => {
    const map: Record<string, any[]> = {};
    for (const r of records) (map[`${r.phase}:${r.id}`] ||= []).push(r);
    return map;
  }, [records]);
  // the slots of each step run on several: their names on its card make it taller, laid out again when they change
  const slotNames = useMemo(() => JSON.stringify(Object.fromEntries(Object.entries(byStep).filter(([, rs]) => rs.length > 1)
    .map(([k, rs]) => [k, rs.map(slotOf)]))), [byStep]);

  useEffect(() => {
    let cancelled = false;
    const lay: any[] = [];
    let edgeList: Edge[] = [];
    // the steps inside each sub-pipeline frame, at any depth: their arrows are merged into one from or to the frame
    const members: Record<string, string[]> = {};
    const slots: Record<string, string[]> = JSON.parse(slotNames);
    for (const phase of pipeline.phases) {
      const pid = `phase:${phase.id}`;
      lay.push({ id: pid, width: 200, height: 80 });
      for (const need of phase.needs) edgeList.push({ id: `${need}->${phase.id}`, source: `phase:${need}`, target: pid, className: "phase-edge" });
      const groups = new Set<string>();
      // the finally steps in a lane of their own, after the steps of the phase: they run in the end whatever
      // happened (cancel and kill included), their states shown live like the other steps
      const lane = `${pid}/${FINALLY_LANE}`;
      const hasFinally = phase.steps.some((s: any) => s.part === "finally");
      // and the other steps in a frame of their own then, beside it: one arrow from it to the lane
      const stepsLane = `${pid}/${STEPS_LANE}`;
      if (hasFinally) {
        lay.push({ id: stepsLane, width: 170, height: 60, parent: pid, minWidth: 170 });
        lay.push({ id: lane, width: 170, height: 60, parent: pid, minWidth: 170 });
        members[stepsLane] = phase.steps.filter((s: any) => s.part === "steps").map((s: any) => `${pid}/${s.id}`);
      }
      for (const s of phase.steps) {
        // nested sub-pipeline frames: 'up', then 'up.inner'...
        const parts = s.group ? s.group.split(".") : [];
        let parent = s.part === "finally" ? lane : hasFinally ? stepsLane : pid;
        for (let i = 1; i <= parts.length; i++) {
          const g = `${pid}/${parts.slice(0, i).join(".")}/${s.part}`;
          if (!groups.has(g)) {
            groups.add(g);
            lay.push({ id: g, width: 160, height: 60, parent });
          }
          (members[g] ||= []).push(`${pid}/${s.id}`);
          parent = g;
        }
        lay.push({ id: `${pid}/${s.id}`, width: 150, height: 56 + slotRows(slots[`${phase.id}:${s.id}`]) * SLOT_ROW, parent });
        for (const n of s.needs) edgeList.push({ id: `${phase.id}:${n}->${s.id}`, source: `${pid}/${n}`, target: `${pid}/${s.id}` });
      }
      // the finally lane after every last step of the phase
      if (hasFinally) {
        const lasts = phase.steps.filter((s: any) => s.part === "steps" && !phase.steps.some((o: any) => o.needs.includes(s.id)));
        for (const l of lasts) edgeList.push({ id: `${phase.id}:${l.id}~>finally`, source: `${pid}/${l.id}`, target: lane, className: "finally-edge" });
      }
    }
    // the comment cards of each sub-pipeline, at the bottom of its frame (one frame per 'uses' step): room for them
    // there, below its steps, and a frame wide enough for them side by side
    const groupCards: Record<string, { card: any; height: number }[]> = {};
    for (const phase of pipeline.phases) {
      for (const c of phase.comments || []) {
        const frame = c.group ? `phase:${phase.id}/${c.group}/${c.part || "steps"}` : "";
        if (frame && lay.some((n) => n.id === frame)) (groupCards[frame] ||= []).push({ card: c, height: commentHeight(c.text) });
      }
    }
    for (const [frame, cards] of Object.entries(groupCards)) {
      const n = lay.find((l) => l.id === frame);
      n.padding = `[top=36,left=16,bottom=${16 + Math.max(...cards.map((c) => c.height)) + 14},right=16]`;
      n.minWidth = 32 + cards.length * COMMENT_WIDTH + (cards.length - 1) * 12;
    }
    // one arrow from a sub-pipeline rather than one from each of its last steps (to the finally lane, or to the
    // steps after it), and one into it rather than one to each of its first steps
    edgeList = mergeGroupEdges(edgeList, members);
    const crossPhase = edgeList.filter((e) => e.className === "phase-edge");
    layout(lay, edgeList.filter((e) => e.className !== "phase-edge").concat(crossPhase).map((e) => ({ id: e.id, source: e.source, target: e.target }))).then((placed) => {
      if (cancelled) return;
      const list: Node[] = [];
      for (const n of lay) {
        const p = placed[n.id];
        if (!p) continue;
        const isFrame = n.id.startsWith("phase:") && (n.id.split("/").length === 1 || n.id.endsWith("/steps") || n.id.endsWith("/finally"));
        const [phaseId, rest] = [n.id.split("/")[0].slice(6), n.id.split("/").slice(1)];
        const base = { id: n.id, position: { x: p.x, y: p.y }, ...(n.parent ? { parentId: n.parent, extent: "parent" as const } : {}), draggable: false };
        if (rest.length === 1 && rest[0] === STEPS_LANE) {
          list.push({ ...base, type: "frame", data: { label: "steps", kind: "steps", phase: phaseId }, style: { width: p.width, height: p.height }, selectable: false });
        } else if (rest.length === 1 && rest[0] === FINALLY_LANE) {
          list.push({ ...base, type: "frame", data: { label: tr("finally · always runs"), kind: "finally", phase: phaseId }, style: { width: p.width, height: p.height }, selectable: false });
        } else if (isFrame) {
          const label = rest.length ? tr("{0} (sub-pipeline{1})", rest[0], rest[1] === "finally" ? ", finally" : "") : tr("phase {0}", phaseId);
          list.push({ ...base, type: "frame", data: { label, kind: rest.length ? "sub" : "phase", phase: phaseId }, style: { width: p.width, height: p.height }, selectable: false });
        } else {
          const step = pipeline.phases.find((ph: any) => ph.id === phaseId).steps.find((s: any) => s.id === rest.join("/"));
          list.push({ ...base, type: "step", data: { step, phase: phaseId }, style: { width: p.width } });
        }
      }
      // the comment cards of each phase (notes, never run), side by side under its frame, and those of its
      // sub-pipelines at the bottom of theirs (or under the phase when their frame is not drawn)
      // (a card pinned to a step says which: the run graph is laid out otherwise than the Editor's)
      const cardData = (c: any) => (typeof c === "string" ? { text: c } : { text: c.text, pin: c.step || undefined, color: c.color || undefined });
      for (const phase of pipeline.phases) {
        const p = placed[`phase:${phase.id}`];
        if (!p) continue;
        let free = 0;
        (phase.comments || []).forEach((c: any, i: number) => {
          const frame = c.group ? `phase:${phase.id}/${c.group}/${c.part || "steps"}` : "";
          const id = `comment:${phase.id}:${i}`;
          const style = { width: COMMENT_WIDTH };
          const g = groupCards[frame] && placed[frame];
          if (g) {
            const at = groupCards[frame].findIndex((x) => x.card === c);
            const room = Math.max(...groupCards[frame].map((x) => x.height));
            list.push({ id, type: "comment", parentId: frame, extent: "parent", position: { x: 16 + at * (COMMENT_WIDTH + 12), y: g.height - room - 16 },
              data: cardData(c), style, draggable: false, selectable: false });
          } else {
            list.push({ id, type: "comment", position: { x: p.x + (free++) * (COMMENT_WIDTH + 12), y: p.y + p.height + 16 },
              data: cardData(c), style, draggable: false, selectable: false });
          }
        });
      }
      // a pinned card: a line to its step (an id of its phase, or of its sub-pipeline under its 'uses' step)
      const pins: Edge[] = [];
      for (const phase of pipeline.phases) {
        (phase.comments || []).forEach((c: any, i: number) => {
          // (pinned to a 'uses' step: to the frame of its sub-pipeline)
          const step = typeof c === "object" && c.step ? `phase:${phase.id}/${c.group ? `${c.group}.` : ""}${c.step}` : "";
          const node = step && [step, `${step}/steps`, `${step}/finally`].find((id) => list.some((n) => n.id === id));
          if (node) pins.push(pinEdge(`comment:${phase.id}:${i}`, node));
        });
      }
      setNodes(list);
      setEdges(pins.concat(edgeList.map((e) => ({
        ...e, markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 },
        style: e.className === "finally-edge" ? { strokeDasharray: "4 3", opacity: 0.5 } : e.className === "phase-edge" ? { strokeWidth: 2 } : undefined,
      }))));
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [structure, slotNames]);

  const live = nodes.map((n) => {
    if (n.type === "comment") return n;
    if (n.type === "frame") {
      const { phase, kind } = n.data as any;
      if (kind === "finally") {
        // the state of the finally steps once one has started, running while one runs
        const finals = new Set(pipeline.phases.find((ph: any) => ph.id === phase)?.steps.filter((s: any) => s.part === "finally").map((s: any) => s.id));
        const states = records.filter((r) => r.phase === phase && finals.has(r.id)).map((r) => r.state);
        return { ...n, data: { ...n.data, state: states.length ? worst(states) : undefined } };
      }
      if (kind !== "phase") return n;
      const states = records.filter((r) => r.phase === phase).map((r) => r.state);
      return { ...n, data: { ...n.data, state: states.length ? worst(states) : undefined } };
    }
    const { step, phase } = n.data as any;
    const items = byStep[`${phase}:${step.id}`] || [];
    const state = items.length ? worst(items.map((i) => i.state)) : "pending";
    const target = step.slot || (Array.isArray(step.for_each) ? step.for_each.join(", ") : step.for_each) || "";
    // an exploit step: how many of its checks are met, once it has run
    const checks: any[] | undefined = step.action === "exploit" ? items[0]?.exploit?.checks : undefined;
    const met = checks ? tr("{0}/{1} checks", checks.filter(checkMet).length, checks.length) : "";
    // a do: step's command parameters, once it has run (the values it ran with)
    const params: Record<string, any> | undefined = items.find((i: any) => i.lab_command?.params)?.lab_command?.params;
    const paramText = params ? Object.entries(params).map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join(", ") : "";
    return {
      ...n, data: {
        ...n.data, label: step.id.split(".").pop(), action: `${step.action === "do" ? step.do : step.action}${target ? ` · ${target}` : ""}${paramText ? ` · ${paramText.length > 40 ? paramText.slice(0, 39) + "…" : paramText}` : ""}${met ? ` · ${met}` : ""}`,
        state, items, part: step.part, selected: isOfStep(selected, phase, step.id), ...breakpointOf(control, phase, step, state),
        paused: (control?.paused || []).some((p: any) => p.step === `${phase}:${step.id}`),
        timedOut: timedOut === `${phase}:${step.id}`,
        selectedSlot: isOfStep(selected, phase, step.id) ? (selected!.match(/\[(.*)\]$/)?.[1] ?? slotOf(items[0])) : null,
        onPickSlot: (slot: string) => onSelect(stepKey(phase, step.id, slot), step, phase),
        title: tr("{0}:{1}\n{2}{3}{4}{5}\nneeds: {6}\n{7}", phase, step.id, step.action, step.do ? " " + step.do : "", paramText ? `\nparameters: ${paramText}` : "", step.if ? `\nif ${step.if}` : "", step.needs.join(", ") || "-", items.map((i: any) => `${slotOf(i) || "-"}: ${i.state}${i.reason ? " (" + i.reason + ")" : ""}`).join("\n")),
      },
    };
  });

  const focusNode = focus ? `phase:${focus.slice(0, focus.indexOf(":"))}/${focus.slice(focus.indexOf(":") + 1)}` : null;
  useEffect(() => {
    const f = flow.current;
    if (!f || !focusNode || !nodes.some((n) => n.id === focusNode)) return;
    const n = f.getInternalNode(focusNode);
    if (!n?.measured.width) return;
    const { x, y } = n.internals.positionAbsolute;
    // the step at focusAt of the width: the center of the view moved right of it by (0.5 - focusAt) of the width
    const zoom = f.getZoom();
    const shift = ((box.current?.clientWidth || 0) * (0.5 - focusAt)) / zoom;
    f.setCenter(x + n.measured.width / 2 + shift, y + (n.measured.height || 0) / 2, { zoom, duration: 400 });
  }, [focusNode, nodes]);

  return (
    <div className={classes("graph-box", className)} ref={box}>
      <ReactFlow nodes={live} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} fitView minZoom={0.2} onInit={(f) => { flow.current = f as any; }}
        // the sizes React Flow measures are kept in the nodes: a node given again without them is hidden until
        // measured again, which does not happen when its size did not change (the graph went blank on an update)
        onNodesChange={(changes) => setNodes((ns) => applyNodeChanges(changes.filter((c) => c.type === "dimensions"), ns))} nodesConnectable={false} proOptions={{ hideAttribution: true }}
        onPaneClick={() => onBackground?.()}
        onNodeClick={(_, n) => {
          if (n.type !== "step") return onBackground?.();
          const { step, phase } = n.data as any;
          const items = byStep[`${phase}:${step.id}`] || [];
          onSelect(stepKey(phase, step.id, slotOf(items[0])), step, phase);
        }}>
        <Background gap={16} />
        <Controls showInteractive={false} />
      </ReactFlow>
    </div>
  );
}

/** The lines of a log rendered at a time: a big log renders slowly, so it is shown by windows of lines, the next
 *  ones rendered when scrolling reaches the bottom (or the top) of those shown. */
const LOG_LINES_SHOWN = 2000;

export function LogTail({ runId, step, live }: { runId: string; step: string; live: boolean }) {
  const [text, setText] = useState("");
  const [loaded, setLoaded] = useState(false);          // the first answer came: an empty log is then "no output yet"
  const [error, setError] = useState<string | null>(null);
  const offset = useRef(0);
  const box = useRef<HTMLPreElement>(null);
  // follow: a live log shows its end as it grows; an ended one opens at its start, to read down
  const [follow, setFollow] = useState(live);
  const [win, setWin] = useState<{ start: number; end: number } | null>(null);   // the lines shown
  const keepFromBottom = useRef<number | null>(null);   // lines added above: keep what was in view where it was
  useEffect(() => {
    setText("");
    setLoaded(false);
    setError(null);
    setWin(null);
    offset.current = 0;
    let stop = false;
    let busy = false;                                     // one request at a time: a big log takes more than a tick
    const tick = async () => {
      if (busy) return;
      busy = true;
      try {
        const { text: chunk, size } = await getText(`runs/${runId}/logs/${encodeURIComponent(step)}?offset=${offset.current}`);
        if (stop) return;
        if (chunk) setText((t) => t + chunk);
        offset.current = size ?? offset.current + chunk.length;
        setLoaded(true);
      } catch (e: any) {
        if (!stop) setError(e.message);
      } finally {
        busy = false;
      }
    };
    tick();
    const timer = live ? window.setInterval(tick, 1000) : undefined;
    return () => {
      stop = true;
      if (timer) window.clearInterval(timer);
    };
  }, [runId, step, live]);
  const lines = useMemo(() => {
    const all = text.split("\n");
    if (all.length && all[all.length - 1] === "") all.pop();
    return all;
  }, [text]);
  const total = lines.length;
  // the window: at the end when following, else from where it was (at first, the start)
  const shownWin = follow
    ? { start: Math.min(win?.start ?? Infinity, Math.max(0, total - LOG_LINES_SHOWN)), end: total }
    : win ?? { start: 0, end: Math.min(total, LOG_LINES_SHOWN) };
  const { start, end } = shownWin;
  const shown = useMemo(() => <ConsoleText text={lines.slice(start, end).join("\n")} />, [lines, start, end]);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    if (follow) el.scrollTop = el.scrollHeight;
    else if (keepFromBottom.current !== null) {
      el.scrollTop = el.scrollHeight - keepFromBottom.current;
      keepFromBottom.current = null;
    }
  }, [shown, follow]);
  const onScroll = () => {
    const el = box.current;
    if (!el) return;
    const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 40;
    const atTop = el.scrollTop < 40;
    if (follow && !atBottom) {                            // the user scrolled up: stop following, keep the lines in view
      setFollow(false);
      if (atTop && start > 0) {
        keepFromBottom.current = el.scrollHeight - el.scrollTop;
        setWin({ start: Math.max(0, start - LOG_LINES_SHOWN), end });
      } else setWin(shownWin);
      return;
    }
    if (!follow && atBottom && end < total) setWin({ start, end: Math.min(total, end + LOG_LINES_SHOWN) });
    else if (!follow && atTop && start > 0) {
      keepFromBottom.current = el.scrollHeight - el.scrollTop;
      setWin({ start: Math.max(0, start - LOG_LINES_SHOWN), end });
    }
  };
  const followNow = (on: boolean) => {
    setFollow(on);
    setWin(on ? null : shownWin);
  };
  return (
    <div className="log-tail">
      <div className="file-view-head">
        <code className="log-step" title={step}>{step}</code>
        {loaded && offset.current > 0 && <span className="muted small" title={tr("The size of the log: {0} lines", total.toLocaleString())}>{logSize(offset.current)}</span>}
        <label className="toggle" title={tr("Show the end of the log, as it grows")}><input type="checkbox" checked={follow} onChange={(e) => followNow(e.target.checked)} />{" "}{tr("follow")}</label>
        <a className="button small" href={url(`runs/${runId}/logs/${encodeURIComponent(step)}`)} target="_blank" rel="noreferrer">{tr("raw")}</a>
      </div>
      {error && <div className="error-box">{error}</div>}
      <pre className="log" ref={box} onScroll={onScroll}>
        {start > 0 && <div className="log-more">{start.toLocaleString()} lines above: scroll up to show them</div>}
        {text ? shown : error ? "" : loaded ? "(no output yet)" : <Spinner text={tr("Loading the log…")} />}
        {end < total && <div className="log-more">{(total - end).toLocaleString()} lines below: scroll down to show them</div>}
      </pre>
    </div>
  );
}

/** A size in bytes, for a person. */
function logSize(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? tr("{0} kB", (bytes / 1024).toFixed(0)) : tr("{0} MB", (bytes / 1024 / 1024).toFixed(1));
}

/** In: "in 42 s", "in 2 min", or "now". */
function inTime(iso?: string | null): string {
  if (!iso) return "";
  const s = Math.round((new Date(iso).getTime() - Date.now()) / 1000);
  return s <= 0 ? "now" : s < 90 ? tr("in {0} s", s) : tr("in {0} min", Math.round(s / 60));
}

const clock = (iso?: string | null) => (iso ? new Date(iso).toLocaleTimeString() : "");

/** Why the run, or its next phase, has not started: since when, what is missing, when it is checked again, and
 * a button to check now (README section 9). */
function WaitBanner({ run, onRetry }: { run: any; onRetry: () => void }) {
  const w = run.wait;
  useTick(true);
  const [busy, setBusy] = useState(false);
  const retry = async () => {
    setBusy(true);
    await attempt(() => post(`runs/${run.id}/retry`), tr("Checking again now"));
    setBusy(false);
    window.setTimeout(onRetry, 600);
  };
  const what = w.phase ? <>{trx("Phase {0} could not start yet", <strong>{w.phase}</strong>)}</> : <>{tr("The run has not started yet")}</>;
  const tries = w.max_attempts && w.attempts ? tr(" (failed {0} of {1} allowed times: the run ends in error at the {2}{3})", w.attempts, w.max_attempts, w.max_attempts, w.max_attempts === 2 ? "nd" : w.max_attempts === 3 ? "rd" : "th") : "";
  let when: ReactNode;
  if (w.cause === "selftest_running") when = <>{trx("{0} Self-testing what it needs before it takes it…", <Spinner />)}</>;
  else if (w.cause === "selftest" && w.every >= 30) when = <>{trx("A self-test failed{0}. What failed is given back and tried again at {1} ({2}), or now with Retry.", tries, clock(w.next_check), inTime(w.next_check))}</>;
  else if (w.cause === "selftest") when = <>{trx("A self-test failed{0}. What failed is out of service until a self-test passes: by itself when it turns idle again (at most once a minute), or now with Retry, which tests it again. Other resources are checked every {1} s.", tries, w.every)}</>;
  else if (w.cause === "requeued") when = <>{trx("The self-test failed{0}: the run is back at the head of the queue, and is checked on any lab change or every {1} s (next {2}).", tries, w.every, inTime(w.next_check))}</>;
  else when = <>{trx("Checked again every {0} s, and at once when the lab changes: it starts as soon as what it needs is free.", w.every)}</>;
  return (
    <div className="banner info wait-banner">
      <div className="wait-head">
        <span>{what}{w.since && <span className="muted">{" "}{trx("· waiting since {0} ({1})", clock(w.since), <Elapsed from={w.since} />)}</span>}</span>
        <span className="spacer" />
        {w.cause !== "selftest_running" && <button className="small" disabled={busy} onClick={retry} title={tr("Check now whether it can start, instead of at the next check")}>{busy ? tr("Checking…") : tr("Retry now")}</button>}
      </div>
      {w.reasons?.length > 0 && <ul className="wait-reasons">{w.reasons.map((x: string) => <li key={x}>{x}</li>)}</ul>}
      <div className="small">{when}{w.checked_at && <span className="muted">{" "}{trx("Last check {0}.", clock(w.checked_at))}</span>}</div>
    </div>
  );
}

export function RunPage({ id, tab: asked, editor, file, line }: { id: string; tab: string; editor?: boolean; file?: string | null; line?: number | null }) {
  // the Results tab was merged into Files (a link to it opens Files): the run folder, unpacked again from the zip when gone
  const tab = asked === "results" ? "files" : asked;
  const run = useResource<any>(`runs/${id}`, ["run", "phase", "step", "manual_operation", "pause", "intervention", "review"], (d) => !d.run || String(d.run).startsWith(id));
  const pipeline = useResource<any>(`runs/${id}/pipeline`, []);
  // the issues bound to its failures (SPEC §11.3), once it ended
  const known = useRunIssues(run.data?.id || null, ["done", "cancelled"].includes(run.data?.state));
  const labelOf = useLabels();
  const [selected, setSelected] = useState<string | null>(null);
  // the step running now is followed (selected, its log shown, brought into view) until another step is picked by
  // hand; picking a step that is running (or the button) follows again, to the next step when it starts
  const [pinned, setPinned] = useState(false);
  const r = run.data;
  const records: any[] = r?.steps || [];
  const live = r && (ACTIVE.includes(r.state) || ["queued", "waiting_resources"].includes(r.state));
  const running = records.filter((s) => s.state === "running").sort((a, b) => String(b.started || "").localeCompare(String(a.started || "")))[0];
  const runningKey = running ? stepKey(running.phase, running.id, slotOf(running)) : null;
  // whether a key ('phase:id' for the whole step, or 'phase:id[slot]') is of a step running now
  const isRunningKey = (key: string | null) => !!key && records.some((s) => s.state === "running"
    && (stepKey(s.phase, s.id, slotOf(s)) === key || key === `${s.phase}:${s.id}`));
  // the details of the selected step: a panel over the right of the graph, opened by a click on a step, closed with
  // its × or Escape (the running step is still followed, selected, while it is closed)
  const [panel, setPanel] = useState(false);
  useEffect(() => {
    if (!panel) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setPanel(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [panel]);
  const pick = (key: string | null) => {
    setSelected(key);
    setPinned(!(live && isRunningKey(key)));
  };
  const followRunning = () => {
    if (runningKey) setSelected(runningKey);
    setPinned(false);
  };
  // a step that starts is selected when following (not on a resume: the running step picked stays selected)
  useEffect(() => {
    if (!pinned && runningKey && runningKey !== selected) setSelected(runningKey);
  }, [runningKey]);
  // the finally steps of each phase ('phase:step'), marked as such in the list of steps
  const finals = useMemo(() => new Set<string>((pipeline.data?.phases || []).flatMap((ph: any) => ph.steps.filter((s: any) => s.part === "finally").map((s: any) => `${ph.id}:${s.id}`))), [pipeline.data]);
  const recordFor = (key: string) => records.find((s) => stepKey(s.phase, s.id, slotOf(s)) === key);
  // the log to show: the selected record, or the first slot of a step run on several; none before it starts
  const logRecord = selected ? recordFor(selected) || records.find((s) => selected === `${s.phase}:${s.id}`) : null;
  const logKey = logRecord ? stepKey(logRecord.phase, logRecord.id, slotOf(logRecord)) : null;
  // the step selected ('phase:id' or 'phase:id[slot]'), started or not
  const selectedStep = selected ? { phase: selected.slice(0, selected.indexOf(":")), id: selected.slice(selected.indexOf(":") + 1).replace(/\[.*\]$/, "") } : null;
  if (run.error) return <div className="page"><div className="error-box">{run.error}</div></div>;
  if (!r) return <div className="page muted">{tr("Loading…")}</div>;
  const tabs: [string, string][] = [["pipeline", tr("Pipeline")], ["steps", tr("Steps ({0})", records.length)], ["files", tr("Files")], ["resources", tr("Resources")]];
  if (r.has_description) tabs.push(["description", tr("Description")]);
  tabs.push(["requirements", tr("Requirements")]);
  const ended = ["done", "cancelled"].includes(r.state);
  if (ended) tabs.push(["review", r.review?.state === "open" ? tr("Review (open)") : tr("Review")]);
  const knownIssues = (known.data?.targets || []).reduce((n: number, t: any) => n + (t.issues?.length || 0), 0);
  if (ended && (known.data?.sources?.length || known.data?.bindings?.length)) tabs.push(["issues", knownIssues ? tr("Issues ({0})", knownIssues) : tr("Issues")]);
  // the steps and checks as reviewed (SPEC §11.1): the run's own records stay as they ran
  const reviewedState = (s: any) => r.review?.steps?.find((x: any) => x.step === stepKey(s.phase, s.id, slotOf(s)));
  return (
    // the pipeline and the steps take the whole width of the screen, an ultra-wide one too; the other tabs keep the page's
    <div className={classes("page run-page", (tab === "pipeline" || tab === "steps") && "full-width")}>
      <div className="page-head">
        <h2>{r.testdef}</h2>
        <RunStateBadge run={r} />
        <ReviewedVerdict verdict={r.review?.verdict ?? r.verdict} raw={r.review?.raw_verdict} />
        <ReviewStateBadge review={r.review} />
        {ended && <TargetIssues runId={r.id} known={known.data} target={{ kind: "run" }} label={tr("the verdict")} onChanged={known.refresh} />}
        <span className="spacer" />
        {r.state === "queued" || r.state === "waiting_resources" ? <>{trx("priority {0}", <PriorityInput run={r} onDone={run.refresh} />)}</> : null}
        {live && <StepModeControl run={r} pipeline={pipeline.data} onChanged={run.refresh} />}
        {live && <button onClick={() => abort(r, "cancel")} {...needs("editor")}>{tr("Cancel")}</button>}
        {live && <button className="danger" onClick={() => abort(r, "kill")} {...needs("editor")}>{tr("Kill")}</button>}
        {["done", "cancelled"].includes(r.state) && r.campaign_run && <button title={tr("Run its datapack again in its campaign, unchanged: a new run, this one kept as an earlier attempt")}
          onClick={() => rerun(r).then((n: any) => { if (n?.id) window.location.hash = `#/runs/${n.id}`; })}>{tr("Run again")}</button>}
        {["done", "cancelled"].includes(r.state) && !r.campaign_run && <button title={tr("Clean its outputs and put the datapack back in the queue")} onClick={() => repost(r).then(() => { run.refresh(); pipeline.refresh(); })}>{tr("Re-post")}</button>}
        {r.results && <a className="button" href={url(`runs/${r.id}/files/results.zip?results=true`)}>{tr("Results zip")}</a>}
        {ended && <ExportButton kind="run" id={r.id} />}
        {editor && <EditRunTestdef runId={r.id} testdef={r.testdef} />}
      </div>
      <div className="run-facts">
        <span>{trx("run {0}", <code>{r.id}</code>)}</span>
        <span title={r.name}>{trx("datapack {0}", <code>{r.name}</code>)}</span>
        <span title={time(r.submitted_at)}>{trx("submitted {0}", ago(r.submitted_at))}</span>
        {r.activated_at && <span>{ENDED.includes(r.verdict) || r.ended_at ? "ran" : tr("running for")} <Elapsed from={r.activated_at} to={r.ended_at} /></span>}
        {r.phase && <span>{trx("phase {0}", <strong>{r.phase}</strong>)}</span>}
        {r.binding && <span className="run-binding">{tr("on")}{" "}{Object.entries(r.binding.stage_slots || r.binding.realms || r.binding.stages || {}).map(([l, c]) => <span key={"s" + l}><Named kind="stage_slot" name={l} />=<Named kind="stage" name={c as string} /></span>)}
          {Object.entries(r.binding.slots || r.binding.components || {}).map(([l, c]) => <span key={l}><Named kind="slot" name={l} />=<Named kind="component" name={c as string}>{labelOf(c as string)}</Named></span>)}</span>}
        <Badge value={r.conform ? "conform" : "non-conform"} />
      </div>
      {r.campaign_run && <div className="muted small">{trx("part of campaign run {0}{1}", <a href={`#/campaigns/${r.campaign_run}`}>{r.campaign_run}</a>, r.rerun_of && <>{" "}{trx("· runs again the datapack of run {0}", <a href={`#/runs/${r.rerun_of}`}>{r.rerun_of}</a>)}</>)}</div>}
      <ManualOperations runId={r.id} records={records} onAnswered={run.refresh} />
      <PauseBanners run={r} onChanged={run.refresh} />
      {r.control?.timed_out ? <BreakpointTimeoutBanner run={r} /> : r.reason && <div className="banner warn">{r.reason}</div>}
      {r.wait ? <WaitBanner run={r} onRetry={run.refresh} /> : r.waiting_for && <div className="banner info">{trx("Waiting for: {0}", r.waiting_for)}</div>}
      {r.inputs?.conform === false && (
        <div className="banner warn">
          {trx("{0} input file(s) were changed on their target during the run ({1}): the run is non-conform. {2}", r.inputs.modified.length,
            [...new Set<string>(r.inputs.modified.map((m: any) => m.slot))].join(", "),
            <a href={`#/runs/${encodeURIComponent(r.id)}?tab=files`}>{tr("See them in the Files tab")}</a>)}
        </div>
      )}
      {(r.nonconform || []).length > 0 && <details className="small"><summary>{tr("Why it is non-conform")}</summary><ul>{r.nonconform.map((n: string) => <li key={n}>{n}</li>)}</ul></details>}
      {(r.warnings || []).length > 0 && <ul className="warn-list">{r.warnings.map((w: string) => <li key={w}>{w}</li>)}</ul>}
      <Interventions items={r.interventions} />
      <div className="tabs">
        {tabs.map(([key, label]) => <button key={key} className={tab === key ? "selected" : ""} onClick={() => setQuery("tab", key)}>{label}</button>)}
      </div>
      {tab === "pipeline" && (
        <>
          {live && <UpcomingBreakpoints run={r} pipeline={pipeline.data} records={records} onPick={(k) => { pick(k); setPanel(true); }} />}
          <div className="run-pipeline">
            {pipeline.data ? <RunGraph pipeline={pipeline.data} records={records} selected={selected} onSelect={(k) => { pick(k); setPanel(true); }} onBackground={() => setPanel(false)} control={live ? r.control : undefined} timedOut={r.control?.timed_out?.step}
              focus={!pinned && running ? `${running.phase}:${running.id}` : null} focusAt={1 / 3} className="run-graph" />
              : <p className="muted">{pipeline.error || tr("Loading the pipeline…")}</p>}
            {live && (pinned || !selected) && runningKey && <button className="small run-follow" onClick={followRunning} title={tr("Select the step running now, and keep following the steps as they run (clicking a running step does it too)")}>{tr("Follow the running step")}</button>}
            {panel && selected && (
              <div className="run-step-overlay">
                <button className="link run-step-close" onClick={() => setPanel(false)} title={tr("Close (Escape): the pipeline takes the whole width")} aria-label={tr("Close")}>×</button>
                {live && !pinned && runningKey && <p className="muted small">{tr("Following the running step: click another to stop, a running one to follow again.")}</p>}
                <StepActions run={r} pipeline={pipeline.data} phase={selectedStep!.phase} stepId={selectedStep!.id} record={logRecord}
                  part={finals.has(`${selectedStep!.phase}:${selectedStep!.id}`) ? "finally" : undefined} onChanged={run.refresh} />
                <StepFacts record={logRecord} records={records.filter((s) => isOfStep(selected, s.phase, s.id))} />
                {!logRecord?.started && <StepCommand runId={r.id} phase={selectedStep!.phase} step={selectedStep!.id} slot={selected!.match(/\[(.*)\]$/)?.[1]} />}
                {editor && logRecord && <EditLabCommand record={logRecord} />}
                <StepFiles runId={r.id} record={logRecord} records={records.filter((s) => isOfStep(selected, s.phase, s.id))} />
                <ExploitProgress runId={r.id} record={logRecord} />
                <ExploitChecks runId={r.id} record={logRecord} run={r} onReviewed={run.refresh} known={known.data} onIssues={known.refresh} />
                {ended && logRecord && <StepReview run={r} record={logRecord} onDone={run.refresh} known={known.data} onIssues={known.refresh} />}
                {logKey && <LogTail key={logKey} runId={r.id} step={logKey} live={!!live && !ENDED.includes(logRecord?.state)} />}
              </div>
            )}
          </div>
          <p className="muted small">{tr("Click a step to see its details and log. Colors: green succeeded, blue pulsing running, red failed or error, grey pending or skipped; the finally steps, in their dashed lane after the steps, always run at the end, cancel and kill included.")}</p>
        </>
      )}
      {tab === "steps" && (
        <div className="split run-split">
          <div className="split-main scroll">
            <table className="grid compact">
              <thead><tr><th>{tr("Step")}</th><th>{tr("State")}</th><th>{tr("Started")}</th><th>{tr("Duration")}</th><th>{tr("Exit")}</th><th>{tr("Tries")}</th><th>{tr("Reason")}</th></tr></thead>
              <tbody>
                {records.map((s) => {
                  const key = stepKey(s.phase, s.id, slotOf(s));
                  return (
                    <tr key={key} className={classes("clickable", selected === key && "selected")} onClick={() => pick(key)}>
                      <td><code>{key}</code>{finals.has(`${s.phase}:${s.id}`) && <> <span className="chip finally-tag" title={tr("a finally step: it runs at the end of its phase whatever happened")}>{tr("finally")}</span></>}{s.via && <> <ViaTag via={s.via} title={tr("its command ran on {0}, which reaches the component of slot {1}", s.via, slotOf(s))} /></>}</td><td><ReviewedVerdict verdict={reviewedState(s)?.state ?? s.state} raw={reviewedState(s)?.raw_state} /></td><td>{s.started ? time(s.started) : ""}</td>
                      <td>{s.started ? <Elapsed from={s.started} to={s.ended || (live ? null : r.ended_at)} /> : ""}</td><td>{s.exit_status ?? ""}</td><td>{s.attempts || ""}</td>
                      <td className="reason">{s.reason}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {records.length === 0 && <p className="muted">{tr("No step has started yet.")}</p>}
          </div>
          <div className="split-side">
            {ended && logRecord && <StepReview run={r} record={logRecord} onDone={run.refresh} known={known.data} onIssues={known.refresh} />}
            {editor && logRecord && <EditLabCommand record={logRecord} />}
            {selected && <StepFiles runId={r.id} record={logRecord} records={records.filter((s) => isOfStep(selected, s.phase, s.id))} />}
            {logKey && <LogTail key={logKey} runId={r.id} step={logKey} live={!!live && !ENDED.includes(logRecord?.state)} />}
          </div>
        </div>
      )}
      {tab === "files" && <FileBrowser base={`runs/${r.id}/files`} plot={editor ? `plot/runs/${r.id}` : undefined}
        initial={file || undefined} line={line} inputs={r.inputs?.modified} />}
      {tab === "resources" && <ResourcesTab runId={r.id} ended={!live} />}
      {tab === "description" && r.has_description && <RunDescription runId={r.id} />}
      {tab === "requirements" && <RunsCoverage path={`runs/${r.id}/requirements`} events={["run", "step"]} report={false} title={tr("The requirements this test and its checks verify, by this run (in its report: the Report button above)")} />}
      {tab === "review" && ended && <RunReviewTab run={r} onChanged={run.refresh} />}
      {tab === "issues" && ended && <RunIssuesTab runId={r.id} known={known.data} onChanged={known.refresh} />}
    </div>
  );
}

/** Edit: opens the test definition the run was generated from in the Editor (in place, in a new browser tab), when
 *  a tests repository still has it (GET edit/runs/{id}/testdef); nothing when none has it any more. */
function EditRunTestdef({ runId, testdef }: { runId: string; testdef: string }) {
  const [where, setWhere] = useState<any>(null);
  useEffect(() => {
    let live = true;
    get<any>(`edit/runs/${runId}/testdef`).then((w) => live && setWhere(w)).catch(() => live && setWhere(null));
    return () => { live = false; };
  }, [runId]);
  if (!where?.repo) return null;
  const edit = () => openInNewTab((async () => {
    const s = await attempt(() => post("edit/sessions", { repo: where.repo, local: true }));
    return s ? { path: `edit/${s.id}`, query: { file: where.file } } : null;
  })());
  const how = where.match === "id" ? tr(" (found by its id {0}: the file it was generated from is gone)", testdef) : "";
  return (
    <button className="edit-testdef" onClick={edit}
      title={tr("Open its test definition {0} of {1} in the Editor, in a new browser tab: as it is now in the workspace, maybe changed since this run{2}", where.file, where.label, how)}>
      {trx("{0}Edit", <NavIcon name="edit" size={16} />)}
    </button>
  );
}

/** Where a lab command is defined, as the editor opens it: the file, its item, and the command to open there. The
 *  sources are those of the lab's resolution ("class M", "host H", "stage S"); a command its component lacks, or
 *  defined in a file this lab session cannot edit, opens its component in the inventory. */
function commandPlace(ctx: any, lc: { name: string; component: string; source: string }) {
  const [kind, ...rest] = String(lc.source || "").split(" ");
  const name = rest.join(" ");
  if (kind === "class" && ctx?.lab?.library?.[name]?.source)
    return { file: ctx.lab.library[name].source, item: `component:${name}`, command: lc.name };
  if (kind === "stage" && ctx?.inventory) return { file: ctx.inventory, item: `stage:${name}`, command: lc.name };
  if (kind === "host" && ctx?.inventory) return { file: ctx.inventory, item: `host:${name}`, command: lc.name };
  return ctx?.inventory ? { file: ctx.inventory, item: `host:${lc.component}`, command: lc.name } : {};
}

/** Opens the lab in the Editor (in place, in a new browser tab) on a lab command, where it is defined (commandPlace):
 *  the Run page's step and the Infra tab's Commands dialog. */
export function editLabCommand(lc: { name: string; component: string; source: string }) {
  openInNewTab((async () => {
    const s = await attempt(() => post("edit/sessions", { repo: "lab", local: true }));
    if (!s) return null;
    const ctx = await get<any>(`edit/sessions/${s.id}/context`).catch(() => null);
    return { path: `edit/${s.id}`, query: commandPlace(ctx, lc) };
  })());
}

/** The lab command a 'do:' step ran (whatever its state), and an Edit button opening the lab editor (in a new tab) on
 *  it, where it is defined: its class, its stage's or its own overrides in the inventory, or a host it extends. It is
 *  framed as a problem when the step failed. */
function EditLabCommand({ record }: { record: any }) {
  const lc = record?.lab_command;
  if (!lc) return null;
  const failed = ["failed", "error"].includes(record.state);
  const where = lc.source ? tr("defined in {0}", lc.source) : tr("not defined for {0}", lc.component);
  const edit = () => editLabCommand(lc);
  return (
    <div className={classes("edit-lab-command small", failed && "failed")}>
      <span>{trx("lab command {0} of {1} {2}", <code>{lc.name}</code>, <code>{lc.component}</code>, <span className="muted">({where})</span>)}</span>
      <button className="edit-testdef" onClick={edit}
        title={tr("Open the lab config in the Editor (in place), in a new browser tab, on the command '{0}' {1}", lc.name, lc.source ? `of ${lc.source}` : `(to implement it on ${lc.component})`)}>
        {trx("{0}Edit", <NavIcon name="edit" size={16} />)}
      </button>
    </div>
  );
}

const checkMet = (c: any) => ["SUCCESS", "ACCEPTED"].includes(String(c.status || "").toUpperCase());

/** A check's key in a review (SPEC §11.1): kind, step, criteria, scenario, check. */
const checkKey = (step: string, c: any) => `check|${step}|${c.criteria || ""}|${c.scenario || ""}|${c.check || ""}`;

/** An exploit step's checks (the criteria it ran on the run's outputs): each one's status as reviewed (accept,
 *  reject, comment once the run ended), and its report (as reviewed). */
function ExploitChecks({ runId, record, run, onReviewed, known, onIssues }: { runId: string; record: any; run?: any; onReviewed?: () => void;
  known?: any; onIssues?: () => void }) {
  const x = record?.exploit;
  if (!x || (record.state === "running" && !x.checks)) return null;     // running: its progress tells how far it is
  const step = stepKey(record.phase, record.id, slotOf(record));
  const review = run?.review;
  const ended = run && ["done", "cancelled"].includes(run.state);
  // each check as reviewed: its status, and the raw one when a review changed it
  const checks: any[] = (x.checks || []).map((c: any) => {
    const r = review?.checks?.find((y: any) => checkKey(y.step, y) === checkKey(step, c));
    return r?.raw_status ? { ...c, status: r.status, raw_status: r.raw_status } : c;
  });
  const bad = checks.filter((c) => !checkMet(c));
  return (
    <div className="exploit-checks small">
      <div>
        <strong>{checks.length - bad.length}{" "}{tr("of")}{" "}{checks.length}</strong>{" "}{tr("check(s) met")}{review?.checks?.some((c: any) => c.raw_status) ? tr(" (as reviewed)") : ""}
        {x.report && <> · <a href={url(`runs/${runId}/exploit/${encodeURIComponent(`${record.phase}:${record.id}`)}/report`)} target="_blank" rel="noreferrer">{tr("open the report")}</a></>}
        {x.folder && <span className="muted">{" "}{trx("· results in {0}", <code>{x.folder}</code>)}</span>}
      </div>
      {checks.length > 0 && (
        <table className="grid compact">
          <thead><tr><th>{tr("Criteria")}</th><th>{tr("Check")}</th><th>{tr("Status")}</th></tr></thead>
          <tbody>
            {[...bad, ...checks.filter(checkMet)].map((c, i) => (
              <tr key={i}>
                <td><code>{c.criteria}</code>{c.scenario && !String(c.criteria).endsWith(c.scenario) && <span className="muted"> · {c.scenario}</span>}</td>
                <td>{c.check || <span className="muted">{tr("the whole scenario")}</span>}
                  <ReviewNotes notes={review?.targets?.[checkKey(step, c)]} />
                  {ended && <ReviewButtons runId={runId} review={review} raw={c.raw_status || c.status} current={c.status}
                    target={{ kind: "check", step, criteria: c.criteria || "", scenario: c.scenario || "", check: c.check || "" }}
                    label={tr("check {0}", c.check || c.scenario)} onDone={() => onReviewed?.()} />}
                  {ended && !checkMet(c) && <TargetIssues runId={runId} known={known} label={tr("check {0}", c.check || c.scenario)} onChanged={() => onIssues?.()}
                    target={{ kind: "check", step, criteria: c.criteria || "", scenario: c.scenario || "", check: c.check || "" }} />}</td>
                <td><span className={classes("badge", checkMet(c) ? "ok" : "bad")}>{String(c.status).toLowerCase()}</span>
                  {c.raw_status && <div className="muted" title={tr("as the run gave it")}>{tr("raw")}{" "}{String(c.raw_status).toLowerCase()} <span className="reviewed-mark">✎</span></div>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** An exploit step's progress, as on the exploit Run page: the whole run, each session (criteria entry), each test run
 *  check by check, live while it runs and kept once it ended; a test run's name opens its mxp report once written. */
function ExploitProgress({ runId, record }: { runId: string; record: any }) {
  const x = record?.exploit;
  const running = record?.state === "running";
  if (!x || (!running && !x.progress)) return null;
  const reports = new Map<string, string>((x.testruns || []).map((t: any) => [`${t.session}/${t.testrun}`, t.report]));
  const seconds = (iso?: string) => (iso ? new Date(iso).getTime() / 1000 : null);
  return (
    <div className="exploit-step-progress">
      <RunProgressView sessions={x.sessions || []} progress={x.progress} running={running} started={seconds(record.started)}
        ended={running ? null : seconds(record.ended)} sessionsStatus={x.sessions_status}
        reportOf={(session, testrun) => {
          const rel = reports.get(`${session}/${testrun}`);
          return rel ? url(`runs/${runId}/files/${rel.split("/").map(encodeURIComponent).join("/")}`) : undefined;
        }} />
    </div>
  );
}

/** A step of an ended run: its state as reviewed, its review notes, accept, reject or comment on it. */
function StepReview({ run, record, onDone, known, onIssues }: { run: any; record: any; onDone: () => void; known?: any; onIssues?: () => void }) {
  const key = stepKey(record.phase, record.id, slotOf(record));
  const reviewed = run.review?.steps?.find((x: any) => x.step === key);
  if (!["succeeded", "failed", "error"].includes(record.state)) return null;
  return (
    <div className="step-review small">
      {reviewed?.raw_state && <div>{trx("As reviewed: {0}{1}", <ReviewedVerdict verdict={reviewed.state} raw={reviewed.raw_state} />, reviewed.reviewed === "checks" && <span className="muted">{" "}{tr("(by its checks)")}</span>)}</div>}
      <ReviewNotes notes={run.review?.targets?.[`step|${key}`]} />
      <ReviewButtons runId={run.id} review={run.review} raw={record.state} current={reviewed?.state ?? record.state}
        target={{ kind: "step", step: key }} label={tr("step {0}", key)} onDone={onDone} />
      {["failed", "error"].includes(reviewed?.state ?? record.state) &&
        <TargetIssues runId={run.id} known={known} target={{ kind: "step", step: key }} label={tr("step {0}", key)} onChanged={() => onIssues?.()} />}
    </div>
  );
}

/** What a step will run, shown before it runs: its own script, or the lab command of each slot on the component bound
 *  to it (or that would take it, the run not bound yet). A shell script shows its keys evaluated, each value showing
 *  its key when pointed at (as on the Lab page); the others as written. */
function StepCommand({ runId, phase, step, slot }: { runId: string; phase: string; step: string; slot?: string }) {
  const [info, setInfo] = useState<any>(null);
  useEffect(() => {
    let live = true;
    setInfo(null);
    get<any>(`runs/${runId}/steps/${encodeURIComponent(`${phase}:${step}`)}/command`).then((x) => live && setInfo(x)).catch(() => live && setInfo(null));
    return () => { live = false; };
  }, [runId, phase, step]);
  if (!info) return null;
  const commands: any[] = (info.commands || []).filter((c: any) => !slot || c.slot === slot);
  if (!info.script && !commands.length) return null;
  const code = (kind: string | undefined, text: string, segments?: any[]) => (
    <pre className="step-command-code mono small">{kind === "run" ? (segments ? <Rendered shell segments={segments} /> : <ShellCode text={text} />) : text}</pre>
  );
  const scriptSegments = info.script ? (slot && info.script.slots?.[slot]) || info.script.segments : undefined;
  return (
    <div className="step-command small">
      <div className="muted">{info.live ? tr("What it will run, its keys evaluated as the run sees them now (point at a value to see its key):")
        : tr("What it will run, its keys evaluated from the run's records, remote roots as configured (point at a value to see its key):")}</div>
      {info.script && code(info.script.kind, info.script.text, scriptSegments)}
      {commands.map((c) => (
        <div key={c.slot}>
          <div>{trx("lab command {0} of {1}{2}", <code>{c.name}</code>, c.component ? <code>{c.component}</code> : <span className="muted">{tr("(none)")}</span>,
            <span className="muted">{" · "}{[tr("slot {0}", c.slot), c.detach && tr("detached"), !c.bound && c.component && tr("not bound yet: as {0} would run it", c.component), c.source && tr("defined in {0}", c.source), c.via && tr("via {0}", c.via)].filter(Boolean).join(" · ")}</span>)}</div>
          {c.problem ? <div className="error-text">{c.problem}</div> : code(c.kind, c.text, c.segments)}
          {c.params_problem && <div className="error-text">{c.params_problem}</div>}
        </div>
      ))}
      {info.with && Object.keys(info.with).length > 0 && <div className="muted">{trx("with: {0}", <code>{Object.entries(info.with).map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join(", ")}</code>)}</div>}
    </div>
  );
}

/** The files a built-in deploy sent or a built-in collect kept (after its include and exclude), slot by slot: their
 *  path in the slot's input or output folder, and their size. Each opens in the Files tab; the slot picked is open. */
function StepFiles({ runId, record, records }: { runId: string; record: any; records: any[] }) {
  const done = records.filter((r) => r.files);
  if (!done.length) return null;
  const collect = done[0].files.action === "collect";
  const one = done.length === 1;
  return (
    <div className="step-files small">
      <div>
        <strong>{collect ? tr("Collected files") : tr("Deployed files")}</strong>
        {!one && <span className="muted">{" "}{tr("· {0} slots: {1} file(s), {2}", done.length, done.reduce((n, r) => n + r.files.count, 0), sizeText(done.reduce((n, r) => n + r.files.bytes, 0)))}</span>}
      </div>
      {done.map((r) => {
        const f = r.files;
        const slot = slotOf(r);
        return (
          <details key={slot} open={one || slotOf(record) === slot}>
            <summary>
              {!one && <><code>{slot}</code>{" · "}</>}{tr("{0} file(s), {1}", f.count, sizeText(f.bytes))}
              <span className="muted">{" · "}{collect ? trx("from {0} to {1}", <code>{f.remote}</code>, <code>{f.dir}</code>) : trx("from {0} to {1}", <code>{f.dir}</code>, <code>{f.remote}</code>)}</span>
            </summary>
            {f.count === 0 ? <div className="muted">{collect ? tr("Nothing was collected.") : tr("Nothing was deployed: the slot has no input.")}</div> : (
              <div className="step-files-list"><table className="grid compact">
                <thead><tr><th>{tr("File")}</th><th className="step-file-size">{tr("Size")}</th></tr></thead>
                <tbody>
                  {f.list.map((x: any) => (
                    <tr key={x.path}>
                      <td><a href={`#/runs/${encodeURIComponent(runId)}?tab=files&file=${encodeURIComponent(`${f.dir}/${x.path}`)}`}
                        title={tr("Open it in the Files tab")}><code>{x.path}</code></a></td>
                      <td className="step-file-size" title={tr("{0} bytes", x.size)}>{sizeText(x.size)}</td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            )}
            {f.more > 0 && <div className="muted">{tr("and {0} more file(s): see the Files tab", f.more)}</div>}
            {f.inputs && <InputsCheck runId={runId} inputs={f.inputs} />}
          </details>
        );
      })}
    </div>
  );
}

const fileLink = (runId: string, path: string) => `#/runs/${encodeURIComponent(runId)}?tab=files&file=${encodeURIComponent(path)}`;

/** The inputs of a slot read back from its component at a collect and compared with the ones deployed (SPEC
 *  section 9.3): unchanged, or the files modified, added or removed there (the run then non-conform), each opening
 *  in the Files tab against its other version. */
function InputsCheck({ runId, inputs }: { runId: string; inputs: any }) {
  if (!inputs.checked) return <div className="warn-text">{tr("Inputs not checked: {0}", inputs.error || "?")}</div>;
  if (inputs.conform) return <div className="inputs-check ok">{tr("✓ Inputs unchanged on the target ({0} file(s) compared with the ones deployed).", inputs.count)}</div>;
  const changed = inputs.list.filter((x: any) => x.state !== "unchanged");
  return (
    <div className="inputs-check bad">
      <strong>{tr("⚠ {0} input file(s) changed on the target during the run: the run is non-conform.", inputs.changed)}</strong>
      {inputs.modified_dir && <span className="muted">{" "}{trx("Their collected version is kept in {0}.", <code>{inputs.modified_dir}</code>)}</span>}
      <div className="step-files-list"><table className="grid compact">
        <thead><tr><th>{tr("Input")}</th><th>{tr("Change")}</th><th className="step-file-size">{tr("Size")}</th></tr></thead>
        <tbody>
          {changed.map((x: any) => (
            <tr key={x.path}>
              <td><a href={fileLink(runId, x.state === "added" ? `${inputs.modified_dir}/${x.path}` : `${inputs.dir}/${x.path}`)}
                title={tr("Open it in the Files tab, against its other version")}><code>{x.path}</code></a></td>
              <td>{x.state === "modified" ? tr("modified") : x.state === "added" ? tr("added") : tr("removed")}</td>
              <td className="step-file-size">{x.size === null ? "—" : sizeText(x.size)}{" → "}{x.collected_size === null ? "—" : sizeText(x.collected_size)}</td>
            </tr>
          ))}
        </tbody>
      </table></div>
    </div>
  );
}

function StepFacts({ record, records }: { record: any; records: any[] }) {
  if (!record && !records.length) return <p className="muted">{tr("This step has not started.")}</p>;
  return (
    <div className="step-facts">
      {records.length > 1 && record && (
        <div className="small">
          {tr("slot")}{" "}<code>{slotOf(record)}</code> <span className="muted">{trx("· {0} slots: click a slot name on the step to see its log", records.length)}</span>
        </div>
      )}
      {record && (
        <div className="small">
          <Badge value={record.state} /> {record.reason}
          {record.exit_status !== null && record.exit_status !== undefined && <>{" "}{trx("· exit {0}", record.exit_status)}</>}
          {record.attempts > 1 && <>{" "}{trx("· {0} tries", record.attempts)}</>}
          {record.started && <> · <Elapsed from={record.started} to={record.ended || null} /></>}
          {record.state === "running" && record.progress && <UploadBar progress={record.progress} />}
          {record.state === "running" && record.delay && <DelayBar delay={record.delay} />}
          {record.via && (
            <div className="step-via-note">
              <ViaTag via={record.via} title={tr("its command ran on {0}, not on the component of its slot", record.via)}>{tr("run on")}</ViaTag>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ── resources: what the datapack expects of the lab against what the lab has ────────────

function needStatus(need: any): [string, string] {
  if (need.bound) return ["bound", "ok"];
  if (need.problem || !need.candidates.length) return [tr("missing in lab"), "bad"];
  if (need.candidates.some((c: any) => !c.why)) return ["available", "ok"];
  return ["unavailable", "bad"];
}

function CandidateState({ c }: { c: any }) {
  if (c.bound) return <span className="chip ok">{tr("bound")}</span>;
  if (!c.why) return <span className="chip ok">{tr("available")}</span>;
  return <span className="chip bad">{tr("unavailable")}</span>;
}

function CompChip({ c, logical }: { c: any; logical?: string }) {
  const labelOf = useLabels();
  const notes = [c.role && tr("role {0}", c.role), c.extends && tr("extends {0}", c.extends), tr("lock {0}", c.lock), c.maintenance && tr("in maintenance"), c.hold && tr("on hold"), c.held_by?.length && tr("held by {0}", c.held_by.join(", "))];
  const color = c.maintenance || c.hold || ["broken", "offline"].includes(c.state) ? "bad" : c.held_by?.length ? "wait" : STATE_COLORS[c.state] || "muted";
  // its probed state, and why it is kept out anyway when an operator put it in maintenance or on hold (red while idle)
  const flags = [c.maintenance && tr("maintenance"), c.hold && tr("hold")].filter(Boolean).join(", ");
  const stateText = flags ? tr("{0} ({1})", c.state, flags) : c.state;
  // its state opens the lab, in a new tab, on the probe dialog of the component: what was tested and why this state
  return (
    <span className={classes("chip", color)} title={notes.filter(Boolean).join(" · ")}>
      {labelOf(c.id)}{logical && <> = {logical}</>} ·{" "}
      <a className="chip-state-link" href={`#/lab?probe=${encodeURIComponent(c.id)}`} target="_blank" rel="noreferrer"
        title={tr("Open the lab in a new tab, on what its probe tested and why it is {0}", c.state)
          + (flags ? tr(". It cannot be used meanwhile: {0}", [c.maintenance && tr("an operator put it in maintenance"), c.hold && tr("an operator put it on hold")].filter(Boolean).join(tr(" and "))) : "")}>{stateText}</a>
    </span>
  );
}

function ResourcesTab({ runId, ended }: { runId: string; ended: boolean }) {
  const labelOf = useLabels();
  const res = useResource<any>(`runs/${runId}/resources`, ["run", "component", "resource", "lab"]);
  const d = res.data;
  if (res.error) return <div className="error-box">{res.error}</div>;
  if (!d) return <p className="muted">{tr("Loading…")}</p>;
  const needs = [...d.stage_slots, ...d.slots];
  const ok = needs.filter((n) => needStatus(n)[1] === "ok").length;
  return (
    <div className="scroll resources-tab">
      <div className={classes("banner", ok === needs.length ? "" : "warn")}>
        <strong>{ok}{" "}{tr("of")}{" "}{needs.length}</strong>{" "}{tr("needed resources")}{" "}{d.state === "running" || d.state === "reserved" ? tr("bound or available") : tr("available now")}.
        {d.waiting_for && <span>{trx("Waiting for: {0}", d.waiting_for)}</span>}
        {d.reserve === "all" ? <span className="muted">{tr("Everything is reserved when the run starts.")}</span>
          : <span className="muted">{tr("Each phase reserves what it needs when it starts.")}</span>}
        {ended && <span className="muted">{tr("The run has ended: availability is the lab's as it is now.")}</span>}
      </div>
      {d.problems.length > 0 && (
        <div className="banner warn list">
          <strong>{tr("The lab cannot provide:")}</strong>
          <ul className="problems">{d.problems.map((p: string) => <li key={p}>{p}</li>)}</ul>
        </div>
      )}
      {d.stage_slots.length > 0 && <h3>{tr("Stage slots")}</h3>}
      {d.stage_slots.map((s: any) => {
        const [label, color] = needStatus(s);
        return (
          <div key={s.logical} className="need">
            <div className="need-head">
              <code><Named kind="stage_slot" name={s.logical} /></code> <span className="muted">{tr("stage slot, on a lab stage of type")}</span> <code><Named kind="stage_type" name={s.type} /></code>
              <span className={classes("chip", color)}>{label}{s.bound && <>{" "}{trx("on {0}", s.bound)}</>}</span>
              <span className="spacer" />
              <span className="muted small">{s.phases.length ? tr("phases {0}", s.phases.join(", ")) : tr("used by no phase")}</span>
            </div>
            {s.slots.length > 0 && (
              <div className="small muted">{trx("slots {0}", s.slots.map((c: any, i: number) => <span key={c.logical}>{i > 0 && ", "}<Named kind="slot" name={c.logical} /> (<Named kind="role" name={c.role} />, {c.slot_class ? <Named kind="slot_class" name={c.slot_class} /> : tr("any class")})</span>))}</div>
            )}
            {s.problem ? <div className="small bad-text">{s.problem}</div> : (
              <table className="grid compact">
                <thead><tr><th>{tr("Lab stage")}</th><th>{tr("State")}</th><th>{tr("Why not")}</th><th>{tr("Components")}</th></tr></thead>
                <tbody>
                  {s.candidates.map((c: any) => {
                    const logicalOf = Object.fromEntries(Object.entries(c.roles).map(([l, id]) => [id, l]));
                    return (
                      <tr key={c.id}>
                        <td><code>{c.id}</code></td>
                        <td><CandidateState c={c} /></td>
                        <td className="reason">{c.why || ""}</td>
                        <td>{c.components.map((k: any) => <CompChip key={k.id} c={k} logical={logicalOf[k.id] as string | undefined} />)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        );
      })}
      {d.slots.length > 0 && <h3>{tr("Ad hoc slots")}</h3>}
      {d.slots.map((n: any) => {
        const [label, color] = needStatus(n);
        return (
          <div key={n.logical} className="need">
            <div className="need-head">
              <code><Named kind="slot" name={n.logical} /></code> <span className="muted">{tr("role")}</span> <code><Named kind="role" name={n.role} /></code>
              {n.slot_class && <><span className="muted">{tr("class")}</span> <code><Named kind="slot_class" name={n.slot_class} /></code></>}
              <span className={classes("chip", color)}>{label}{n.bound && <>{" "}{trx("on {0}", labelOf(n.bound))}</>}</span>
              <span className="spacer" />
              <span className="muted small">{n.phases.length ? tr("phases {0}", n.phases.join(", ")) : tr("used by no phase")}</span>
            </div>
            {n.problem ? <div className="small bad-text">{n.problem}</div> : (
              <table className="grid compact">
                <thead><tr><th>{tr("Lab component")}</th><th>{tr("State")}</th><th>{tr("Why not")}</th><th>{tr("Component")}</th></tr></thead>
                <tbody>
                  {n.candidates.map((c: any) => (
                    <tr key={c.id}>
                      <td title={c.id}>{labelOf(c.id)}</td>
                      <td><CandidateState c={c} /></td>
                      <td className="reason">{c.why || ""}</td>
                      <td><CompChip c={c} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        );
      })}
      {needs.length === 0 && <p className="muted">{tr("This datapack needs no lab resource.")}</p>}
    </div>
  );
}
