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

// Pipeline editor (sequencer README, sections 8.3, 8.4 and 13.2): a graph of the steps of a phase or of a
// sub-pipeline, where `needs` are the edges; a palette of what a step can do on each slot
// (the commands its lab role offers), a form per step, the phase resources, and the flattened pipeline.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  applyEdgeChanges, applyNodeChanges, Background, Controls, Handle, MarkerType, Position, ReactFlow, type Connection, type Edge, type Node, type NodeProps, type ReactFlowInstance,
} from "@xyflow/react";
import { get, post } from "../api";
import { COMMENT_COLORS, COMMENT_WIDTH, CommentNode, commentCard, commentColor, PinEdge, pinEdge, type CommentCard } from "../comments";
import { Choices, Combo, Dialog, Field, helpText, IdText, KeysProvider, KeyValues, Section, Tags, Text, Toggle, useHelp, type Choice } from "../fields";
import { layout } from "../graph";
import { Named } from "../kinds";
import { barToggle, attempt, BreakpointTag, classes, CommentsNote, freeName, idInput, idProblem, Markdown, notify, relPath, slug } from "../util";
import { editLabCommand } from "../pages/Run";
import { ExpectEditor, HttpEditor, httpSummary, PythonEditor, pythonSummary, summary, WaitForEditor } from "./commands";
import { clone, hostLabel, useSession, useTestKeys, type Doc } from "./state";
import { tr, trx } from "../i18n";
import { NavIcon } from "../navicons";

type Scope = { kind: "phase"; index: number } | { kind: "sub"; name: string } | { kind: "settings" } | { kind: "flat" };
const ACTIONS = ["do", "run", "python", "http", "exploit", "manual", "push", "pull", "delay", "wait_for", "uses"];

export function stepAction(step: any, plugins: string[] = []): string {
  const found = ACTIONS.find((a) => step?.[a] !== undefined && step?.[a] !== null);
  if (found) return found;
  return Object.keys(step || {}).find((k) => plugins.includes(k)) || "";
}

const asList = (v: any): any[] => (v === undefined || v === null || v === "" ? [] : Array.isArray(v) ? v : [v]);

function hasCycle(steps: any[], from: string, to: string): boolean {
  // adding "to needs from": a cycle if from (transitively) needs to
  const byId = Object.fromEntries(steps.map((s) => [s.id, s]));
  const seen = new Set<string>();
  const visit = (id: string): boolean => {
    if (id === to) return true;
    if (seen.has(id)) return false;
    seen.add(id);
    return (byId[id]?.needs || []).some(visit);
  };
  return visit(from);
}

// ── graph nodes ─────────────────────────────────────────────────────────

function EditStepNode({ data, selected }: NodeProps) {
  const d = data as any;
  return (
    <div className={classes("step-node edit", selected && "selected", d.problem && "has-problem", d.part === "finally" && "finally", d.action === "uses" && "uses", d.action === "exploit" && "exploit")} title={d.problem || ""}>
      <Handle type="target" position={Position.Left} />
      <div className="step-id">{d.action === "uses" && <NavIcon name="subpipeline" size={13} />}{d.step.id}</div>
      <div className="step-action">{d.label}</div>
      {d.part !== "finally" && <BreakpointTag mode={d.step.breakpoint} />}
      {d.inner && <div className="step-inner">{d.inner.map((s: string) => <span key={s}>{s}</span>)}</div>}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

/** A lane (the steps of a phase, or its finally steps): clicking it makes it where the palette adds steps. */
function LaneNode({ data }: NodeProps) {
  const d = data as any;
  return (
    <div className={classes("frame-node lane", d.kind, d.target && "target", d.pickable && "pickable")}
      title={d.pickable && !d.target ? tr("Click to add the next steps here") : undefined}>
      <div className="frame-title">{d.label}
        {d.pickable && (d.target ? <span className="badge info">{tr("new steps go here")}</span> : <span className="lane-pick">{tr("+ add steps here")}</span>)}
      </div>
      {d.empty && <div className="lane-empty muted small">{d.target ? tr("empty: pick a command in the palette on the left") : tr("empty: click here, then pick a command in the palette")}</div>}
    </div>
  );
}

const nodeTypes = { step: EditStepNode, lane: LaneNode, comment: CommentNode };
const edgeTypes = { pin: PinEdge };

/** What the editor asks the graph, to place a card: the middle of the view, a step's place, a card's place. */
interface GraphApi {
  center: () => { x: number; y: number } | null;
  step: (id: string) => { x: number; y: number } | null;
  card: (i: number) => { x: number; y: number } | null;
}
/** The parameters a step gives (`with:`), short, for its node: ` · product=pilot, flags=-O0`. */
function withLabel(given: any): string {
  if (!given || typeof given !== "object" || !Object.keys(given).length) return "";
  const text = Object.entries(given).map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join(", ");
  return ` · ${text.length > 40 ? text.slice(0, 39) + "…" : text}`;
}

/** Where a card pinned to a step without a place of its own goes: above the step. */
const PIN_OFFSET = { x: 0, y: -70 };

function label(step: any, plugins: string[]): string {
  const a = stepAction(step, plugins);
  const target = step.slot || (Array.isArray(step.for_each) ? step.for_each.join(", ") : step.for_each) || "";
  const what = a === "do" ? step.do + withLabel(step.with) : a === "run" ? tr("run {0}", String(step.run).slice(0, 30)) : a === "python" ? tr("python {0}", pythonSummary(step.python)) : a === "http" ? httpSummary(step.http).slice(0, 40) : a === "delay" ? tr("delay {0}", step.delay)
    : a === "wait_for" ? summary({ wait_for: step.wait_for }) : a === "uses" ? tr("uses {0}", step.uses)
    : a === "manual" ? tr("manual: {0}", step.manual?.title || step.id)
    : a === "exploit" ? tr("criteria {0}", asList(step.exploit?.criteria).map((c: string) => c.replace(/\/$/, "").split("/").pop()).join(", ") || "?") : a || tr("no action");
  return `${what}${target ? ` · ${target}` : ""}${step.if ? " · if…" : ""}`;
}

/** The name of a step type, as the step form shows it. */
function stepTypeLabel(action: string): string {
  const names: Record<string, string> = {
    do: tr("a command"), run: "shell", python: tr("Python"), http: tr("REST API"), exploit: tr("check criteria"),
    manual: tr("manual operation"), wait_for: tr("wait for"), delay: "delay", uses: "sub-pipeline", push: tr("push files"),
    pull: tr("pull files"),
  };
  return names[action] || tr("{0} (plugin step type)", action);
}

function StepGraph({ lanes, selected, onSelect, onConnect, onDisconnect, onDelete, problems, plugins, subs, target, onTarget,
  comments, selectedComment, onSelectComment, onMoveComment, onDeleteComments, graph }: {
  lanes: { part: string; title: string; steps: any[] }[]; selected: string[]; onSelect: (ids: string[]) => void;
  target?: string; onTarget?: (part: "steps" | "finally") => void;     // the lane the palette adds to (phases only)
  onConnect: (part: string, from: string, to: string) => void; onDisconnect: (part: string, from: string, to: string) => void;
  onDelete: (part: string, ids: string[]) => void; problems: Record<string, string>; plugins: string[]; subs: Record<string, any>;
  // the comment cards of the phase or sub-pipeline: never run, moved by dragging them
  comments: CommentCard[]; selectedComment: number | null; onSelectComment: (i: number | null) => void;
  onMoveComment: (i: number, x: number, y: number) => void; onDeleteComments: (indexes: number[]) => void;
  graph?: { current: GraphApi | null };
}) {
  const flow = useRef<ReactFlowInstance | null>(null);
  const [nodes, setNodes] = useState<Node[]>([]);
  const [cards, setCards] = useState<Node[]>([]);
  const [edges, setEdges] = useState<Edge[]>([]);
  const shape = JSON.stringify(lanes.map((l) => l.steps.map((s) => [s.id, s.needs, s.uses])));
  const content = JSON.stringify(lanes);
  useEffect(() => {
    let cancelled = false;
    const lay: any[] = [];
    const edgeList: Edge[] = [];
    for (const lane of lanes) {
      const laneId = `lane:${lane.part}`;
      lay.push({ id: laneId, width: 300, height: 70, lane: lane.part });
      for (const s of lane.steps) {
        const inner = s.uses ? subs[s.uses]?.steps : null;
        lay.push({ id: `${lane.part}:${s.id}`, width: 170, height: inner?.length ? 64 + Math.min(inner.length, 8) * 15 : 56, parent: laneId, lane: lane.part });
        for (const n of s.needs || []) edgeList.push({ id: `${lane.part}:${n}->${s.id}`, source: `${lane.part}:${n}`, target: `${lane.part}:${s.id}`, data: { part: lane.part } });
      }
    }
    // each lane laid out on its own, the finally lane under the steps
    Promise.all(lanes.map((lane) => layout(lay.filter((n) => n.lane === lane.part), edgeList.filter((e) => e.data?.part === lane.part).map((e) => ({ id: e.id, source: e.source, target: e.target })))))
      .then((results) => {
        if (cancelled) return;
        const placed: Record<string, any> = {};
        let y = 0;
        results.forEach((r, i) => {
          const laneId = `lane:${lanes[i].part}`;
          // room for the lane title above its steps
          for (const [id, p] of Object.entries(r)) placed[id] = id === laneId ? { ...p, x: 0, y, height: p.height + 24 } : { ...p, y: p.y + 24 };
          y += (r[laneId]?.height || 70) + 54;
        });
        const list: Node[] = [];
        for (const n of lay) {
          const p = placed[n.id];
          if (!p) continue;
          if (n.id.startsWith("lane:")) {
            const lane = lanes.find((l) => `lane:${l.part}` === n.id)!;
            list.push({ id: n.id, type: "lane", position: { x: p.x, y: p.y }, data: { label: lane.title, kind: lane.part === "finally" ? "sub" : "phase" }, style: { width: p.width, height: p.height, pointerEvents: "all" }, selectable: false, draggable: false });
          } else {
            const [part, ...rest] = n.id.split(":");
            const id = rest.join(":");
            list.push({ id: n.id, type: "step", parentId: n.parent, extent: "parent", position: { x: p.x, y: p.y }, data: { part, id }, style: { width: p.width }, draggable: false });
          }
        }
        setNodes(list);
        setEdges(edgeList.map((e) => ({ ...e, markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14 } })));
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shape]);
  const live = useMemo(() => nodes.flatMap((n) => {
    if (n.type === "lane") {
      const lane = lanes.find((l) => `lane:${l.part}` === n.id);
      return [{ ...n, data: { ...n.data, pickable: !!onTarget, target: !!onTarget && lane?.part === target, empty: !lane?.steps.length } }];
    }
    if (n.type !== "step") return [n];
    const { part, id } = n.data as any;
    const step = lanes.find((l) => l.part === part)?.steps.find((s) => s.id === id);
    if (!step) return [];   // laid out for another scope, or just deleted
    return [{ ...n, selected: selected.includes(`${part}:${id}`), data: { ...n.data, step, label: label(step, plugins), action: stepAction(step, plugins), problem: problems[id], inner: step.uses ? subs[step.uses]?.steps : null } }];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [nodes, content, selected, problems, subs, target]);
  // a card without a place goes under the lanes, next to the other cards without one; it keeps the place it is
  // dragged to (written in the file)
  const bottom = nodes.filter((n) => n.type === "lane").reduce((y, n) => Math.max(y, n.position.y + Number(n.style?.height || 0)), 0);
  // where each step is on the graph (its lane's place plus its own), by step id: a pinned card is placed from it
  const stepAt = useMemo(() => {
    const at: Record<string, { x: number; y: number }> = {};
    for (const n of nodes) {
      if (n.type !== "step") continue;
      const lane = nodes.find((l) => l.id === n.parentId);
      at[(n.data as any).id] = { x: n.position.x + (lane?.position.x || 0), y: n.position.y + (lane?.position.y || 0) };
    }
    return at;
  }, [nodes]);
  const commentsKey = JSON.stringify(comments);
  useEffect(() => {
    let free = 0;
    setCards((old) => comments.map((c, i) => {
      const id = `comment:${i}`;
      const placed = typeof c.x === "number" && typeof c.y === "number";
      const anchor = c.step ? stepAt[c.step] : undefined;
      const position = anchor ? { x: anchor.x + (placed ? c.x! : PIN_OFFSET.x), y: anchor.y + (placed ? c.y! : PIN_OFFSET.y) }
        : placed ? { x: c.x!, y: c.y! } : { x: (free++) * (COMMENT_WIDTH + 16), y: bottom + 30 };
      const prev = old.find((n) => n.id === id);
      return { ...(prev || {}), id, type: "comment", position, data: { text: c.text, color: c.color, editable: true, pin: c.step, lost: !!c.step && !anchor && Object.keys(stepAt).length > 0 },
        style: { width: c.width || COMMENT_WIDTH }, draggable: true, zIndex: 1000 };
    }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [commentsKey, bottom, stepAt]);
  if (graph) graph.current = {
    center: () => {
      const f = flow.current;
      const box = document.querySelector(".pipeline-graph .graph-box")?.getBoundingClientRect();
      return f && box ? f.screenToFlowPosition({ x: box.left + box.width / 2, y: box.top + box.height / 2 }) : null;
    },
    step: (id) => stepAt[id] || null,
    card: (i) => cards.find((n) => n.id === `comment:${i}`)?.position || null,
  };
  const shown = useMemo(() => [...live, ...cards.map((n) => ({ ...n, selected: selectedComment === Number(n.id.slice(8)) }))], [live, cards, selectedComment]);
  // a pinned card: a line to its step (not an arrow of the pipeline: never selected nor deleted)
  const pins = useMemo(() => {
    const nodeOf: Record<string, string> = {};
    for (const n of live) if (n.type === "step") nodeOf[(n.data as any).id] = n.id;
    return comments.flatMap((c, i) => (c.step && nodeOf[c.step] ? [pinEdge(`comment:${i}`, nodeOf[c.step])] : []));
  }, [live, comments]);
  const allEdges = useMemo(() => [...pins, ...edges], [pins, edges]);
  return (
    <>
    <div className="graph-box editable">
      <ReactFlow nodes={shown} edges={allEdges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} onInit={(f) => { flow.current = f as any; }} fitView fitViewOptions={{ maxZoom: 1.1 }} minZoom={0.2} proOptions={{ hideAttribution: true }}
        // the sizes React Flow measures are kept in the nodes: a node given again without them is hidden until
        // measured again, which does not happen when its size did not change (the graph went blank on an update)
        onNodesChange={(changes) => {
          const isCard = (c: any) => String(c.id || "").startsWith("comment:");
          setNodes((ns) => applyNodeChanges(changes.filter((c) => c.type === "dimensions" && !isCard(c)), ns));
          // a card follows the mouse while dragged; its place is written when it is dropped
          setCards((cs) => applyNodeChanges(changes.filter((c) => (c.type === "dimensions" || c.type === "position") && isCard(c)), cs));
        }}
        onNodeDragStop={(_, node) => {
          if (node.type !== "comment") return;
          // a pinned card keeps its place from its step, a free one its place on the graph
          const i = Number(node.id.slice(8));
          const anchor = comments[i]?.step ? stepAt[comments[i].step!] : undefined;
          onMoveComment(i, Math.round(node.position.x - (anchor?.x || 0)), Math.round(node.position.y - (anchor?.y || 0)));
        }}
        onNodeClick={(e, node) => {
          if (node.type === "comment") {
            if (selected.length) onSelect([]);
            onSelectComment(Number(node.id.slice(8)));
            return;
          }
          if (selectedComment !== null) onSelectComment(null);
          if (node.type === "lane") {
            onTarget?.(node.id.slice(5) as "steps" | "finally");
            return;
          }
          if (node.type !== "step") return;
          onTarget?.((node.data as any).part);
          const many = e.shiftKey || e.metaKey || e.ctrlKey;
          onSelect(many ? (selected.includes(node.id) ? selected.filter((x) => x !== node.id) : [...selected, node.id]) : [node.id]);
        }}
        onPaneClick={() => {
          if (selected.length) onSelect([]);
          if (selectedComment !== null) onSelectComment(null);
        }}
        // an arrow picked alone: the steps unselected, so that Delete removes the arrow, not the steps
        onEdgeClick={(e) => !(e.shiftKey || e.metaKey || e.ctrlKey) && selected.length && onSelect([])}
        onEdgesChange={(changes) => setEdges((es) => applyEdgeChanges(changes.filter((c) => c.type === "select"), es))}
        onConnect={(c: Connection) => {
          const [ps, ...s] = (c.source || "").split(":");
          const [pt, ...t] = (c.target || "").split(":");
          if (ps !== pt) return notify(tr("needs link steps of the same part (steps, or finally)"), "error");
          onConnect(ps, s.join(":"), t.join(":"));
        }}
        onEdgesDelete={(list) => list.forEach((e) => {
          if (selected.includes(e.source) || selected.includes(e.target)) return;   // a deleted step: onDelete rewires
          const [part, ...s] = e.source.split(":");
          onDisconnect(part, s.join(":"), e.target.split(":").slice(1).join(":"));
        })}
        onNodesDelete={(list) => {
          const byPart: Record<string, string[]> = {};
          for (const n of list) if (n.type === "step") (byPart[(n.data as any).part] ||= []).push((n.data as any).id);
          for (const [part, ids] of Object.entries(byPart)) onDelete(part, ids);
          const gone = list.filter((n) => n.type === "comment").map((n) => Number(n.id.slice(8)));
          if (gone.length) onDeleteComments(gone);
        }}
        deleteKeyCode={["Delete", "Backspace"]} multiSelectionKeyCode={["Shift", "Meta", "Control"]}>
        <Background gap={16} />
        <Controls showInteractive={false} />
      </ReactFlow>
      </div>
      <div className="graph-hint">{trx("Drag from the right dot of a step to another step: it then {0} it. Select an arrow or a step and press Delete to remove it. Shift-click to select several steps. Drag a comment card to move it.", <em>{tr("needs")}</em>)}</div>
    </>
  );
}

// ── the editor ──────────────────────────────────────────────────────────

export function PipelineEditor({ doc, api }: { doc: Doc; api: { setData: (d: any) => void } }) {
  const { sid, ctx, schemas, files } = useSession();
  const isTestdef = doc.kind === "testdef";
  const data = doc.data || {};
  const pipeline = isTestdef ? data.pipeline || {} : null;
  const subsOwn: Record<string, any> = (isTestdef ? pipeline.subpipelines : data.subpipelines) || {};
  // the test definition giving the slots: this one, or one including this file
  const testdefFor = isTestdef ? doc.path : (ctx.workspace?.testdefs || []).find((t: any) => (t.include || []).some((i: string) => doc.path.endsWith(i.replace(/^\.\.\//g, ""))))?.path || (ctx.workspace?.testdefs || [])[0]?.path;
  const [config, setConfig] = useState<string | null>(null);
  const [palette, setPalette] = useState<any>(null);
  const [paletteError, setPaletteError] = useState<string | null>(null);
  const phases: any[] = pipeline?.phases || [];
  const [scope, setScope] = useState<Scope>(isTestdef ? (phases.length ? { kind: "phase", index: 0 } : { kind: "settings" }) : { kind: "sub", name: Object.keys(subsOwn)[0] || "" });
  const [selected, setSelected] = useState<string[]>([]);
  const [selectedComment, setSelectedComment] = useState<number | null>(null);
  // drag and drop of the phases: positions in the running order
  const [dragPhase, setDragPhase] = useState<number | null>(null);
  const [dropPhase, setDropPhase] = useState<number | null>(null);
  const reorderPhases = (from: number, to: number) => {
    const r = movePhase(phases, from, to);
    if ("error" in r) return notify(r.error, "error");
    const keep = scope.kind === "phase" ? phases[scope.index]?.id : null;
    write((d) => { d.pipeline.phases = r.phases; });
    if (keep != null) setScope({ kind: "phase", index: r.phases.findIndex((p) => p.id === keep) });
  };
  const [part, setPart] = useState<"steps" | "finally">("steps");
  const [grouping, setGrouping] = useState(false);
  const plugins: string[] = ctx.step_types || [];

  const loadPalette = useCallback(() => {
    if (!testdefFor) return;
    post(`edit/sessions/${sid}/palette`, { testdef: testdefFor, setup_config: config }).then((p) => {
      setPalette(p);
      setPaletteError(null);
    }).catch((e) => setPaletteError(e.message));
  }, [sid, testdefFor, config]);
  useEffect(loadPalette, [loadPalette, doc.data?.setup_file, doc.data?.setup_config]);
  const keyItems = useTestKeys(sid, testdefFor, ctx, `${doc.data?.setup_file}|${doc.data?.setup_config}|${(doc.data?.dictionaries || []).join(",")}`);

  // every sub-pipeline a step can use, with where it comes from: "here" (this file), "included" (a shared file this
  // test definition includes) or "library" (a shared file of the workspace not included yet: using it includes it)
  const subs: Record<string, any> = useMemo(() => {
    const all: Record<string, any> = {};
    const included = new Set<string>((pipeline?.include || []) as string[]);     // as written, relative to this file
    for (const [n, s] of Object.entries<any>(palette?.shared_subpipelines || {})) {
      if (s.file !== doc.path) all[n] = { ...s, origin: isTestdef && included.has(relPath(doc.path, s.file)) ? "included" : "library" };
    }
    for (const [n, s] of Object.entries<any>(palette?.subpipelines || {})) {
      if (s.file !== doc.path && s.file !== testdefFor) all[n] = { ...s, origin: "included" };
    }
    for (const [n, s] of Object.entries<any>(subsOwn)) all[n] = { params: s?.params || {}, steps: (s?.steps || []).map((x: any) => x.id), origin: "here", file: doc.path };
    return all;
  }, [palette, subsOwn, doc.path, testdefFor, pipeline?.include, isTestdef]);
  // a test definition using a sub-pipeline of a shared file it does not include yet: include it
  const includeFor = (name: string) => {
    const sub = subs[name];
    if (!isTestdef || sub?.origin !== "library") return;
    const rel = relPath(doc.path, sub.file);
    write((d) => {
      const inc: string[] = d.pipeline.include || [];
      if (!inc.includes(rel)) d.pipeline.include = [...inc, rel];
    });
    notify(tr("{0} added to the shared sub-pipelines this test definition includes", sub.file));
  };

  // read and write the step lists of the current scope
  // several edits can come in one event (a deleted step and its arrows): each builds on the previous one
  const latest = useRef(data);
  latest.current = data;
  const write = (fn: (draft: any) => void) => {
    const draft = clone(latest.current);
    if (isTestdef) draft.pipeline ||= {};
    fn(draft);
    latest.current = draft;
    api.setData(draft);
  };
  const listOf = (draft: any, p: string): any[] => {
    const pl = isTestdef ? draft.pipeline : draft;
    if (scope.kind === "phase") {
      const ph = pl.phases[scope.index];
      const key = p === "finally" ? "finally" : "steps";
      ph[key] ||= [];
      return ph[key];
    }
    if (scope.kind === "sub") {
      const holder = isTestdef ? (pl.subpipelines ||= {}) : (pl.subpipelines ||= {});
      holder[scope.name] ||= { steps: [] };
      holder[scope.name].steps ||= [];
      return holder[scope.name].steps;
    }
    return [];
  };
  const current = (p: string): any[] => {
    if (scope.kind === "phase") return (phases[scope.index]?.[p === "finally" ? "finally" : "steps"] || []);
    if (scope.kind === "sub") return subsOwn[scope.name]?.steps || [];
    return [];
  };
  const editSteps = (p: string, fn: (steps: any[]) => void, renamed?: [string, string]) => write((d) => {
    fn(listOf(d, p));
    // a step renamed: the cards pinned to it follow
    const holder = renamed && scope.kind !== "flat" && scope.kind !== "settings" ? holderOf(d) : null;
    if (holder && Array.isArray(holder.comments)) holder.comments = holder.comments.map((c: any) => (commentCard(c).step === renamed![0] ? { ...commentCard(c), step: renamed![1] } : c));
  });

  // the comment cards of the current scope (a phase or a sub-pipeline): notes on its graph, never run
  const holderOf = (draft: any): any => {
    const pl = isTestdef ? draft.pipeline : draft;
    if (scope.kind === "phase") return pl.phases[scope.index];
    if (scope.kind === "sub") return ((pl.subpipelines ||= {})[scope.name] ||= { steps: [] });
    return null;
  };
  const comments: CommentCard[] = ((scope.kind === "phase" ? phases[scope.index]?.comments : scope.kind === "sub" ? subsOwn[scope.name]?.comments : null) || []).map(commentCard);
  const editComments = (fn: (list: any[]) => void) => write((d) => {
    const holder = holderOf(d);
    if (!holder) return;
    const list = Array.isArray(holder.comments) ? holder.comments : [];
    fn(list);
    if (list.length) holder.comments = list;
    else delete holder.comments;
  });
  const setComment = (i: number, patch: Partial<CommentCard>) => editComments((list) => {
    const next: any = { ...commentCard(list[i]), ...patch };
    for (const k of Object.keys(next)) if (next[k] === undefined) delete next[k];
    list[i] = next;
  });
  const graph = useRef<GraphApi | null>(null);
  const addComment = () => {
    // in the middle of the graph as it is shown, where the user sees it
    const at = graph.current?.center();
    editComments((list) => list.push({ text: "", ...(at ? { x: Math.round(at.x - COMMENT_WIDTH / 2), y: Math.round(at.y - 30) } : {}) }));
    setSelected([]);
    setSelectedComment(comments.length);
  };
  // pinned to a step, or free again: the card stays where it is on the graph (its x, y from the step, or not)
  const pinComment = (i: number, step: string | null) => {
    const card = graph.current?.card(i);
    const anchor = step ? graph.current?.step(step) : null;
    setComment(i, { step: step || undefined, ...(card ? { x: Math.round(card.x - (anchor?.x || 0)), y: Math.round(card.y - (anchor?.y || 0)) } : {}) });
  };
  /** The cards pinned to steps that are gone: free, where they were; or pinned to the step that replaces them. */
  const unpinGone = (list: any[], gone: string[], to?: string) => {
    for (let i = 0; i < list.length; i++) {
      const c = commentCard(list[i]);
      if (!c.step || !gone.includes(c.step)) continue;
      if (to) {
        list[i] = { ...c, step: to };
        continue;
      }
      const card = graph.current?.card(i);
      const next: any = { ...c, ...(card ? { x: Math.round(card.x), y: Math.round(card.y) } : {}) };
      delete next.step;
      list[i] = next;
    }
  };
  const deleteComments = (indexes: number[]) => {
    editComments((list) => list.splice(0, list.length, ...list.filter((_, i) => !indexes.includes(i))));
    setSelectedComment(null);
  };

  const phase = scope.kind === "phase" ? phases[scope.index] : null;
  const held: string[] = useMemo(() => {
    if (!palette) return [];
    if (!phase) return Object.keys(palette.slots);
    return Object.entries<any>(palette.slots).filter(([id, c]) => (c.stage_slot && (phase.stage_slots || []).includes(c.stage_slot)) || (phase.slots || []).includes(id)).map(([id]) => id);
  }, [palette, phase]);

  const problems: Record<string, string> = {};
  for (const p of doc.problems) {
    const m = p.message.match(/step '([^']+)'/);
    if (m) problems[m[1].split(".").pop()!] = p.message;
  }

  const addStep = (step: any, p: "steps" | "finally" = part) => {
    const steps = current(p);
    const ids = steps.map((s: any) => s.id);
    const id = freeName(slug(step.id), ids);
    const needs = selected.filter((s) => s.startsWith(p + ":")).map((s) => s.slice(p.length + 1)).filter((s) => ids.includes(s));
    editSteps(p, (list) => list.push({ ...step, id, ...(needs.length ? { needs } : {}) }));
    if (step.uses) includeFor(step.uses);
    setSelected([`${p}:${id}`]);
  };

  const selectedStep = selected.length === 1 ? (() => {
    const [p, ...rest] = selected[0].split(":");
    const id = rest.join(":");
    const step = current(p).find((s: any) => s.id === id);
    return step ? { part: p, step } : null;
  })() : null;

  const scopes = (
    <div className="scope-bar">
      {isTestdef && <button className={classes("scope", scope.kind === "settings" && "selected")} onClick={() => setScope({ kind: "settings" })}>{tr("Pipeline")}</button>}
      {isTestdef && phaseOrder(phases).map((i, k) => {
        const ph = phases[i];
        return (
          <button key={ph?.id ?? i} draggable title={tr("Drag to change the order the phases run in")}
            className={classes("scope", scope.kind === "phase" && scope.index === i && "selected", dragPhase === k && "dragging", dropPhase === k && dragPhase !== null && dragPhase !== k && (k < dragPhase ? "drop-before" : "drop-after"))}
            onClick={() => {
              setScope({ kind: "phase", index: i });
              setSelected([]);
              setSelectedComment(null);
            }}
            onDragStart={(e) => { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(k)); setDragPhase(k); }}
            onDragOver={(e) => { if (dragPhase !== null) { e.preventDefault(); setDropPhase(k); } }}
            onDragEnd={() => { setDragPhase(null); setDropPhase(null); }}
            onDrop={(e) => {
              e.preventDefault();
              if (dragPhase !== null && dragPhase !== k) reorderPhases(dragPhase, k);
              setDragPhase(null);
              setDropPhase(null);
            }}>
            <span className="drag-handle">⠿</span>{" "}{tr("phase")}{" "}<strong>{ph.id}</strong>{ph.needs?.length ? <span className="muted">{" "}{trx("after {0}", ph.needs.join(", "))}</span> : null}
          </button>
        );
      })}
      {isTestdef && <button className="scope add" onClick={() => write((d) => {
        d.pipeline.phases ||= [];
        const id = freeName("phase", d.pipeline.phases.map((p: any) => p.id));
        const last = d.pipeline.phases[d.pipeline.phases.length - 1];
        d.pipeline.phases.push({ id, ...(last ? { needs: [last.id] } : {}), steps: [] });
        setScope({ kind: "phase", index: d.pipeline.phases.length - 1 });
      })}>{tr("+ phase")}</button>}
      <span className="scope-sep">{tr("sub-pipelines")}</span>
      {Object.keys(subsOwn).map((n) => (
        <button key={n} className={classes("scope", scope.kind === "sub" && scope.name === n && "selected")} onClick={() => {
          setScope({ kind: "sub", name: n });
          setSelected([]);
          setSelectedComment(null);
        }}>{n}</button>
      ))}
      <button className="scope add" onClick={() => {
        const name = window.prompt(tr("Name of the new sub-pipeline:"), freeName("group", Object.keys(subs)));
        if (!name) return;
        write((d) => {
          const holder = isTestdef ? (d.pipeline.subpipelines ||= {}) : (d.subpipelines ||= {});
          holder[slug(name)] = { steps: [] };
        });
        setScope({ kind: "sub", name: slug(name) });
      }}>{tr("+ sub-pipeline")}</button>
      <span className="spacer" />
      {palette?.configurations?.length > 1 && (
        <label className="small">{tr("slots of")}{" "}<select value={config || palette.configuration} onChange={(e) => setConfig(e.target.value)}>
          {palette.configurations.map((c: string) => <option key={c}>{c}</option>)}
        </select></label>
      )}
      {isTestdef && <button className={classes("scope", scope.kind === "flat" && "selected")} onClick={() => setScope({ kind: "flat" })} title={tr("Sub-pipelines expanded, every command resolved for the configuration, as tsq validate shows it")}>{tr("Flattened view")}</button>}
    </div>
  );

  if (scope.kind === "settings" && isTestdef) return <div className="pipeline-editor">{scopes}<PipelineSettings doc={doc} pipeline={pipeline} write={write} files={files} /></div>;
  if (scope.kind === "flat") return <div className="pipeline-editor">{scopes}<Flattened testdef={doc.path} config={config} /></div>;

  const lanes = scope.kind === "phase"
    ? [{ part: "steps", title: tr("steps of {0}", phase?.id), steps: phase?.steps || [] }, { part: "finally", title: tr("finally · always runs"), steps: phase?.finally || [] }]
    : [{ part: "steps", title: tr("sub-pipeline {0}", scope.kind === "sub" ? scope.name : ""), steps: current("steps") }];

  return (
    <KeysProvider keys={keyItems}>
    <div className="pipeline-editor">
      {scopes}
      {paletteError && <div className="banner warn">{trx("{0}: the palette has the generic steps only.", paletteError)}</div>}
      {phase && <PhaseForm phase={phase} index={scope.kind === "phase" ? scope.index : 0} phases={phases} palette={palette} write={write}
        onMove={(delta) => {
          const at = phaseOrder(phases).indexOf(scope.kind === "phase" ? scope.index : 0);
          reorderPhases(at, at + delta);
        }}
        onDeleted={() => setScope(phases.length > 1 ? { kind: "phase", index: 0 } : { kind: "settings" })} />}
      {scope.kind === "sub" && scope.name && <SubForm name={scope.name} sub={subsOwn[scope.name] || {}} isTestdef={isTestdef} write={write} onRenamed={(n) => setScope({ kind: "sub", name: n })} />}
      <div className="pipeline-body">
        <Palette palette={palette} held={held} subs={subs} part={part} setPart={scope.kind === "phase" ? setPart : undefined} onAdd={addStep} selected={selected.length} onComment={addComment} />
        <div className="pipeline-graph">
          <StepGraph lanes={lanes} selected={selected} onSelect={setSelected} problems={problems} plugins={plugins} subs={subs}
            target={part} onTarget={scope.kind === "phase" ? setPart : undefined}
            comments={comments} selectedComment={selectedComment} onSelectComment={setSelectedComment}
            onMoveComment={(i, x, y) => setComment(i, { x, y })} onDeleteComments={deleteComments} graph={graph}
            onConnect={(p, from, to) => {
              if (from === to) return;
              if (hasCycle(current(p), from, to)) return notify(tr("{0} already waits for {1}: that would be a cycle", from, to), "error");
              editSteps(p, (list) => {
                const s = list.find((x: any) => x.id === to);
                s.needs = [...new Set([...(s.needs || []), from])];
              });
            }}
            onDisconnect={(p, from, to) => editSteps(p, (list) => {
              const s = list.find((x: any) => x.id === to);
              if (s) s.needs = (s.needs || []).filter((n: string) => n !== from);
              if (s && !s.needs.length) delete s.needs;
            })}
            onDelete={(p, ids) => {
              editSteps(p, (list) => {
                const gone = list.filter((s: any) => ids.includes(s.id));
                for (const s of list) {
                  if (!s.needs) continue;
                  // a step that needed a deleted step now needs what that step needed
                  s.needs = [...new Set(s.needs.flatMap((n: string) => (ids.includes(n) ? gone.find((g: any) => g.id === n)?.needs || [] : [n])))];
                  if (!s.needs.length) delete s.needs;
                }
                list.splice(0, list.length, ...list.filter((s: any) => !ids.includes(s.id)));
              });
              // a card pinned to a deleted step stays, free, where it was
              if (comments.some((c) => c.step && ids.includes(c.step))) editComments((list) => unpinGone(list, ids));
              setSelected([]);
            }} />
          {selected.length > 1 && (
            <div className="selection-bar">
              {trx("{0} steps selected", selected.length)}
              <button className="small" onClick={() => setGrouping(true)}>{tr("Group into a sub-pipeline")}</button>
            </div>
          )}
        </div>
        <div className="step-panel">
          {selectedComment !== null && comments[selectedComment] ? (
            <CommentForm key={`${scope.kind === "phase" ? scope.index : scope.kind === "sub" ? scope.name : ""}:${selectedComment}`} card={comments[selectedComment]}
              steps={lanes.flatMap((l) => l.steps.map((s: any) => ({ id: s.id, part: l.part })))} onPin={(step) => pinComment(selectedComment, step)}
              onChange={(patch) => setComment(selectedComment, patch)} onDelete={() => deleteComments([selectedComment])} />
          ) : selectedStep ? (
            <StepForm key={selected[0]} step={selectedStep.step} part={selectedStep.part} siblings={current(selectedStep.part)} palette={palette} held={held} subs={subs}
              isSub={scope.kind === "sub"} schemas={schemas} onUsed={includeFor} testdef={testdefFor}
              phaseIds={scope.kind === "phase" ? phaseOrder(phases).map((i) => phases[i]?.id).filter(Boolean) : phases.map((p) => p.id)}
              phaseSlots={Object.fromEntries(phases.map((ph) => [ph.id, palette ? Object.entries<any>(palette.slots).filter(([id, c]) => (c.stage_slot && (ph.stage_slots || []).includes(c.stage_slot)) || (ph.slots || []).includes(id)).map(([id]) => id) : []]))}
              onChange={(next) => editSteps(selectedStep.part, (list) => {
                const i = list.findIndex((s: any) => s.id === selectedStep.step.id);
                if (next.id !== selectedStep.step.id) for (const s of list) if (s.needs) s.needs = s.needs.map((n: string) => (n === selectedStep.step.id ? next.id : n));
                list[i] = next;
                if (next.id !== selectedStep.step.id) setSelected([`${selectedStep.part}:${next.id}`]);
              }, next.id !== selectedStep.step.id ? [selectedStep.step.id, next.id] : undefined)}
              onOpenSub={(n) => {
                if (subsOwn[n]) setScope({ kind: "sub", name: n });
                else notify(tr("{0} is in {1}: open that file to edit it", n, subs[n]?.file), "info");
              }} />
          ) : (
            <div className="muted pad">
              <Markdown text={tr("- Pick a step to edit it.\n- Add one from the palette: it is linked after the selected steps.\n- A **comment** card (palette, *anywhere*) is a note on the graph: never run.\n\nA phase:\n\n- locks its **stage slots** (each with the lab stage it is bound to) and ad hoc **slots**;\n- runs its steps as their `needs` allow, in parallel otherwise.\n\nThe **finally** steps run in the end whatever happened: stop leftovers, collect the outputs.")} />
            </div>
          )}
        </div>
      </div>
      {grouping && <GroupDialog subs={subs} onClose={() => setGrouping(false)} onGroup={(name) => {
        const p = selected[0].split(":")[0];
        const ids = selected.filter((s) => s.startsWith(p + ":")).map((s) => s.slice(p.length + 1));
        write((d) => {
          const list = listOf(d, p);
          const chosen = list.filter((s: any) => ids.includes(s.id));
          const outer = [...new Set(chosen.flatMap((s: any) => (s.needs || []).filter((n: string) => !ids.includes(n))))];
          const inner = chosen.map((s: any) => {
            const c = clone(s);
            c.needs = (c.needs || []).filter((n: string) => ids.includes(n));
            if (!c.needs.length) delete c.needs;
            return c;
          });
          const holder = isTestdef ? (d.pipeline.subpipelines ||= {}) : (d.subpipelines ||= {});
          holder[name] = { steps: inner };
          const first = list.findIndex((s: any) => ids.includes(s.id));
          const usesId = freeName(name, list.map((s: any) => s.id).filter((x: string) => !ids.includes(x)));
          const uses: any = { id: usesId, uses: name, ...(outer.length ? { needs: outer } : {}) };
          const rest = list.filter((s: any) => !ids.includes(s.id));
          for (const s of rest) if (s.needs) s.needs = [...new Set(s.needs.map((n: string) => (ids.includes(n) ? usesId : n)))];
          rest.splice(Math.min(first, rest.length), 0, uses);
          list.splice(0, list.length, ...rest);
          // the cards pinned to the grouped steps: pinned to the step that uses the group
          const cardsHolder = holderOf(d);
          if (cardsHolder && Array.isArray(cardsHolder.comments)) unpinGone(cardsHolder.comments, ids, usesId);
          setSelected([`${p}:${usesId}`]);
        });
        setGrouping(false);
      }} />}
    </div>
    </KeysProvider>
  );
}

function CommentForm({ card, steps, onChange, onPin, onDelete }: {
  card: CommentCard; steps: { id: string; part: string }[]; onChange: (patch: Partial<CommentCard>) => void; onPin: (step: string | null) => void; onDelete: () => void;
}) {
  const lost = !!card.step && !steps.some((s) => s.id === card.step);
  return (
    <div className="step-form">
      <div className="form-title"><strong>{tr("Comment")}</strong><span className="spacer" /><button className="small danger" onClick={onDelete}>{tr("Delete")}</button></div>
      <Field label={tr("Pinned to")} help={tr("A free card stays where it is put on the graph; a card pinned to a step follows that step when the graph is laid out again. When its step is deleted, it stays, free.")} >
        <select value={card.step || ""} onChange={(e) => onPin(e.target.value || null)}>
          <option value="">{tr("nothing: a free card")}</option>
          {lost && <option value={card.step}>{card.step}{" "}{tr("(no such step)")}</option>}
          {steps.map((s) => <option key={s.part + s.id} value={s.id}>{s.part === "finally" ? tr("{0} (finally)", s.id) : s.id}</option>)}
        </select>
      </Field>
      <Field label={tr("Text")} help={tr("Markdown: **bold**, `code`, lists, links. Never run nor rendered: a `{{ key }}` in it stays as written.")} wide>
        <Text multiline value={card.text} onChange={(v) => onChange({ text: v })} placeholder={tr("Why these steps are this way, what to beware of…")} />
      </Field>
      <Field label={tr("Width")} help={tr("Of the card on the graph, in pixels (any other width can be written in the file).")}>
        <Choices value={card.width ? String(card.width) : null} onChange={(v) => onChange({ width: v ? Number(v) : undefined })} allowNone={tr("{0} (default)", COMMENT_WIDTH)}
          choices={[...new Set([160, 320, 440, ...(card.width ? [card.width] : [])])].filter((w) => w !== COMMENT_WIDTH).sort((x, y) => x - y).map((w) => ({ value: String(w), label: String(w) }))} />
      </Field>
      <Field label={tr("Color")} help={tr("Of the card, on the graph and on the run page: a color by name (it has a light and a dark shade), or any other one.")}>
        <div className="comment-colors">
          {COMMENT_COLORS.map((c) => {
            const tint = commentColor(c);
            const on = (card.color || "yellow") === c;
            return <button key={c} type="button" title={c === "yellow" ? tr("yellow (default)") : c} aria-label={c} aria-pressed={on}
              className={classes("comment-swatch", tint.className, on && "on")} onClick={() => onChange({ color: c === "yellow" ? undefined : c })} />;
          })}
          <label className={classes("comment-swatch custom", !!card.color?.startsWith("#") && "on")} title={tr("another color")}
            style={card.color?.startsWith("#") ? { background: card.color } : undefined}>
            <input type="color" value={card.color?.startsWith("#") ? fullHex(card.color) : "#ffffff"} onChange={(e) => onChange({ color: e.target.value })} />
          </label>
          <span className="muted small mono">{card.color || "yellow"}</span>
        </div>
      </Field>
      <p className="muted small">{tr("Drag the card on the graph to move it (a pinned card keeps that place next to its step); Delete removes it when it is selected. A comment is a note for the people who read the pipeline: the sequencer never runs it, and the run page shows it under its phase, or at the bottom of its sub-pipeline.")}</p>
    </div>
  );
}

/** A '#rgb' color as '#rrggbb' (what a color input takes). */
function fullHex(color: string): string {
  return color.length === 4 ? "#" + color.slice(1).split("").map((c) => c + c).join("") : color;
}

function GroupDialog({ subs, onClose, onGroup }: { subs: Record<string, any>; onClose: () => void; onGroup: (name: string) => void }) {
  const [name, setName] = useState(freeName("group", Object.keys(subs)));
  return (
    <Dialog title={tr("Group into a sub-pipeline")} onClose={onClose} footer={<button className="primary" disabled={!name || name in subs} onClick={() => onGroup(name)}>{tr("Group")}</button>}>
      <Markdown text={tr("The selected steps become a sub-pipeline, and a `uses` step takes their place: it needs what they needed from outside, and the steps that needed them now need it. Their own `needs` between them stay.")} />
      <Field label={tr("Name")} error={idProblem(name, Object.keys(subs))}><Text value={name} onChange={(v) => setName(idInput(v))} /></Field>
    </Dialog>
  );
}

// ── palette ─────────────────────────────────────────────────────────────

function Palette({ palette, held, subs, part, setPart, onAdd, selected, onComment }: {
  palette: any; held: string[]; subs: Record<string, any>; part: string; setPart?: (p: "steps" | "finally") => void;
  onAdd: (step: any, part?: "steps" | "finally") => void; selected: number; onComment: () => void;
}) {
  const setHelp = useHelp();
  const { ctx } = useSession();
  const comps: [string, any][] = palette ? Object.entries<any>(palette.slots).filter(([id]) => held.includes(id)) : [];
  const common = (cmd: string) => comps.length > 1 && comps.every(([, c]) => cmd in c.commands);
  const allCommands = [...new Set(comps.flatMap(([, c]) => Object.keys(c.commands)))];
  return (
    <div className="palette">
      {setPart && (
        <div className="segmented small">
          <button className={part === "steps" ? "selected" : ""} onClick={() => setPart("steps")}>{tr("add to steps")}</button>
          <button className={part === "finally" ? "selected" : ""} onClick={() => setPart("finally")}>{tr("add to finally")}</button>
        </div>
      )}
      <div className="muted small">{setPart && <>{trx("new steps go to {0} (or click a lane of the graph),", <strong>{part === "finally" ? "finally" : "steps"}</strong>)}{" "}</>}{selected ? tr("after the {0} selected", selected) : tr("first in it")}</div>
      {comps.length > 1 && (
        <div className="palette-group">
          <div className="palette-title" onMouseEnter={() => setHelp({ title: tr("for_each: slots"), text: tr("One step that runs on every slot of the phase, in parallel.") })}>{tr("every slot")}</div>
          {allCommands.filter(common).map((cmd) => (
            <button key={cmd} className="palette-item" onClick={() => onAdd({ id: cmd, for_each: "slots", do: cmd })}>{cmd}</button>
          ))}
        </div>
      )}
      {comps.map(([id, c]) => (
        <details key={id} className="palette-group" open={comps.length <= 2}>
          <summary className="palette-title" title={tr("slot {0}: role {1} (its lab role gives the commands), inputs of slot class {2}{3}", id, c.role, c.slot_class, c.stage_slot ? `, in stage slot ${c.stage_slot}` : ", ad hoc")}><Named kind="slot" name={id} /> <Named kind="role" name={c.role} className="muted small" /></summary>
          {Object.entries<any>(c.commands).map(([cmd, info]) => (
            <button key={cmd} className="palette-item" onClick={() => onAdd({ id: `${cmd}_${id}`, slot: id, do: cmd })}
              onMouseEnter={() => setHelp({ title: tr("{0} on {1}", cmd, id), text: tr("{0}\n\noffered by {1}{2}", info.description || info.help || "", info.from, Object.entries<any>(info.implementations || {}).map(([h, i]) => tr("\n\n- on **{0}**: `{1}` ({2}){3}", h, summary(i.spec), i.from, typeof i.spec?.comments === "string" && i.spec.comments.trim() ? `: ${i.spec.comments.trim().replace(/\s*\n\s*/g, " ")}` : "")).join("")) })}>
              {cmd}
            </button>
          ))}
        </details>
      ))}
      {!palette && <p className="muted small">{tr("The slots come from the setup configuration of the test definition.")}</p>}
      <div className="palette-group">
        <div className="palette-title">{tr("anywhere")}</div>
        <button className="palette-item" onClick={() => onAdd({ id: "run", delay: "30s" })} onMouseEnter={() => setHelp({ title: "delay", text: tr("Wait for a duration: a test with no objective end, such as a scenario that runs by itself.") })}>{tr("delay")}</button>
        <button className="palette-item" onClick={() => onAdd({ id: "wait", wait_for: { state: "running", slot: held[0] || "", timeout: "30s" } })}
          onMouseEnter={() => setHelp({ title: "wait_for", text: tr("Wait until a check passes: state, log line, port, URL, file, command.") })}>{tr("wait for")}</button>
        <button className="palette-item" onClick={() => onAdd({ id: "check", run: "echo ok" })} onMouseEnter={() => setHelp({ title: "run", text: tr("An inline shell command, on a slot's lab component or in the run folder on the sequencer host.") })}>{tr("shell command")}</button>
        <button className="palette-item" onClick={() => onAdd({ id: "check", python: { code: "import sys\n\nprint(keys['run']['id'])\nsys.exit(0)\n" } })}
          onMouseEnter={() => setHelp({ title: "python", text: tr("A Python script or inline code, on a slot's lab component or on the sequencer host, with the run's keys as `keys`. Exit 0 succeeds; an exception makes the step an error.") })}>{tr("Python script")}</button>
        <button className="palette-item" onClick={() => onAdd({ id: "api", http: { url: "http://localhost:8080/api/status" } })}
          onMouseEnter={() => setHelp({ title: "http", text: tr("An HTTP request (a REST API call) from the sequencer host: URL, method, headers, body; it succeeds when the answer is the expected one.") })}>{tr("REST API call")}</button>
        <button className="palette-item" onClick={() => onAdd({ id: "criteria", exploit: { criteria: [], data: [] } })}
          onMouseEnter={() => setHelp({ title: "exploit", text: tr("Check criteria (mexploit scenarios of the test definition) on outputs of the run.\n\n- Run by exploit_runner on the sequencer host.\n- The datapack holds only the criteria such steps name.\n- The run page shows each check and the report.") })}>{tr("check criteria")}</button>
        <button className="palette-item" onClick={() => onAdd({ id: "plug_cable", manual: { title: tr("Plug cable A"), text: tr("Plug **cable A** on pin F."), checks: [tr("Cable A plugged on pin F")] } })}
          onMouseEnter={() => setHelp({ title: "manual", text: tr("An operation a person does on the bench (plug a cable, press a button): the run waits.\n\n- The run page opens a dialog with its text (Markdown, pictures of the test definition's folder) and its checks.\n- The operator ticks each check, then answers Done or Failed.") })}>{tr("manual operation")}</button>
        {(ctx.step_types || []).map((t: string) => <button key={t} className="palette-item" onClick={() => onAdd({ id: t, [t]: {} })}>{t}</button>)}
        <button className="palette-item comment-item" onClick={onComment}
          onMouseEnter={() => setHelp({ title: "comment", text: tr("A note on the graph, like a sticky note (Markdown): why the steps are this way, what to beware of.\n\n- Kept in the file with its place on the graph and its color.\n- Never run.\n- Shown on the run page under its phase, or at the bottom of its sub-pipeline.") })}>{tr("comment")}</button>
      </div>
      <SubPalette subs={subs} onAdd={onAdd} />
    </div>
  );
}

const ORIGIN_HELP: Record<string, string> = {
  here: tr("Defined in this file (pipeline.subpipelines): only this file can use them."),
  included: tr("From a shared sub-pipelines file this test definition includes (pipeline.include)."),
  library: tr("From a shared sub-pipelines file of the workspace that this test definition does not include yet: using one adds the file to pipeline.include."),
};

/** The sub-pipelines a step can use: those of this file on one line, then those of each shared file. */
function SubPalette({ subs, onAdd }: { subs: Record<string, any>; onAdd: (step: any) => void }) {
  const setHelp = useHelp();
  const names = Object.keys(subs);
  if (!names.length) return null;
  const groups: [string, string, string[]][] = [];           // [origin, file, names]
  const here = names.filter((n) => subs[n].origin === "here");
  if (here.length) groups.push(["here", "", here]);
  for (const origin of ["included", "library"]) {
    const files = [...new Set(names.filter((n) => subs[n].origin === origin).map((n) => subs[n].file as string))].sort();
    for (const f of files) groups.push([origin, f, names.filter((n) => subs[n].origin === origin && subs[n].file === f)]);
  }
  const item = (n: string) => (
    <button key={n} className="palette-item" onClick={() => onAdd({ id: n, uses: n, ...(Object.keys(subs[n].params || {}).length ? { with: clone(subs[n].params) } : {}) })}
      onMouseEnter={() => setHelp({ title: tr("uses {0}", n), text: tr("Runs the sub-pipeline as one step: {0}\n\n{1}{2}", (subs[n].steps || []).join(", "), subs[n].file ? `From \`${subs[n].file}\`. ` : "", ORIGIN_HELP[subs[n].origin] || "") })}>{n}</button>
  );
  return (
    <div className="palette-group">
      <div className="palette-title">{tr("sub-pipelines")}</div>
      {groups.map(([origin, file, ns]) => (
        <div key={origin + file} className={classes("palette-subs", origin)}>
          <div className="palette-from" title={ORIGIN_HELP[origin]}>
            {origin === "here" ? tr("in this file") : <><code>{file.split("/").pop()}</code>{origin === "library" && <span className="muted">{" "}{tr("· not included")}</span>}</>}
          </div>
          {ns.map(item)}
        </div>
      ))}
    </div>
  );
}

// ── forms ───────────────────────────────────────────────────────────────

/** The criteria an exploit step checks (scenario folders, relative to the test definition, or the sessions of an
 *  exploit_runner configuration) and the files of the run they read (`[<phase>:]<slot or *>/<path>`, globs allowed). */
function ExploitEditor({ value, onChange, testdef, phaseIds, phaseSlots, slotRoles, help }: {
  value: any; onChange: (v: any) => void; testdef?: string; phaseIds: string[]; phaseSlots: Record<string, string[]>;
  slotRoles: Record<string, string>; help: (field?: string) => any;
}) {
  const { sid, ctx } = useSession();
  const [scenarios, setScenarios] = useState<any[] | null>(null);
  const [runners, setRunners] = useState<any[]>([]);
  useEffect(() => {
    get<any>(`edit/sessions/${sid}/criteria`).then((ov) => {
      setScenarios(ov.scenarios || []);
      setRunners(ov.runner_configs || []);
    }).catch(() => setScenarios([]));
  }, [sid]);
  const v = value || {};
  // the criteria from scenario folders, or from the sessions of an exploit_runner configuration
  const [byConfig, setByConfig] = useState<boolean>(v.config !== undefined);
  const switchTo = (config: boolean) => {
    setByConfig(config);
    const next = { ...v };
    delete next[config ? "criteria" : "config"];
    if (!config) next.criteria = [];
    onChange(next);
  };
  const runnerChoices: Choice[] = runners.filter((r: any) => !r.error).map((r: any) => ({
    value: relPath(testdef || "", r.path),
    description: tr("{0} session(s){1}", (r.sessions || []).length, r.name ? `: ${r.name}` : ""),
  }));
  const set = (k: string, x: any) => {
    const next = { ...v, [k]: x };
    if (x === undefined || x === "" || (k !== "criteria" && k !== "data" && Array.isArray(x) && !x.length)) delete next[k];
    onChange(next);
  };
  // the scenario folders of the workspace, as paths relative to the test definition: its own first
  const criteriaChoices: Choice[] = (scenarios || []).map((s: any) => ({ value: relPath(testdef || "", s.path), description: tr("{0} file(s){1}", s.files.length, s.testdef === testdef ? ", of this test definition" : s.testdef ? `, of ${s.testdef}` : "") }))
    .sort((a, b) => Number(a.value.startsWith("..")) - Number(b.value.startsWith("..")) || a.value.localeCompare(b.value));
  // what each phase collects: the outputs the role of each of its slots foresees (lab role `outputs`), then its whole
  // output folder; any sub-folder, file or pattern can be typed too
  const dataChoices: Choice[] = phaseIds.flatMap((ph) => [
    ...(phaseSlots[ph] || []).flatMap((sl) => {
      const role = slotRoles[sl];
      const outputs: any[] = ctx.lab?.roles?.[role]?.outputs || [];
      return [
        ...outputs.map((o) => ({ value: `${ph}:${sl}/output/${o.name}`, description: tr("{0} of slot {1}, foreseen by its role {2}{3}", o.optional ? "optional output" : "output", sl, role, o.description ? `: ${o.description}` : "") })),
        { value: `${ph}:${sl}/output/`, description: tr("everything phase {0} collected from slot {1}{2}", ph, sl, outputs.length ? "" : ` (its role ${role} lists no outputs)`) },
      ];
    }),
    { value: `${ph}:*/output/`, description: tr("the outputs of every slot, collected in phase {0}", ph) },
  ]);
  const unknown = asList(v.criteria).filter((c: string) => scenarios && !criteriaChoices.some((ch) => ch.value === c.replace(/\/$/, "") || ch.value.startsWith(c.replace(/\/$/, "") + "/")));
  const unknownConfig = byConfig && v.config && !runnerChoices.some((ch) => ch.value === v.config);
  return (
    <div className="sub-form">
      <Toggle value={byConfig} onChange={switchTo} label={tr("Run an exploit_runner configuration")} />
      {byConfig ? (
        <Field label={tr("exploit_runner configuration")} help={help("config")}
          error={unknownConfig ? tr("no exploit_runner configuration {0}", v.config) : null}
          hint={tr("its sessions name the criteria; its dictionaries, keys and dates are used, every session runs on the data below; relative to the test definition")}>
          <Combo mono value={v.config} onChange={(x) => set("config", x)} choices={runnerChoices} />
        </Field>
      ) : (
        <Field label={tr("Criteria")} help={help("criteria")} error={unknown.length ? tr("no scenario in {0}", unknown.join(", ")) : null}
          hint={tr("scenario folders (of *.mexploit.yml files), relative to the test definition")}>
          <Tags value={asList(v.criteria)} onChange={(x) => set("criteria", x)} choices={criteriaChoices} />
        </Field>
      )}
      <Field label={tr("Data")} help={help("data")} hint={tr("files of the run: [phase:]slot/output/<sub-folder, file or pattern such as aaa_*.csv>; the outputs the lab roles foresee are proposed")}>
        <Tags keys value={asList(v.data)} onChange={(x) => set("data", x)} choices={dataChoices} />
      </Field>
      <div className="inline-fields">
        <Field label={tr("Report title")} help={help("name")}><Text keys value={v.name} onChange={(x) => set("name", x)} placeholder={byConfig ? tr("the name of the configuration") : tr("the test name and the step id")} /></Field>
      </div>
    </div>
  );
}

/** The parameters a `do:` step gives its command (`with:`): those its role declares, each with the default of
 *  the class of every lab component its slots can be bound to (a step that gives none takes it). */
function CommandParams({ declared, defaults, value, onChange, help }: {
  declared: Record<string, string>; defaults: Record<string, string[]>; value: any; onChange: (v: any) => void; help?: string;
}) {
  const own: Record<string, any> = value && typeof value === "object" ? value : {};
  const names = [...new Set([...Object.keys(declared), ...Object.keys(own)])];
  if (!names.length) return null;
  const set = (n: string, x: string) => {
    const next = { ...own, [n]: x };
    if (x === "" || x === undefined) delete next[n];
    onChange(Object.keys(next).length ? next : undefined);
  };
  return (
    <Field label={tr("Parameters")} help={help} wide hint={tr("values for this step only: templates, run-time keys allowed (slot.*, component.vars.*, params.* of a sub-pipeline)")}>
      <table className="grid compact">
        <tbody>
          {names.map((n) => {
            const known = n in declared;
            const needed = known && own[n] === undefined && (defaults[n] || []).some((d) => d.endsWith(": no default"));
            return (
              <tr key={n}>
                <td><code>{n}</code></td>
                <td><Text keys mono value={own[n] === undefined ? "" : String(own[n])} onChange={(x) => set(n, x)}
                  placeholder={(defaults[n] || []).filter((d) => !d.endsWith(": no default")).map((d) => tr("default {0}", d)).join(" · ") || tr("required: no default")} /></td>
                <td className={classes("small", known ? (needed ? "error-text" : "muted") : "error-text")}>
                  {!known ? tr("not a parameter of this command") : needed ? tr("needed: {0}", (defaults[n] || []).filter((d) => d.endsWith(": no default")).join(", ")) : declared[n]}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Field>
  );
}

/** The keys an exploit step gives its criteria (`with:`), as `params.<name>`: those its criteria read that nothing
 *  defines are proposed, with the problems of the ones given (a key of the test is never overridden). */
function ExploitKeys({ testdef, criteria, config, value, onChange, help }: {
  testdef?: string; criteria: string[]; config?: string; value: any; onChange: (v: any) => void; help?: string;
}) {
  const { sid } = useSession();
  const [found, setFound] = useState<any>(null);
  const given = value && typeof value === "object" ? value : {};
  useEffect(() => {
    if (!testdef || (!criteria.length && !config)) return setFound(null);
    let current = true;
    const t = setTimeout(() => post<any>(`edit/sessions/${sid}/exploit_keys`, { testdef, criteria, config, with: given })
      .then((r) => current && setFound(r)).catch(() => current && setFound(null)), 300);
    return () => {
      current = false;
      clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sid, testdef, config, JSON.stringify(criteria), JSON.stringify(given)]);
  const missing: any[] = found?.missing || [];
  const proposed = [...new Set(missing.map((m) => (m.key.startsWith("params.") ? m.key : `params.${m.key.split(".").pop()}`)))];
  const notes: string[] = [...(found?.problems || []), ...(found?.warnings || [])];
  return (
    <Field label={tr("Keys of the criteria")} help={help} wide
      error={missing.length ? tr("read by the criteria, defined nowhere: {0}", [...new Set(missing.map((m) => m.key))].join(", ")) : null}
      hint={<>{trx("give them as {0} and read them as {1} in the scenarios: a key of the test is never overridden", <code>params.&lt;name&gt;</code>, <code>{"{{ params.<name> }}"}</code>)}</>}>
      <KeyValues keys value={given} onChange={(v) => onChange(Object.keys(v).length ? v : undefined)}
        known={proposed.filter((k) => !(k in given)).map((k) => ({ value: k, description: tr("read by the criteria, defined nowhere") }))} />
      {notes.length > 0 && <ul className="warn-list small">{notes.map((n) => <li key={n}>{n.replace(/^its 'with': /, "")}</li>)}</ul>}
    </Field>
  );
}

/** The lab command a 'do:' step runs, as the lab gives it to each of its slots: what the role offers (its
 *  description and parameters), and how each lab component that can be bound implements it (what it runs, where it is
 *  defined, its comments), each with Edit: the lab config in the Editor, in a new browser tab, on that command. */
function CommandDialog({ command, targets, palette, onClose }: { command: string; targets: string[]; palette: any; onClose: () => void }) {
  const rows = targets.map((t) => ({ slot: t, info: palette?.slots?.[t], cmd: palette?.slots?.[t]?.commands?.[command] }));
  // the places it is defined: one Edit in the footer when there is only one
  const places = new Map<string, { name: string; component: string; source: string }>();
  for (const r of rows) for (const [host, impl] of Object.entries<any>(r.cmd?.implementations || {}))
    if (!places.has(impl.from || `host ${host}`)) places.set(impl.from || `host ${host}`, { name: command, component: host, source: impl.from || "" });
  const only = places.size === 1 ? [...places.values()][0] : null;
  const editButton = (lc: { name: string; component: string; source: string }, small?: boolean) => (
    <button className={classes("edit-testdef", small && "small")} onClick={() => editLabCommand(lc)}
      title={tr("Open the lab config in the Editor (in place), in a new browser tab, on the command '{0}' {1}", lc.name, lc.source ? `of ${lc.source}` : `(to implement it on ${lc.component})`)}>
      {trx("{0}Edit", <NavIcon name="edit" size={small ? 14 : 16} />)}</button>
  );
  return (
    <Dialog title={tr("Command {0}", command)} onClose={onClose} wide footer={<>{only && editButton(only)}<button onClick={onClose}>{tr("Close")}</button></>}>
      {rows.map(({ slot, info, cmd }) => (
        <section key={slot} className="command-details">
          <h4><Named kind="slot" name={slot} />{info && <>{" "}<Named kind="role" name={info.role} className="muted small" /></>}{cmd?.from && <span className="muted small">{" "}{trx("· offered by {0}", cmd.from)}</span>}</h4>
          {!cmd ? <p className="warn-text small">{info ? tr("The role of this slot offers no command '{0}'.", command) : tr("This slot is not in the setup configuration.")}</p> : <>
            {(cmd.description || cmd.help) && <Markdown text={cmd.description || cmd.help} className="small" />}
            {Object.keys(cmd.params || {}).length > 0 && (
              <div className="small">{tr("Parameters")}:{" "}{Object.entries<any>(cmd.params).map(([n, d], i) => <span key={n}>{i > 0 && ", "}<code title={typeof d === "string" ? d : d?.description || ""}>{n}</code></span>)}</div>
            )}
            {Object.keys(cmd.implementations || {}).length === 0
              ? <p className="muted small">{tr("No lab component that this slot can be bound to implements it.")}</p>
              : (
                <table className="grid compact command-impls">
                  <thead><tr><th>{tr("Lab component")}</th><th>{tr("Defined in")}</th><th>{tr("Runs")}</th><th /></tr></thead>
                  <tbody>
                    {Object.entries<any>(cmd.implementations).map(([host, impl]) => (
                      <tr key={host}>
                        <td><code>{host}</code></td>
                        <td>{impl.from || <span className="muted">-</span>}</td>
                        <td><code className="small">{summary(impl.spec)}</code>
                          {impl.spec?.params && Object.keys(impl.spec.params).length > 0 && <div className="muted small">{trx("defaults: {0}", Object.entries<any>(impl.spec.params).map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join(", "))}</div>}
                          <CommentsNote text={impl.spec?.comments} compact /></td>
                        <td>{editButton({ name: command, component: host, source: impl.from || "" }, true)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
          </>}
        </section>
      ))}
      {!rows.length && <p className="muted small">{tr("Pick the slot(s) of the step first: their roles give the command.")}</p>}
    </Dialog>
  );
}

function useStepHelp(schemas: any) {
  return (field: string) => helpText(schemas.testdef, ["pipeline", "phases", 0, "steps", 0, field]);
}

function StepForm({ step, part, siblings, palette, held, subs, isSub, schemas, onChange, onOpenSub, onUsed, testdef, phaseIds, phaseSlots }: {
  step: any; part: string; siblings: any[]; palette: any; held: string[]; subs: Record<string, any>; isSub: boolean; schemas: any;
  onChange: (s: any) => void; onOpenSub: (n: string) => void; onUsed?: (n: string) => void;
  testdef?: string; phaseIds?: string[];      // for an exploit step: where its criteria are, the phases its data can come from
  phaseSlots?: Record<string, string[]>;      // and the slots each phase holds (whose outputs it collects)
}) {
  const { ctx } = useSession();
  const help = useStepHelp(schemas);
  const plugins: string[] = ctx.step_types || [];
  const action = stepAction(step, plugins);
  const set = (k: string, v: any) => {
    const next = { ...step, [k]: v };
    if (v === undefined || v === "" || v === false || (Array.isArray(v) && !v.length) || (k === "retries" && !v)) delete next[k];
    onChange(next);
  };
  const comps: Choice[] = (palette ? Object.entries<any>(palette.slots) : []).filter(([id]) => isSub || held.includes(id))
    .map(([id, c]) => ({ value: id, kind: "slot" as const, description: tr("{0} · role {1} · inputs of {2}{3}", c.name || "", c.role, c.slot_class, c.stage_slot ? ` · stage_slot ${c.stage_slot}` : " · ad hoc") }));
  const roles = [...new Set(comps.map((c) => palette.slots[c.value].role))];
  const targetMode = step.slot ? "slot" : step.for_each === "slots" ? "all" : Array.isArray(step.for_each) ? "list"
    : typeof step.for_each === "string" && roles.includes(step.for_each) ? "role" : typeof step.for_each === "string" ? "expr" : "none";
  const targets: string[] = step.slot ? [step.slot] : targetMode === "all" ? held : targetMode === "list" ? step.for_each
    : targetMode === "role" ? comps.filter((c) => palette.slots[c.value].role === step.for_each).map((c) => c.value) : [];
  const commandChoices: Choice[] = useMemo(() => {
    if (!palette || !targets.length) return [];
    const sets = targets.map((t) => palette.slots[t]?.commands || {});
    const names = Object.keys(sets[0]).filter((n) => sets.every((s) => n in s));
    return names.map((n) => ({ value: n, description: `${sets[0][n].description || sets[0][n].help || ""} (${sets[0][n].from})` }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [palette, JSON.stringify(targets)]);
  // the parameters its command declares, with the default of each lab component its slots can be bound to
  const paramInfo = useMemo(() => {
    const declared: Record<string, string> = {};
    const defaults: Record<string, string[]> = {};
    if (!palette || !step.do) return { declared, defaults };
    for (const t of targets) {
      const c = palette.slots[t]?.commands?.[step.do];
      if (!c) continue;
      Object.assign(declared, c.params || {});
      for (const [host, impl] of Object.entries<any>(c.implementations || {}))
        for (const n of Object.keys(c.params || {})) {
          const d = impl.spec?.params?.[n];
          const text = d === undefined ? `${host}: no default` : `${JSON.stringify(d)} (${host})`;
          if (!(defaults[n] ||= []).includes(text)) defaults[n].push(text);
        }
    }
    return { declared, defaults };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [palette, step.do, JSON.stringify(targets)]);
  const setTarget = (mode: string | null) => {
    const next = { ...step };
    delete next.slot;
    delete next.for_each;
    if (mode === "slot") next.slot = held[0] || "";
    if (mode === "all") next.for_each = "slots";
    if (mode === "list") next.for_each = held.slice(0, 2);
    if (mode === "role") next.for_each = roles[0] || "";
    onChange(next);
  };
  const [showCommand, setShowCommand] = useState(false);
  const others = siblings.filter((s) => s.id !== step.id).map((s) => ({ value: s.id, description: label(s, plugins) }));
  const ifChoices: Choice[] = others.flatMap((o) => [
    { value: tr("not succeeded('{0}')", o.value), description: tr("when {0} did not succeed: cleanup after a failure", o.value) },
    { value: `succeeded('${o.value}')`, description: tr("only when {0} succeeded", o.value) },
  ]);
  return (
    <div className="step-form">
      <Field label={tr("Id")} help={help("id")}><IdText value={step.id} taken={siblings.map((s) => s.id)} onChange={(v) => set("id", v)} /></Field>
      {action !== "exploit" && action !== "manual" && <Field label={tr("On")} help={help("for_each")}>
        <Choices folded value={targetMode === "expr" ? null : targetMode} onChange={setTarget} allowNone={tr("no slot")} choices={[
          { value: "slot", label: tr("a slot") }, { value: "all", label: tr("every slot"), description: tr("of the phase, in parallel") },
          { value: "list", label: tr("some slots"), description: tr("in parallel") }, { value: "role", label: tr("a role") },
        ]} />
      </Field>}
      {targetMode === "slot" && <Field label={tr("Slot")} help={help("slot")}><Combo keys value={step.slot} onChange={(v) => set("slot", v)} choices={comps} strict={!isSub} /></Field>}
      {targetMode === "list" && <Field label={tr("Slots")} help={help("for_each")}><Tags value={step.for_each} onChange={(v) => set("for_each", v)} choices={comps} /></Field>}
      {targetMode === "role" && <Field label={tr("Role")}><Combo value={step.for_each} onChange={(v) => set("for_each", v)} choices={roles.map((r) => ({ value: r }))} /></Field>}
      {targetMode === "expr" && <Field label="for_each" help={help("for_each")}><Text keys mono value={step.for_each} onChange={(v) => set("for_each", v)} /></Field>}
      {/* what the step does is set by the step type picked in the palette (left panel), not changed here: this panel
          configures the step as it is; another type is another step */}
      <Field label={tr("Does")} help={help(action || "do")}
        hint={action ? null : tr("no step type: add a step of the type wanted from the left panel, then delete this one")}>
        <span className={classes("badge step-type", !action && "bad")}>{action ? stepTypeLabel(action) : tr("nothing")}</span>
      </Field>
      {action === "do" && (
        <Field label={tr("Command")} help={help("do")} hint={!targets.length ? tr("pick the slot(s) first: their roles give the commands") : null}>
          <Combo value={step.do} onChange={(v) => set("do", v)} choices={commandChoices} strict={commandChoices.length > 0} />
          {step.do && palette && <button className="link small command-details-link" onClick={() => setShowCommand(true)}
            title={tr("What the command '{0}' runs on each lab component its slots can be bound to, with Edit to open it in the lab", step.do)}>{tr("Command details…")}</button>}
        </Field>
      )}
      {showCommand && step.do && <CommandDialog command={step.do} targets={targets} palette={palette} onClose={() => setShowCommand(false)} />}
      {action === "do" && <CommandParams declared={paramInfo.declared} defaults={paramInfo.defaults} value={step.with} onChange={(v) => set("with", v)} help={help("with")} />}
      {action === "run" && <Field label={tr("Command")} help={help("run")} wide><Text keys mono multiline value={step.run} onChange={(v) => set("run", v)} /></Field>}
      {action === "python" && <PythonEditor value={step.python} onChange={(v) => set("python", v)} uri={`inmemory:///step/${part}/${step.id}.py`}
        help={(f) => helpText(schemas.testdef, ["pipeline", "phases", 0, "steps", 0, "python", ...(f ? [f] : [])])} />}
      {action === "http" && <div className="sub-form"><HttpEditor value={step.http} onChange={(v) => set("http", v)} withSave
        help={(f) => helpText(schemas.testdef, ["pipeline", "phases", 0, "steps", 0, "http", ...(f ? [f] : [])])} /></div>}
      {action === "exploit" && <ExploitEditor value={step.exploit} onChange={(v) => set("exploit", v)} testdef={testdef} phaseIds={phaseIds || []}
        phaseSlots={phaseSlots || {}} slotRoles={palette ? Object.fromEntries(Object.entries<any>(palette.slots).map(([id, c]) => [id, c.role])) : {}} help={(f) => helpText(schemas.testdef, ["pipeline", "phases", 0, "steps", 0, "exploit", ...(f ? [f] : [])])} />}
      {action === "exploit" && <ExploitKeys testdef={testdef} criteria={asList(step.exploit?.criteria)} config={step.exploit?.config || undefined} value={step.with} onChange={(v) => set("with", v)} help={help("with")} />}
      {action === "manual" && <ManualEditor value={step.manual} onChange={(v) => set("manual", v)} steps={others}
        help={(f) => helpText(schemas.testdef, ["pipeline", "phases", 0, "steps", 0, "manual", ...(f ? [f] : [])])} />}
      {action === "delay" && <Field label={tr("Duration")} help={help("delay")}><Text keys value={step.delay} onChange={(v) => set("delay", v)} placeholder={tr("30s, or {{ scenario.duration_s }}s")} /></Field>}
      {action === "wait_for" && <WaitForEditor value={step.wait_for} onChange={(v) => set("wait_for", v)} withSlot={!step.slot} slots={comps} />}
      {(action === "push" || action === "pull") && (
        <div className="inline-fields">
          <Field label={tr("From")} help={help(action)}><Text keys mono value={step[action]?.from} onChange={(v) => set(action, { ...step[action], from: v })} /></Field>
          <Field label={tr("To")}><Text keys mono value={step[action]?.to} onChange={(v) => set(action, { ...step[action], to: v })} /></Field>
        </div>
      )}
      {action === "uses" && (
        <>
          <Field label={tr("Sub-pipeline")} help={help("uses")}>
            <Combo value={step.uses} onChange={(v) => set("uses", v)} choices={Object.entries(subs).map(([n, s]) => ({ value: n, description: `${s.origin === "here" ? "in this file" : `${s.file}${s.origin === "library" ? " (not included yet)" : ""}`}: ${(s.steps || []).join(", ")}` }))} strict
              onPick={(n) => { onChange({ ...step, uses: n, ...(Object.keys(subs[n]?.params || {}).length ? { with: { ...clone(subs[n].params), ...(step.with || {}) } } : {}) }); onUsed?.(n); }} />
            {step.uses && <button className="link small" onClick={() => onOpenSub(step.uses)}>{trx("open {0}", step.uses)}</button>}
          </Field>
          {step.uses && subs[step.uses] && <div className="small muted">{trx("{0}, its steps: {1}", subs[step.uses].origin === "here" ? tr("defined in this file") : <>{trx("from {0}", <code>{subs[step.uses].file}</code>)}</>, (subs[step.uses].steps || []).join(" → "))}</div>}
          {Object.keys(subs[step.uses]?.params || {}).length > 0 && (
            <Field label={tr("Parameters")} help={help("with")}>
              <KeyValues value={step.with} onChange={(v) => set("with", v)} known={Object.entries<any>(subs[step.uses].params).map(([k, v]) => ({ value: k, description: tr("default: `{0}`", JSON.stringify(v)) }))} />
            </Field>
          )}
        </>
      )}
      {plugins.includes(action) && <Field label={tr("Options")} help={tr("Given to the plugin step type.")}><KeyValues value={step[action]} onChange={(v) => set(action, v)} /></Field>}
      <Field label={tr("Needs")} help={help("needs")}><Tags value={step.needs} onChange={(v) => set("needs", v)} choices={others} /></Field>
      <Section title={tr("Options")} collapsed={!(step.if || step.timeout || step.retries || step.expect || step.detach !== undefined || step.continue_on_error || step.env || (step.breakpoint && step.breakpoint !== "manual"))}>
        <Field label={tr("Only if")} help={help("if")}><Combo keys mono value={step.if} onChange={(v) => set("if", v)} choices={ifChoices} /></Field>
        <div className="inline-fields">
          <Field label={tr("Timeout")} help={help("timeout")}><Text keys value={step.timeout} onChange={(v) => set("timeout", v)} placeholder="none" /></Field>
          <Field label={tr("Retries")} help={help("retries")}><Text value={step.retries} onChange={(v) => set("retries", v ? Number(v) : undefined)} placeholder="0" /></Field>
        </div>
        {(action === "do" || action === "run" || action === "python") && (
          <>
            <ExpectEditor value={step.expect} onChange={(v) => set("expect", v)} />
            <Field label={tr("Detach")} help={help("detach")}>
              <Choices value={step.detach === undefined ? null : String(step.detach)} onChange={(v) => set("detach", v === null ? undefined : v === "true")} allowNone={tr("as the command says")}
                choices={[{ value: "true", label: tr("start and go on") }, { value: "false", label: tr("wait for the end") }]} />
            </Field>
          </>
        )}
        {action === "exploit"
          // an exploit step goes on by default and still counts: unchecked writes false, checked removes it
          ? <Field label={tr("Go on after a failure")} help={help("continue_on_error")}><Toggle value={step.continue_on_error !== false} onChange={(v) => onChange(v ? (({ continue_on_error: _, ...rest }) => rest)(step) : { ...step, continue_on_error: false })}
            label={step.continue_on_error === true ? tr("steps that need it still run, and it is left out of the verdict") : tr("steps that need it still run (its checks still count in the verdict)")} /></Field>
          : <Field label={tr("Go on after a failure")} help={help("continue_on_error")}><Toggle value={step.continue_on_error} onChange={(v) => set("continue_on_error", v)} label={tr("steps that need it still run")} /></Field>}
        {part !== "finally" && <Field label={tr("Breakpoint")} help={help("breakpoint")}>
          <Choices value={step.breakpoint && step.breakpoint !== "manual" ? step.breakpoint : null} onChange={(v) => set("breakpoint", v || undefined)} allowNone={tr("manual")}
            choices={[{ value: "always", label: tr("always"), description: tr("pause the run after it, every time") },
              { value: "on_error", label: tr("on error"), description: tr("pause the run after it when it failed or is in error") }]} />
        </Field>}
        <Field label={tr("Environment")} help={help("env")}><KeyValues keys value={step.env} onChange={(v) => set("env", Object.keys(v).length ? v : undefined)} /></Field>
      </Section>
      {part === "finally" && <p className="muted small">{tr("A finally step runs at the end of the phase in every case, cancel included.")}</p>}
    </div>
  );
}

/** A manual operation: its title, its text (Markdown, shown as the operator sees it, without the pictures) and its
 *  checks, one per line. */
function ManualEditor({ value, onChange, help, steps }: { value: any; onChange: (v: any) => void; help: (field?: string) => string | undefined; steps: { value: string; description?: string }[] }) {
  const v = value || {};
  const set = (k: string, x: any) => onChange({ ...v, [k]: x });
  // the checks as typed (an empty line kept while typing the next one), written as a list without empty ones
  const [checks, setChecks] = useState<string>((v.checks || []).join("\n"));
  useEffect(() => {
    if (checks.split("\n").map((l) => l.trim()).filter(Boolean).join("\n") !== (v.checks || []).join("\n")) setChecks((v.checks || []).join("\n"));
  }, [JSON.stringify(v.checks || [])]);
  return (
    <div className="sub-form">
      <Field label={tr("Title")} help={help("title")}><Text keys value={v.title} onChange={(x) => set("title", x || undefined)} placeholder={tr("the step id")} /></Field>
      <Field label={tr("What to do")} help={help("text")} wide><Text keys multiline value={v.text} onChange={(x) => set("text", x)}
        placeholder={tr("Plug **cable A** on pin F.\n\n![Pin F](images/pin_f.jpg)")} /></Field>
      {v.text && <div className="manual-preview small"><Markdown text={v.text} /></div>}
      <Field label={tr("Checks")} help={help("checks")} hint={tr("one per line: the operator ticks each before Done")} wide>
        <Text multiline value={checks} onChange={(x) => { setChecks(x); set("checks", x.split("\n").map((l) => l.trim()).filter(Boolean)); }}
          placeholder={tr("Cable A plugged on pin F\nPower LED green")} /></Field>
      <Field label={tr("Redo from")} help={help("redo_from")} hint={tr("earlier steps the operator may run again from, when the bench is not right (each must come before this step)")}>
        <Tags value={v.redo_from} onChange={(x) => set("redo_from", x.length ? x : undefined)} choices={steps} /></Field>
    </div>
  );
}

/** The phases in the order they run: each after the phases it needs (`needs`), else in file order. */
export function phaseOrder(phases: any[]): number[] {
  const ids = phases.map((p) => p?.id);
  const done = new Set<number>();
  const order: number[] = [];
  while (order.length < phases.length) {
    // the first phase, in file order, whose needs have all run; a cycle or unknown need: file order
    const next = phases.findIndex((p, i) => !done.has(i) && (p?.needs || []).every((n: string) => !ids.includes(n) || done.has(ids.indexOf(n))));
    const i = next >= 0 ? next : phases.findIndex((_, j) => !done.has(j));
    done.add(i);
    order.push(i);
  }
  return order;
}

/** Moves a phase to another place of the running order. When the phases run one after the other (each needs
 * only the one before it), the chain follows the new order; otherwise the move is refused if a phase would come
 * before one it needs. The file lists the phases in the new order. */
export function movePhase(phases: any[], from: number, to: number): { phases: any[] } | { error: string } {
  const order = phaseOrder(phases).map((i) => phases[i]);
  const chain = order.every((p, k) => k === 0 ? !(p.needs || []).length : (p.needs || []).length === 1 && p.needs[0] === order[k - 1].id);
  const moved = order.splice(from, 1)[0];
  order.splice(to, 0, moved);
  if (chain) {
    return { phases: order.map((p, k) => {
      const q = { ...p };
      if (k === 0) delete q.needs;
      else q.needs = [order[k - 1].id];
      return q;
    }) };
  }
  for (let k = 0; k < order.length; k++) {
    const later = order.slice(k + 1).map((p) => p.id);
    const bad = (order[k].needs || []).find((n: string) => later.includes(n));
    if (bad) return { error: tr("phase {0} runs after {1} (After phases): change that first", order[k].id, bad) };
  }
  return { phases: order };
}

function PhaseForm({ phase, index, phases, palette, write, onDeleted, onMove }: {
  phase: any; index: number; phases: any[]; palette: any; write: (fn: (d: any) => void) => void; onDeleted: () => void;
  onMove: (delta: number) => void;
}) {
  const { schemas } = useSession();
  const help = (f: string) => helpText(schemas.testdef, ["pipeline", "phases", 0, f]);
  const set = (k: string, v: any) => write((d) => {
    const ph = d.pipeline.phases[index];
    if (k === "id" && v !== ph.id) for (const other of d.pipeline.phases) if (other.needs) other.needs = other.needs.map((n: string) => (n === ph.id ? v : n));
    if (v === undefined || v === "" || (Array.isArray(v) && !v.length)) delete ph[k];
    else ph[k] = v;
  });
  const stageSlotChoices: Choice[] = Object.entries<any>(palette?.stage_slots || {}).map(([s, t]) => ({ value: s, kind: "stage_slot" as const, description: tr("stage type {0}: {1}", t, Object.entries<any>(palette.slots).filter(([, c]) => c.stage_slot === s).map(([id]) => id).join(", ")) }));
  const adhocChoices: Choice[] = Object.entries<any>(palette?.slots || {}).filter(([, c]) => !c.stage_slot).map(([id, c]) => ({ value: id, kind: "slot" as const, description: tr("role {0}", c.role) }));
  const runOrder = phaseOrder(phases);
  const position = runOrder.indexOf(index);
  const earlier = runOrder.slice(0, position).map((i) => phases[i]);
  const fromChoices: Choice[] = earlier.flatMap((p: any) => {
    const comps = palette ? Object.entries<any>(palette.slots).filter(([id, c]) => (c.stage_slot && (p.stage_slots || []).includes(c.stage_slot)) || (p.slots || []).includes(id)).map(([id]) => id) : [];
    return [...comps.map((c) => ({ value: `${p.id}:${c}/output/`, description: tr("outputs of {0} in phase {1}", c, p.id) })), { value: `${p.id}:*/output/`, description: tr("outputs of every slot of {0}", p.id) }];
  });
  const [open, setOpen] = useState(true);
  return (
    <div className="phase-form">
      <div className="form-title bar-toggle" onClick={barToggle(() => setOpen(!open))}>
        <button className="fold" onClick={() => setOpen(!open)}>{open ? "▾" : "▸"}</button>
        <strong>{tr("Phase")}</strong>
        <input className="inline-name" key={phase.id} defaultValue={phase.id} onBlur={(e) => e.target.value && set("id", slug(e.target.value))} />
        <span className="muted small phase-locks">{tr("locks")}{" "}{[...(phase.stage_slots || []).map((n: string) => <Named key={"s" + n} kind="stage_slot" name={n} />), ...(phase.slots || []).map((n: string) => <Named key={n} kind="slot" name={n} />)]}
          {!(phase.stage_slots || []).length && !(phase.slots || []).length && "nothing"}</span>
        <span className="spacer" />
        <button className="small" disabled={position <= 0} onClick={() => onMove(-1)} title={tr("Run it one phase earlier")}>{tr("◀ earlier")}</button>
        <button className="small" disabled={position >= phases.length - 1} onClick={() => onMove(1)} title={tr("Run it one phase later")}>{tr("later ▶")}</button>
        <button className="small danger" onClick={() => {
          if (!window.confirm(tr("Delete phase {0} and its steps?", phase.id))) return;
          write((d) => {
            d.pipeline.phases.splice(index, 1);
            for (const p of d.pipeline.phases) if (p.needs) p.needs = p.needs.filter((n: string) => n !== phase.id);
          });
          onDeleted();
        }}>{tr("Delete")}</button>
      </div>
      {open && (
        <div className="phase-fields">
          <Field label={tr("After phases")} help={help("needs")}><Tags value={phase.needs} onChange={(v) => set("needs", v)} choices={phases.filter((p) => p.id !== phase.id).map((p) => ({ value: p.id }))} /></Field>
          <Field label={tr("Stage slots")} help={help("stage_slots")}><Tags kind="stage_slot" value={phase.stage_slots} onChange={(v) => set("stage_slots", v)} choices={stageSlotChoices} /></Field>
          <Field label={tr("Ad hoc slots")} help={help("slots")}><Tags kind="slot" value={phase.slots} onChange={(v) => set("slots", v)} choices={adhocChoices} /></Field>
          <Field label={tr("Timeout")} help={help("timeout")}><Text value={phase.timeout} onChange={(v) => set("timeout", v)} placeholder="none" /></Field>
          {index > 0 && (
            <Field label={tr("Inputs from earlier phases")} help={help("inputs")} wide>
              {(phase.inputs || []).map((inp: any, i: number) => (
                <div key={i} className="with-button">
                  <Combo mono value={inp.from} onChange={(v) => set("inputs", phase.inputs.map((x: any, j: number) => (j === i ? { ...x, from: v } : x)))} choices={fromChoices} placeholder="phase:slot/output/file" />
                  <span>→</span>
                  <Combo mono value={inp.to} onChange={(v) => set("inputs", phase.inputs.map((x: any, j: number) => (j === i ? { ...x, to: v } : x)))}
                    choices={[...(phase.slots || []), ...Object.entries<any>(palette?.slots || {}).filter(([, c]) => (phase.stage_slots || []).includes(c.stage_slot)).map(([id]) => id)].map((c: string) => ({ value: `${c}/input/data/`, description: tr("into the inputs of {0}", c) }))} placeholder="slot/input/..." />
                  <button className="icon" onClick={() => set("inputs", phase.inputs.filter((_: any, j: number) => j !== i))}>×</button>
                </div>
              ))}
              <button className="small" onClick={() => set("inputs", [...(phase.inputs || []), { from: fromChoices[0]?.value || "", to: "" }])}>{tr("+ Input")}</button>
            </Field>
          )}
        </div>
      )}
    </div>
  );
}

function SubForm({ name, sub, isTestdef, write, onRenamed }: { name: string; sub: any; isTestdef: boolean; write: (fn: (d: any) => void) => void; onRenamed: (n: string) => void }) {
  const { schemas } = useSession();
  const holder = (d: any) => (isTestdef ? d.pipeline.subpipelines : d.subpipelines);
  return (
    <div className="phase-form">
      <div className="form-title">
        <strong>{tr("Sub-pipeline")}</strong>
        <input className="inline-name" key={name} defaultValue={name} onBlur={(e) => {
          const to = slug(e.target.value);
          if (!to || to === name) return;
          write((d) => {
            const h = holder(d);
            const entries = Object.entries(h);
            for (const k of Object.keys(h)) delete h[k];
            for (const [k, v] of entries) h[k === name ? to : k] = v;
            const pl = isTestdef ? d.pipeline : d;
            for (const p of pl.phases || []) for (const s of [...(p.steps || []), ...(p.finally || [])]) if (s.uses === name) s.uses = to;
          });
          onRenamed(to);
        }} />
        <span className="spacer" />
        <button className="small danger" onClick={() => {
          if (!window.confirm(tr("Delete sub-pipeline {0}? Steps using it will be invalid.", name))) return;
          write((d) => delete holder(d)[name]);
        }}>{tr("Delete")}</button>
      </div>
      <Field label={tr("Parameters")} help={helpText(schemas.subpipelines, ["subpipelines", "_", "params"])}>
        <KeyValues value={sub.params} onChange={(v) => write((d) => {
          const s = holder(d)[name];
          if (Object.keys(v).length) s.params = v;
          else delete s.params;
        })} />
      </Field>
    </div>
  );
}

function PipelineSettings({ doc, pipeline, write, files }: { doc: Doc; pipeline: any; write: (fn: (d: any) => void) => void; files: any[] }) {
  const { schemas } = useSession();
  const help = (f: string) => helpText(schemas.testdef, ["pipeline", f]);
  const set = (k: string, v: any) => write((d) => {
    if (v === undefined || v === "" || (Array.isArray(v) && !v.length)) delete d.pipeline[k];
    else d.pipeline[k] = v;
  });
  return (
    <div className="pad">
      <h3>{tr("Pipeline")}</h3>
      <Field label={tr("Timeout")} help={help("timeout")}><Text value={pipeline.timeout} onChange={(v) => set("timeout", v)} placeholder="none" /></Field>
      <Field label={tr("Shared sub-pipelines")} help={help("include")}>
        <Tags value={pipeline.include} onChange={(v) => set("include", v)} choices={files.filter((f) => f.kind === "subpipelines").map((f) => ({ value: relPath(doc.path, f.path), description: f.path }))} />
      </Field>
      <Field label={tr("Lock")} help={help("reserve")}>
        <Choices value={pipeline.reserve} onChange={(v) => set("reserve", v ?? undefined)} allowNone={tr("per phase (default)")} choices={[{ value: "all", label: tr("everything at once"), description: tr("every phase's resources at activation") }]} />
      </Field>
      <Field label={tr("When a probed state is unexpected")} help={help("on_state_mismatch")}>
        <Choices value={pipeline.on_state_mismatch} onChange={(v) => set("on_state_mismatch", v ?? undefined)} allowNone={tr("warn (default)")} choices={[{ value: "fail", label: tr("fail the step") }]} />
      </Field>
      <Field label={tr("Expected baseline")} help={help("baseline")}><Text mono value={pipeline.baseline} onChange={(v) => set("baseline", v)} /></Field>
      <p className="muted">{trx("Phases ({0}) and sub-pipelines are edited in their own tabs above.", (pipeline.phases || []).length)}</p>
    </div>
  );
}

function Flattened({ testdef, config }: { testdef: string; config: string | null }) {
  const { sid, ctx } = useSession();
  const [flat, setFlat] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    post(`edit/sessions/${sid}/flatten`, { testdef, setup_config: config }).then(setFlat).catch((e) => setError(e.message));
  }, [sid, testdef, config]);
  if (error) return <pre className="error-box">{error}</pre>;
  if (!flat) return <p className="muted pad">{tr("Expanding…")}</p>;
  return (
    <div className="pad flattened">
      <p>
        {trx("Setup {0}. Binding against the lab (locks ignored): {1}", <code>{flat.setup}</code>, flat.binding ? <>{Object.entries<any>(flat.binding.stage_slots || {}).map(([l, c]) => <code key={"s" + l}><Named kind="stage_slot" name={l} />=<Named kind="stage" name={c} /> </code>)}
          {Object.entries<any>(flat.binding.slots || {}).map(([l, c]) => <code key={l}><Named kind="slot" name={l} />=<Named kind="component" name={c}>{hostLabel(ctx, c)}</Named> </code>)}</> : <span className="error-text">{tr("no binding")}</span>)}
      </p>
      {flat.problems.length > 0 && <ul className="warn-list">{flat.problems.map((p: string) => <li key={p}>{p}</li>)}</ul>}
      {(flat.key_problems || []).length > 0 && (
        <ul className="warn-list" title={tr("Keys that the commands of the steps read and that no dictionary nor run-time key defines: the step would fail on them")}>
          {flat.key_problems.map((p: string) => <li key={p}>{p}</li>)}
        </ul>
      )}
      {(flat.warnings || []).length > 0 && (
        <ul className="warn-list" title={tr("Warnings: the run is not stopped by them")}>
          {flat.warnings.map((p: string) => <li key={p}>{trx("warning: {0}", p)}</li>)}
        </ul>
      )}
      {flat.phases.map((ph: any) => (
        <Section key={ph.id} title={tr("phase {0}{1}: {2}", ph.id, ph.needs.length ? ` (after ${ph.needs.join(", ")})` : "", ph.slots.join(", "))}>
          <table className="grid compact">
            <thead><tr><th>{tr("Step")}</th><th>{tr("Needs")}</th><th>{tr("Action")}</th><th>{tr("On")}</th><th>{tr("Command, as it will run")}</th><th>{tr("From")}</th></tr></thead>
            <tbody>
              {ph.steps.flatMap((s: any) => s.targets.map((t: any, i: number) => (
                <tr key={s.id + i} className={s.part === "finally" ? "finally-row" : ""}>
                  {i === 0 && <td rowSpan={s.targets.length}><code>{s.part === "finally" ? "finally " : ""}{s.id}</code></td>}
                  {i === 0 && <td rowSpan={s.targets.length} className="small">{s.needs.join(", ")}</td>}
                  {i === 0 && <td rowSpan={s.targets.length}>{s.action}{s.do ? ` ${s.do}` : ""}</td>}
                  <td>{t.slot ? <><Named kind="slot" name={t.slot} />{t.concrete && <span className="muted small"> = <Named kind="component" name={t.concrete}>{hostLabel(ctx, t.concrete)}</Named></span>}</> : "-"}</td>
                  <td className="mono small">{t.command ? summary(t.command) : s.action !== "do" ? summary(s.step) : ""}
                    {t.params && <div className="muted">{Object.entries<any>(t.params).map(([k, v]) => `params.${k}=${v === null || v === undefined ? "(none)" : typeof v === "string" ? v : JSON.stringify(v)}`).join(" · ")}</div>}</td>
                  <td className="muted small">{t.source || ""}</td>
                </tr>
              )))}
            </tbody>
          </table>
        </Section>
      ))}
      <button className="small" onClick={() => attempt(() => post(`edit/sessions/${sid}/flatten`, { testdef, setup_config: config }).then(setFlat))}>{tr("Refresh")}</button>
    </div>
  );
}
