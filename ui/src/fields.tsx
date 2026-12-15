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

// Form controls of the Editor. Each field carries its help: it shows in the help panel when the field is
// focused or hovered, and its choices come with a description (component types with their commands,
// roles with the components that have them...).
import { createContext, CSSProperties, KeyboardEvent as ReactKeyboardEvent, ReactNode, RefObject, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { barToggle, classes, idInput, idProblem, Markdown, notify } from "./util";
import { KindIcon, kindName, KINDS, nameClass, type Kind } from "./kinds";
import { tr, trx } from "./i18n";
import { ShellCode } from "./shell";

// ── help panel ──────────────────────────────────────────────────────────

export interface HelpTopic {
  title: string;
  text?: string;
  extra?: ReactNode;
}

const HelpContext = createContext<(topic: HelpTopic | null) => void>(() => {});

export function HelpProvider({ children, panel }: { children: (topic: HelpTopic | null) => ReactNode; panel?: boolean }) {
  const [topic, setTopic] = useState<HelpTopic | null>(null);
  return <HelpContext.Provider value={setTopic}>{children(panel === false ? null : topic)}</HelpContext.Provider>;
}

export function useHelp() {
  return useContext(HelpContext);
}

export function HelpPanel({ topic, fallback }: { topic: HelpTopic | null; fallback?: ReactNode }) {
  return (
    <aside className="help-panel">
      {topic ? (
        <>
          <h4>{topic.title}</h4>
          <Markdown text={topic.text} />
          {topic.extra}
        </>
      ) : (
        fallback || <p className="muted">{tr("Point at a field to see what it does.")}</p>
      )}
    </aside>
  );
}

/** A "?" giving its help in the help panel (on hover, focus or click), for a control outside a Field. */
export function HelpIcon({ title, text }: { title: string; text: string }) {
  const setHelp = useHelp();
  const show = () => setHelp({ title, text });
  return (
    <span className="q" role="button" tabIndex={0} title={tr("{0}: see the help panel", title)} onMouseEnter={show} onFocus={show} onClick={show}>
      ?
    </span>
  );
}

// ── schema help lookup ─────────────────────────────────────────────────

/** The schema node describing the data at path (keys and list indexes), following properties,
 * additionalProperties and items. */
export function schemaAt(schema: any, path: (string | number)[]): any {
  let node = schema;
  for (const key of path) {
    if (!node) return null;
    if (typeof key === "number" || /^\d+$/.test(String(key))) node = node.items ?? null;
    else node = node.properties?.[key] ?? (typeof node.additionalProperties === "object" ? node.additionalProperties : null);
  }
  return node;
}

/** A help text starting with the name of the key it is about in the YAML file, when it has one. */
export function withKey(key: string | undefined, text: string | undefined): string | undefined {
  return text && key ? tr("Key `{0}`\n\n{1}", key, text) : text;
}

/** The help of the data at path, from its schema, starting with the name of its key (the last one of the path,
 * unless it stands for any key or a list item). */
export function helpText(schema: any, path: (string | number)[]): string | undefined {
  const node = schemaAt(schema, path);
  const last = path[path.length - 1];
  const key = typeof last === "string" && last !== "_" && !/^\d+$/.test(last) ? last : undefined;
  return withKey(key, node?.markdownDescription || node?.description);
}

// ── keys: typing {{ in a field whose value is rendered with keys ───────────

export interface KeyItem {
  key: string;
  value?: string;      // its value, when known (datapack keys)
  help?: string;       // what it is (run-time keys)
  origin?: string;     // the file it comes from
}

const KeysContext = createContext<KeyItem[] | null>(null);

/** The keys available where the fields below it are rendered (run-time keys, a test's datapack keys). */
export function KeysProvider({ keys, children }: { keys: KeyItem[]; children: ReactNode }) {
  return <KeysContext.Provider value={keys}>{children}</KeysContext.Provider>;
}

type Editable = HTMLInputElement | HTMLTextAreaElement;

/** For a field rendered with keys: typing `{{` opens a list of the keys of the context with a quick
 * search; picking one writes `{{ key }}` where `{{` was typed. */
function useKeyPicker(enabled: boolean | undefined, onChange: (v: string) => void) {
  const keys = useContext(KeysContext);
  const [at, setAt] = useState<{ el: Editable; pos: number } | null>(null);
  const on = !!enabled && !!keys;
  const watch = (el: Editable) => {
    if (!on) return;
    const pos = el.selectionStart ?? el.value.length;
    if (el.value.slice(Math.max(0, pos - 2), pos) === "{{") setAt({ el, pos });
  };
  const insert = (key: string) => {
    if (!at) return;
    const { el, pos } = at;
    const before = el.value.slice(0, pos - 2), after = el.value.slice(pos).replace(/^\s*}}/, "");
    const text = `{{ ${key} }}`;
    onChange(before + text + after);
    setAt(null);
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(before.length + text.length, before.length + text.length);
    });
  };
  const close = () => {
    const el = at?.el;
    setAt(null);
    requestAnimationFrame(() => el?.focus());
  };
  const picker = on && at ? <KeyPicker keys={keys!} onPick={insert} onClose={close} /> : null;
  return { watch, picker, open: !!at, hint: on ? tr("Type {{ to insert a key.") : undefined };
}

function KeyPicker({ keys, onPick, onClose }: { keys: KeyItem[]; onPick: (key: string) => void; onClose: () => void }) {
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const shown = useMemo(() => {
    const words = q.toLowerCase().split(/\s+/).filter(Boolean);
    const found = keys.filter((k) => words.every((w) => `${k.key} ${k.value ?? ""} ${k.help ?? ""}`.toLowerCase().includes(w))).slice(0, 80);
    // a key the editor does not know (from a dictionary not chosen yet, a plugin...) can still be written
    const typed = q.trim();
    return typed && !keys.some((k) => k.key === typed) ? [...found, { key: typed, typed: true }] : found;
  }, [keys, q]) as (KeyItem & { typed?: boolean })[];
  useEffect(() => {
    const away = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && onClose();
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [onClose]);
  useEffect(() => {
    box.current?.querySelector(".key-item.active")?.scrollIntoView({ block: "nearest" });
  }, [active]);
  return (
    <div className="key-picker" ref={box} role="dialog" aria-label={tr("Insert a key")}>
      <input className="key-search" autoFocus placeholder={tr("search keys…")} value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setActive(0);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") setActive((a) => Math.min(a + 1, shown.length - 1)), e.preventDefault();
          else if (e.key === "ArrowUp") setActive((a) => Math.max(a - 1, 0)), e.preventDefault();
          else if (e.key === "Enter") {
            e.preventDefault();
            if (shown[active]) onPick(shown[active].key);
          } else if (e.key === "Escape") e.preventDefault(), onClose();
        }} />
      <div className="key-list">
        {shown.length === 0 && <div className="muted small pad-s">{tr("Type a key name; the list narrows as you type.")}</div>}
        {shown.map((k, i) => (
          <div key={(k.typed ? "typed:" : "") + k.key} className={classes("key-item", i === active && "active", k.typed && "typed")}
            onMouseEnter={() => setActive(i)}
            onMouseDown={(e) => {
              e.preventDefault();
              onPick(k.key);
            }}>
            <code>{k.key}</code>
            {k.typed && <span className="key-help">{tr("not a known key: insert it as typed")}</span>}
            {k.value !== undefined && <span className="key-value" title={k.value}>{k.value}</span>}
            {k.help && <span className="key-help">{k.help}</span>}
            {k.origin && <span className="key-origin">{k.origin}</span>}
          </div>
        ))}
      </div>
    </div>
  );
}

// ── fields ──────────────────────────────────────────────────────────────

export function Field({
  label, help: text, children, error, hint, wide, name, field,
}: { label: string; help?: string; children: ReactNode; error?: string | null; hint?: ReactNode; wide?: boolean; name?: string;
  field?: string;   // the variable it edits: a KeyValues next to it sends that name here (focusField)
}) {
  const setHelp = useHelp();
  const help = withKey(name, text);           // name: its key in the YAML file, for a help not read from a schema
  const show = () => help && setHelp({ title: label, text: help });
  return (
    <div className={classes("field", wide && "wide", error && "has-error")} data-field={field} onFocusCapture={show} onMouseEnter={show}>
      <label>
        {label}
        {help && (
          <span className="q" title={help.replace(/[`*]/g, "").replace(/^(Key) (\S+)\n\n/, "$1 $2: ")}>
            ?
          </span>
        )}
      </label>
      <div className="control">
        {children}
        {hint && <div className="hint">{hint}</div>}
        {error && <div className="error-text">{error}</div>}
      </div>
    </div>
  );
}

/** An id field: what is typed is kept as typed (in id characters), and handed to onChange when the
 * field is left or on Enter, if it is a valid id (not empty, not taken). Applying it at each letter
 * would rename what the form is keyed by, and the field would lose the focus. While invalid, the field
 * shows red; when left invalid, it goes back to the last valid id. */
export function IdText({ value, onChange, taken = [], placeholder, className }: {
  value?: string | null; onChange: (id: string) => void; taken?: string[]; placeholder?: string; className?: string;
}) {
  const [draft, setDraft] = useState(value || "");
  useEffect(() => setDraft(value || ""), [value]);
  const others = taken.filter((t) => t !== value);
  const problem = idProblem(draft, others);
  return (
    <input className={classes("mono", className, problem && "invalid")} value={draft} placeholder={placeholder}
      title={problem ? tr("not a valid id: {0}", problem) : undefined}
      onChange={(e) => {
        const v = idInput(e.target.value);
        setDraft(v);
      }}
      onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
      onBlur={() => {
        if (!idProblem(draft, others) && draft !== value) onChange(draft);
        else setDraft(value || "");
      }} />
  );
}

/** A field that looks like a one-line input and grows with its text: a textarea of one row whose height follows
 * its contents. lines: Enter (or a paste) writes a new line, for expressions written over several lines (jq);
 * otherwise a long value only wraps, its line breaks dropped (a URL). */
export function GrowText({ value, onChange, lines, className, placeholder, disabled, invalid, onBlur, onKeyDown, title }: {
  value: string; onChange: (v: string, el: HTMLTextAreaElement) => void; lines?: boolean; className?: string;
  placeholder?: string; disabled?: boolean; invalid?: boolean; onBlur?: () => void; title?: string;
  onKeyDown?: (e: ReactKeyboardEvent<HTMLTextAreaElement>) => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const fit = () => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    const border = el.offsetHeight - el.clientHeight;
    el.style.height = `${el.scrollHeight + border}px`;
  };
  useLayoutEffect(fit, [value]);
  useEffect(() => {          // the width changes the wrapping: a resized panel or window
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    let width = el.clientWidth;
    const observer = new ResizeObserver(() => { if (el.clientWidth !== width) { width = el.clientWidth; fit(); } });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return (
    <textarea ref={ref} rows={1} className={classes("grow-text", className, invalid && "invalid")} value={value}
      placeholder={placeholder} disabled={disabled} title={title} onBlur={onBlur} spellCheck={false}
      onKeyDown={(e) => {
        if (!lines && e.key === "Enter") { e.preventDefault(); e.currentTarget.blur(); }
        onKeyDown?.(e);
      }}
      onChange={(e) => onChange(lines ? e.target.value : e.target.value.replace(/\s*[\r\n]+\s*/g, ""), e.target)} />
  );
}

export function Text({
  value, onChange, placeholder, mono, multiline, grow, disabled, onBlur, keys, invalid, shell,
}: {
  value?: string | number | null; onChange: (v: string) => void; placeholder?: string; mono?: boolean;
  multiline?: boolean; disabled?: boolean; onBlur?: () => void; invalid?: boolean;
  // one line that grows with its text: "lines" takes new lines (a jq expression), "wrap" only wraps a long value
  grow?: "lines" | "wrap";
  keys?: boolean;      // the value is rendered with keys: typing {{ proposes them
  shell?: boolean;     // a shell command (multiline): drawn with shell syntax colors, growing with its lines
}) {
  const v = value === null || value === undefined ? "" : String(value);
  const picker = useKeyPicker(keys, onChange);
  const change = (e: { target: Editable }) => {
    onChange(e.target.value);
    picker.watch(e.target);
  };
  return (
    <div className={classes("text-field", picker.picker && "picking")} title={picker.hint}>
      {multiline && shell ? (
        // the colored text under a transparent textarea: both in one grid cell, the text sets the height
        <div className={classes("shell-field", disabled && "disabled")}>
          <pre className="shell-back mono" aria-hidden><ShellCode text={v} />{"\n"}</pre>
          <textarea className="shell-front mono" value={v} placeholder={placeholder} disabled={disabled} rows={1}
            spellCheck={false} autoCapitalize="off" autoCorrect="off" onChange={change} onBlur={onBlur} />
        </div>
      ) : multiline ? (
        <textarea className={classes(mono && "mono")} value={v} placeholder={placeholder} disabled={disabled}
          rows={Math.min(8, Math.max(2, v.split("\n").length))} onChange={change} onBlur={onBlur} />
      ) : grow ? (
        <GrowText className={classes(mono && "mono")} invalid={invalid} value={v} placeholder={placeholder} disabled={disabled}
          lines={grow === "lines"} onChange={(x, el) => { onChange(x); picker.watch(el); }} onBlur={onBlur} />
      ) : (
        <input className={classes(mono && "mono", invalid && "invalid")} value={v} placeholder={placeholder} disabled={disabled}
          onChange={change} onBlur={onBlur} />
      )}
      {picker.picker}
    </div>
  );
}

export function Toggle({ value, onChange, label }: { value?: boolean | null; onChange: (v: boolean) => void; label?: string }) {
  return (
    <label className="toggle">
      <input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

export interface Choice {
  value: string;
  label?: string;
  description?: string;
  group?: string;
  kind?: Kind;          // what the value names (role, slot...): its glyph before it, its kind on the right
}

/** What a choice falls back to when none is set: the value it inherits (or its default), and where it comes from. */
export interface Inherit {
  value: string;
  from: string;        // shown on the card: "inherited from stage rack1", "default"…
}

/** Radio-like choice with a description per option, for small fixed sets (lock mode, method).
 * With `inherit`, no value means the inherited one: its own card shows selected, marked as inherited (dashed
 * border, a tag saying where it comes from), and a link goes back to inheriting once another value is set. */
export function Choices({ value, onChange, choices, allowNone, inherit, folded }: {
  value?: string | null; onChange: (v: string | null) => void; choices: Choice[]; allowNone?: string; inherit?: Inherit;
  /** shown folded at first: the card picked alone, a click on it (or "change…") unfolds the others; picking folds */
  folded?: boolean;
}) {
  const [open, setOpen] = useState(!folded);
  // an inherited value the choices do not list (a plugin transport gone…) still shows, as its own card
  const all = inherit && !choices.some((c) => c.value === inherit.value) ? [{ value: inherit.value }, ...choices] : choices;
  const inheriting = !!inherit && !value;
  const pickedCard = all.find((c) => c.value === value || (inheriting && c.value === inherit!.value));
  if (!open && (pickedCard || (allowNone && !inherit && !value))) {
    return (
      <div className="choices-field folded">
        <div className={classes("choices", pickedCard?.description && "described")}>
          <button type="button" className="choice selected" onClick={() => setOpen(true)} title={tr("Change it")}>
            <strong>{pickedCard ? pickedCard.label || pickedCard.value : allowNone}</strong>
            {pickedCard?.description && <span><Markdown text={pickedCard.description} /></span>}
          </button>
        </div>
        <button type="button" className="link small choices-unfold" onClick={() => setOpen(true)}>{tr("change…")}</button>
      </div>
    );
  }
  const pick = (v: string | null) => {
    onChange(v);
    if (folded) setOpen(false);
  };
  return (
    <div className="choices-field">
      <div className={classes("choices", all.some((c) => c.description) && "described")}>
        {allowNone && !inherit && (
          <button type="button" className={classes("choice", !value && "selected")} onClick={() => pick(null)}>
            <strong>{allowNone}</strong>
          </button>
        )}
        {all.map((c) => {
          const inherited = inheriting && c.value === inherit!.value;
          return (
            <button type="button" key={c.value} className={classes("choice", (value === c.value || inherited) && "selected", inherited && "inherited")}
              onClick={() => pick(c.value)} title={inherited ? tr("{0}: click to set it here", inherit!.from) : c.description}>
              <strong>{c.label || c.value}{inherited && <em className="inherited-tag">{inherit!.from}</em>}</strong>
              {c.description && <span><Markdown text={c.description} /></span>}
            </button>
          );
        })}
      </div>
      {inherit && value && (
        <button type="button" className="link small inherit-reset" onClick={() => onChange(null)}>
          {trx("↺ back to {0} ({1})", inherit.from.startsWith("default") ? tr("the default") : "inheriting", inherit.value)}
        </button>
      )}
    </div>
  );
}

/** Where a drop-down list fits next to its input: fixed on the screen (no scrolling panel clips it), below the
 * input, or above it when there is more room there, as tall as the room allows. Follows scrolls and resizes. */
export function useDropPlacement(anchor: RefObject<HTMLElement | null>, open: boolean, minWidth = 300): CSSProperties | undefined {
  const [style, setStyle] = useState<CSSProperties>();
  useLayoutEffect(() => {
    if (!open) return;
    const update = () => {
      const r = anchor.current?.getBoundingClientRect();
      if (!r) return;
      const below = window.innerHeight - r.bottom - 12;
      const above = r.top - 12;
      const up = below < 260 && above > below;
      const width = Math.min(Math.max(r.width, minWidth), window.innerWidth - 16);
      setStyle({
        position: "fixed", left: Math.max(8, Math.min(r.left, window.innerWidth - width - 8)), right: "auto", width,
        maxHeight: Math.max(140, Math.min(440, up ? above : below)), margin: 0,
        ...(up ? { top: "auto", bottom: window.innerHeight - r.top + 2 } : { top: r.bottom + 2, bottom: "auto" }),
      });
    };
    update();
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    return () => {
      window.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
    };
  }, [open, anchor, minWidth]);
  return open ? style : undefined;
}

/** A text input with suggestions: each suggestion shows its description, free text stays possible
 * (strict: only the choices). */
export function Combo({
  value, onChange, choices, placeholder, strict, mono, onPick, autoFocus, keys, kind, quiet,
}: {
  value?: string | null; onChange: (v: string) => void; choices: Choice[]; placeholder?: string; strict?: boolean;
  mono?: boolean; onPick?: (v: string) => void; autoFocus?: boolean;
  keys?: boolean;      // the value is rendered with keys: typing {{ proposes them
  kind?: Kind;         // what the value names (role, slot class...): its glyph in the field (else that of the picked choice)
  quiet?: boolean;     // no description of the picked choice under the field (the descriptions stay in the list)
}) {
  const picker = useKeyPicker(keys, onChange);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [typed, setTyped] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const v = value ?? "";
  const shown = useMemo(() => {
    const q = typed ? v.toLowerCase() : "";
    return choices.filter((c) => !q || c.value.toLowerCase().includes(q) || (c.label || "").toLowerCase().includes(q)
      || (c.group || "").toLowerCase().includes(q)).slice(0, 60);
  }, [choices, v, typed]);
  useEffect(() => {
    const close = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  const pick = (c: Choice) => {
    onChange(c.value);
    onPick?.(c.value);
    setOpen(false);
    setTyped(false);
  };
  const known = choices.find((c) => c.value === v);
  const mixed = new Set(shown.map((c) => c.kind)).size > 1;    // the kinds spelled out only when the list mixes them
  const shownKind = kind || known?.kind;
  const listOpen = open && !picker.open && shown.length > 0;
  const placement = useDropPlacement(input, listOpen);
  return (
    <div className={classes("combo", shownKind && "with-kind")} ref={box}>
      {shownKind && <KindIcon kind={shownKind} title={v ? kindName(shownKind, v) : KINDS[shownKind].label} />}
      <input ref={input} className={classes(mono && "mono", nameClass(shownKind), strict && v && !known && "invalid")} value={v} placeholder={placeholder}
        autoFocus={autoFocus}
        onFocus={() => {
          setOpen(true);
          setTyped(false);
        }}
        onChange={(e) => {
          onChange(e.target.value);
          setTyped(true);
          setOpen(true);
          setActive(0);
          picker.watch(e.target);
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") setActive((a) => Math.min(a + 1, shown.length - 1)), setOpen(true), e.preventDefault();
          else if (e.key === "ArrowUp") setActive((a) => Math.max(a - 1, 0)), e.preventDefault();
          else if (e.key === "Enter" && open && shown[active]) pick(shown[active]), e.preventDefault();
          else if (e.key === "Escape") setOpen(false);
        }} />
      {known?.description && !open && !quiet && <div className="combo-desc"><Markdown text={known.description} /></div>}
      {picker.picker}
      {listOpen && (
        <div className="combo-list" style={placement}>
          {shown.map((c, i) => (
            <div key={c.value} className={classes("combo-item", i === active && "active", c.value === v && "current")}
              onMouseDown={(e) => {
                e.preventDefault();
                pick(c);
              }} onMouseEnter={() => setActive(i)}>
              <div className="combo-value">
                {c.kind && <KindIcon kind={c.kind} />}<span className={nameClass(c.kind) || undefined}>{c.label || c.value}</span>
                {c.group ? <span className="combo-group">{c.group}</span> : mixed && c.kind && <span className="combo-kind">{KINDS[c.kind].label}</span>}
              </div>
              {c.description && <div className="combo-item-desc"><Markdown text={c.description} /></div>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** A list of short strings (needs, stages, components...) as removable tags, with suggestions. */
export function Tags({ value, onChange, choices, placeholder, keys, onOpen, openTitle, kind }: {
  value?: string[] | null; onChange: (v: string[]) => void; choices?: Choice[]; placeholder?: string;
  kind?: Kind;         // what the items name (slots, roles...): their glyph, and that of the suggestions
  keys?: boolean;      // the items are rendered with keys: typing {{ proposes them
  onOpen?: (item: string) => void; openTitle?: string;   // an item is a link (a file to look at)
}) {
  const list = value || [];
  const [draft, setDraft] = useState("");
  const remaining = (choices || []).filter((c) => !list.includes(c.value)).map((c) => (kind && !c.kind ? { ...c, kind } : c));
  const add = (v: string) => {
    const t = v.trim();
    if (t && !list.includes(t)) onChange([...list, t]);
    setDraft("");
  };
  return (
    <div className="tags">
      {list.map((t) => (
        <span key={t} className={classes("tag", nameClass(kind))} title={kind ? kindName(kind, t) : undefined}>
          {kind && <KindIcon kind={kind} />}
          {onOpen ? <button type="button" className="tag-open" onClick={() => onOpen(t)} title={openTitle}>{t}</button> : t}
          <button type="button" onClick={() => onChange(list.filter((x) => x !== t))} title={tr("Remove")}>×</button>
        </span>
      ))}
      <div className="tag-input">
        <Combo value={draft} onChange={setDraft} choices={remaining} placeholder={placeholder || "add…"} onPick={add} keys={keys} />
        {draft && <button type="button" className="small" onClick={() => add(draft)}>{tr("add")}</button>}
      </div>
    </div>
  );
}

/** Variables as a key/value table; known keys are proposed with their help; values are YAML scalars.
 *  `nested`: a variable holding keys of its own shows one row per key, named by its dotted path (`custom_grp.keyA`),
 *  and a dotted name typed in the table writes nested keys. `tsq_` variables are kept whole.
 *  `keys`: the values are rendered with keys, typing {{ in one proposes them. */
/** Brings the user to the dedicated input of a variable (an element with data-field="<key>", the nearest one around
 * `from`): scrolled to, its first control focused, briefly highlighted. False when none is shown. */
export function focusField(key: string, from: HTMLElement | null): boolean {
  let el: HTMLElement | null = null;
  for (let at = from?.parentElement; at && !el; at = at.parentElement) el = at.querySelector<HTMLElement>(`[data-field="${CSS.escape(key)}"]`);
  if (!el) return false;
  const target = el;
  target.scrollIntoView({ block: "center", behavior: "smooth" });
  target.querySelector<HTMLElement>("input, textarea, select, button, [tabindex]")?.focus({ preventScroll: true });
  target.classList.add("field-flash");
  setTimeout(() => target.classList.remove("field-flash"), 1600);
  return true;
}

export function KeyValues({ value, onChange, known, exclude, valueChoices, nested, keys, grow, placeholder, keyPlaceholder }: {
  value?: Record<string, any> | null; onChange: (v: Record<string, any>) => void; known?: Choice[]; exclude?: string[];
  valueChoices?: (key: string) => Choice[] | undefined; nested?: boolean; keys?: boolean;
  grow?: "lines" | "wrap";   // the values grow with their text (Text's grow); "lines": kept as written (jq), not as scalars
  placeholder?: string;      // of the values
  keyPlaceholder?: string;   // of a new key
}) {
  const data = value || {};
  const entries = keyRows(data, nested).filter(([path]) => !(exclude || []).includes(path[0]));
  const [newKey, setNewKey] = useState("");
  const setHelp = useHelp();
  const box = useRef<HTMLDivElement>(null);
  // a name with its own input (exclude): go there instead, else say where
  const ownField = (key: string) => {
    if (!focusField(key, box.current)) notifyKey(tr("'{0}' has its own field, not shown here: it does not apply as this item is set now", key));
  };
  const pathOf = (name: string): string[] | null => {
    const parts = nested && !name.startsWith("tsq_") ? name.split(".") : [name];
    return parts.every(Boolean) ? parts : null;
  };
  const set = (path: string[], v: any) => onChange(setKey(data, path, v));
  const add = (name: string) => {
    const path = pathOf(name.trim());
    if (!path) return notifyKey(tr("'{0}' is not a variable name", name));
    if ((exclude || []).includes(path[0])) {
      setNewKey("");
      return ownField(path[0]);
    }
    if (!canHold(data, path)) return notifyKey(tr("'{0}': {1} already holds a value", name, path.slice(0, -1).join(".") || name));
    set(path, "");
    setNewKey("");
  };
  const rename = (from: string[], text: string, input: HTMLInputElement) => {
    const to = pathOf(text);
    if (!to || to.join(".") === from.join(".")) {
      input.value = from.join(".");
      return;
    }
    if ((exclude || []).includes(to[0])) {
      input.value = from.join(".");
      return ownField(to[0]);
    }
    const without = removeKey(data, from);
    if (!canHold(without, to)) {
      input.value = from.join(".");
      return notifyKey(tr("'{0}': {1} already holds a value", text, to.slice(0, -1).join(".") || text));
    }
    onChange(sameParent(from, to) ? renameKey(data, from, to[to.length - 1]) : setKey(without, to, getKey(data, from)));
  };
  return (
    <div className="kv" ref={box}>
      {entries.map(([path, v]) => {
        const k = path.join(".");
        const info = known?.find((c) => c.value === k);
        return (
          <div key={k} className="kv-row" onMouseEnter={() => info?.description && setHelp({ title: k, text: info.description })}>
            <input className="mono kv-key" defaultValue={k} onBlur={(e) => rename(path, e.target.value.trim(), e.target)} />
            {typeof v === "object" && v !== null ? (
              <span className="muted mono kv-value">{JSON.stringify(v)}</span>
            ) : valueChoices?.(k) ? (
              <div className="kv-value"><Combo value={v === null ? "" : String(v)} onChange={(x) => set(path, scalar(x))} choices={valueChoices(k)!} mono /></div>
            ) : keys ? (
              <div className="kv-value"><Text keys mono value={v === null ? "" : String(v)} onChange={(x) => set(path, scalar(x))} /></div>
            ) : grow ? (
              <GrowText className="mono kv-value" lines={grow === "lines"} value={v === null ? "" : String(v)} placeholder={placeholder}
                onChange={(x) => set(path, grow === "lines" ? x : scalar(x))} />
            ) : (
              <input className="mono kv-value" value={v === null ? "" : String(v)} onChange={(e) => set(path, scalar(e.target.value))} />
            )}
            <button type="button" className="icon" onClick={() => onChange(removeKey(data, path))} title={tr("Remove")}>×</button>
          </div>
        );
      })}
      <div className="kv-row">
        <div className="kv-key">
          <Combo value={newKey} onChange={setNewKey} choices={(known || []).filter((c) => !(c.value in data) && !(exclude || []).includes(c.value))}
            placeholder={keyPlaceholder || (nested ? tr("new variable, group.key…") : tr("new variable…"))} mono onPick={add} />
        </div>
        {newKey && <button type="button" className="small" onClick={() => add(newKey)}>{tr("add")}</button>}
      </div>
    </div>
  );
}

function notifyKey(text: string) {
  notify(text, "error");
}

const isGroup = (v: any) => typeof v === "object" && v !== null && !Array.isArray(v);

/** The rows of a variable table: each variable, or with `nested` each key of a variable holding keys, by path. */
export function keyRows(data: Record<string, any>, nested?: boolean, prefix: string[] = []): [string[], any][] {
  return Object.entries(data).flatMap(([k, v]): [string[], any][] =>
    nested && isGroup(v) && Object.keys(v).length && !(prefix.length === 0 && k.startsWith("tsq_"))
      ? keyRows(v, nested, [...prefix, k]) : [[[...prefix, k], v]]);
}

function getKey(data: any, path: string[]): any {
  return path.reduce((node, k) => (isGroup(node) ? node[k] : undefined), data);
}

/** True if path can be written: no key on its way holds a value, and it is not itself a group of keys. */
function canHold(data: any, path: string[]): boolean {
  let node = data;
  for (const k of path.slice(0, -1)) {
    if (!(k in node)) return true;
    if (!isGroup(node[k])) return false;
    node = node[k];
  }
  const last = node[path[path.length - 1]];
  return !(isGroup(last) && Object.keys(last).length);
}

/** A copy of data with the key at path set (the groups on its way created, the key keeping its place). */
export function setKey(data: Record<string, any>, path: string[], v: any): Record<string, any> {
  const [k, ...rest] = path;
  return { ...data, [k]: rest.length ? setKey(isGroup(data[k]) ? data[k] : {}, rest, v) : v };
}

/** A copy of data without the key at path, a group left empty removed with it. */
export function removeKey(data: Record<string, any>, path: string[]): Record<string, any> {
  const [k, ...rest] = path;
  const copy = { ...data };
  if (!rest.length || !isGroup(copy[k])) {
    if (!rest.length) delete copy[k];
    return copy;
  }
  const sub = removeKey(copy[k], rest);
  if (Object.keys(sub).length) copy[k] = sub;
  else delete copy[k];
  return copy;
}

function sameParent(a: string[], b: string[]): boolean {
  return a.length === b.length && a.slice(0, -1).every((k, i) => k === b[i]);
}

/** A copy of data with the key at path renamed, in its place among its siblings. */
function renameKey(data: Record<string, any>, path: string[], to: string): Record<string, any> {
  const [k, ...rest] = path;
  if (rest.length) return { ...data, [k]: renameKey(data[k], rest, to) };
  const copy: Record<string, any> = {};
  for (const [key, v] of Object.entries(data)) if (key !== to || key === k) copy[key === k ? to : key] = v;
  return copy;
}

/** A YAML scalar typed in a form: numbers and booleans as such, the rest as text. */
export function scalar(text: string): any {
  if (/^-?\d+$/.test(text) && text.length < 16) return Number(text);
  if (/^-?\d+\.\d+$/.test(text)) return Number(text);
  if (text === "true") return true;
  if (text === "false") return false;
  return text;
}

export function Section({ title, children, actions, help, collapsed }: {
  title: ReactNode; children: ReactNode; actions?: ReactNode; help?: string; collapsed?: boolean;
}) {
  const [open, setOpen] = useState(!collapsed);
  const setHelp = useHelp();
  return (
    <section className="form-section">
      <header className="bar-toggle" onClick={barToggle(() => setOpen(!open))} onMouseEnter={() => help && setHelp({ title: typeof title === "string" ? title : "", text: help })}>
        <button type="button" className="fold" onClick={() => setOpen(!open)}>{open ? "▾" : "▸"}</button>
        <h3>{title}</h3>
        <div className="actions">{actions}</div>
      </header>
      {open && <div className="form-body">{children}</div>}
    </section>
  );
}

/** Modal dialog. */
export function Dialog({ title, children, onClose, footer, wide, className }: {
  title: string; children: ReactNode; onClose: () => void; footer?: ReactNode; wide?: boolean;
  /** a class of its own, for a dialog sized by its content */
  className?: string;
}) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [onClose]);
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={classes("dialog", wide && "wide", className)} role="dialog" aria-label={title}>
        <header>
          <h3>{title}</h3>
          <button type="button" className="icon" onClick={onClose} title={tr("Close")}>×</button>
        </header>
        <div className="dialog-body">{children}</div>
        {footer && <footer>{footer}</footer>}
      </div>
    </div>
  );
}
