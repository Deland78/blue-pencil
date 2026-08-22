/**
 * Block[] <-> TipTap JSON conversion (Phase 1, Task 5).
 *
 * The manuscript is stored as a flat list of blocks (paragraphs/headings) on
 * the backend, but edited as a TipTap/ProseMirror document. This module owns
 * the lossless translation between the two, plus the two custom node
 * extensions the editor (Task 7) must reuse so conversion and editing agree on
 * attribute names.
 *
 * Contract: paragraph/heading structure, text, `origin`, `id`, and heading
 * `level` all survive blocks -> doc -> blocks. A node with no `blockId`
 * attribute (freshly typed in the editor) gets an id generated *only at
 * conversion time*; an existing id is never regenerated — Phase-2 comment
 * anchors bind to stable ids.
 */
import Paragraph from '@tiptap/extension-paragraph';
import Heading from '@tiptap/extension-heading';
import Document from '@tiptap/extension-document';
import Text from '@tiptap/extension-text';
import { UndoRedo, Placeholder } from '@tiptap/extensions';
import { Extension } from '@tiptap/core';
import type { AnyExtension, JSONContent } from '@tiptap/core';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { Fragment, Slice } from '@tiptap/pm/model';

export type BlockType = 'paragraph' | 'heading';
/**
 * Who owns a block's text. `writer` is the human; the AI has two flavours:
 * `ai_draft` (drafted from scratch) and `ai_edit` (an accepted edit to existing
 * text). The legacy Phase-1 value was a single `"ai"` — three backend read
 * paths (GET manuscript, GET version, diff) can still serve it until the Task-9
 * migration, so `normalizeOrigin` maps it (and any unknown value) to `ai_draft`
 * on ingest so nothing ever renders untinted.
 */
export type Origin = 'writer' | 'ai_draft' | 'ai_edit';

const VALID_ORIGINS: ReadonlySet<string> = new Set<Origin>(['writer', 'ai_draft', 'ai_edit']);

/**
 * Coerce any server-supplied origin to a known `Origin`. Valid values pass
 * through untouched; the legacy `"ai"` and anything unknown/missing collapse to
 * `ai_draft` (the safe "AI wrote this" treatment). This is the INGEST rule —
 * applied when server data enters the editor (`blocksToTiptapDoc`) and when an
 * editor node carries a not-yet-valid value out (`tiptapDocToBlocks`). It is
 * deliberately NOT the extension attr default: a freshly typed node with no
 * origin is the writer's, so the node schema defaults to `writer` (below) and
 * `tiptapDocToBlocks` treats a genuinely missing attr as `writer`, not AI.
 */
export function normalizeOrigin(value: unknown): Origin {
  return typeof value === 'string' && VALID_ORIGINS.has(value) ? (value as Origin) : 'ai_draft';
}

export interface Block {
  id: string;
  type: BlockType;
  origin: Origin;
  text: string;
  level?: 1 | 2 | 3;
}

/**
 * Custom node attributes shared by the conversion functions and the editor.
 * Kept in one place so the two never drift.
 */
const originAttribute = {
  origin: {
    // New typed nodes are the writer's — the schema default stays 'writer'.
    default: 'writer' as Origin,
    // Parsing HTML (cross-surface paste) normalizes a present value so legacy
    // data-origin="ai" becomes ai_draft; a genuinely absent attr stays writer.
    parseHTML: (element: HTMLElement): Origin => {
      const raw = element.getAttribute('data-origin');
      return raw ? normalizeOrigin(raw) : 'writer';
    },
    renderHTML: (attributes: Record<string, unknown>) => ({
      'data-origin': (attributes.origin as Origin) ?? 'writer',
    }),
  },
  blockId: {
    default: null as string | null,
    parseHTML: (element: HTMLElement): string | null =>
      element.getAttribute('data-block-id'),
    renderHTML: (attributes: Record<string, unknown>) =>
      attributes.blockId ? { 'data-block-id': attributes.blockId as string } : {},
  },
};

/** StarterKit Paragraph, extended with `origin` + `blockId` attributes. */
export const paragraphWithOrigin = Paragraph.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      ...originAttribute,
    };
  },
});

/** StarterKit Heading, extended with `origin` + `blockId` attributes. */
export const headingWithOrigin = Heading.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      ...originAttribute,
    };
  },
});

/**
 * Concept-node attribute set (GW3.3 §5.3). Same `origin` spec as the manuscript
 * (reused by reference so the two never drift), but the identity attribute
 * renders BOTH `data-block-id` AND `data-pid` (same value), and a constant
 * `data-doc="concept"` rides on every node. That is the whole load-bearing
 * point: `useTextSelection.hostFor` resolves the `[data-pid]` branch first, so a
 * concept selection reads `{doc:'concept', blockId:null, pid}` — the exact shape
 * ConceptGalleyDoc produced today — and `gotoCite`'s one-element two-attr
 * selector (`[data-block-id][data-pid]`) matches. `originAttribute` and the
 * manuscript factories above stay BYTE-UNCHANGED; this is a sibling, not an edit.
 */
const conceptNodeAttributes = {
  // Identical to the manuscript's origin attr — reused by reference, not copied.
  origin: originAttribute.origin,
  blockId: {
    default: null as string | null,
    // Parse the same attribute both surfaces stamp, so a cross-editor paste
    // re-imports its id; the pasted origin is still forced by server authority.
    parseHTML: (element: HTMLElement): string | null =>
      element.getAttribute('data-block-id'),
    // Stamp the SAME id twice: `data-block-id` keeps blocks.ts conversion +
    // the core's scrollToBlock working unchanged; `data-pid` makes the node a
    // galley `[data-pid]` host so the Table's selection contract fires on it.
    renderHTML: (attributes: Record<string, unknown>) =>
      attributes.blockId
        ? {
            'data-block-id': attributes.blockId as string,
            'data-pid': attributes.blockId as string,
          }
        : {},
  },
  // A constant tag naming the source doc on every node, so `hostFor` reads
  // 'concept' off the node itself without walking to an ancestor `[data-doc]`.
  docTag: {
    default: 'concept',
    parseHTML: (): string => 'concept',
    renderHTML: (): Record<string, string> => ({ 'data-doc': 'concept' }),
  },
};

/** Concept Paragraph — origin + the dual block-id/pid + data-doc identity. */
export const conceptParagraph = Paragraph.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      ...conceptNodeAttributes,
    };
  },
});

/** Concept Heading — origin + the dual block-id/pid + data-doc identity. */
export const conceptHeading = Heading.extend({
  addAttributes() {
    return {
      ...this.parent?.(),
      ...conceptNodeAttributes,
    };
  },
});

/**
 * Generate a fresh 12-hex block id (matches the backend's uuid4().hex[:12]).
 * Uses crypto randomness — Phase-2 comment anchors bind to these ids, so
 * collision quality matters.
 */
function generateBlockId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(6));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

const blockIdStampKey = new PluginKey('blockIdStamp');

/** True for the top-level block node types our schema allows. */
function isBlockNodeName(name: string): boolean {
  return name === 'paragraph' || name === 'heading';
}

/** Read a node's blockId attr, or null when absent/empty. */
function blockIdOf(node: { attrs: Record<string, unknown> }): string | null {
  return typeof node.attrs.blockId === 'string' && node.attrs.blockId
    ? (node.attrs.blockId as string)
    : null;
}

/**
 * ProseMirror plugin (packaged as a TipTap extension) that keeps `blockId`
 * attributes present and unique inside the live editor.
 *
 * `tiptapDocToBlocks` assigns a fresh id to any block with no id or a duplicate
 * id, but that happens on a throwaway JSON copy at save time — nothing writes
 * the id back into the document. Without this plugin a freshly typed paragraph
 * (no id) or a pasted duplicate (same id as its source) would be re-identified
 * on EVERY autosave, so each PUT would carry a different id and Phase-2 comment
 * anchors would never find stable ground.
 *
 * `appendTransaction` runs after any doc-changing transaction and stamps a
 * fresh id on (a) blocks with no id and (b) all-but-one of any duplicated id.
 * Which duplicate keeps the id is decided by PROVENANCE, not doc order: the
 * pre-edit node's content position is mapped forward through the transactions,
 * and the occurrence that now contains that position is the original — so a
 * copy pasted ABOVE its source is re-minted (not the source), and pressing
 * Enter at the start of a paragraph keeps the id with the text rather than
 * exiling it to the new empty block. That matters because the stamp is kept
 * out of the undo history (addToHistory:false): undoing a paste removes the
 * pasted node but NOT a re-mint, so re-minting the wrong node would let a
 * no-op paste+undo permanently strip a block's id and orphan Phase-2 anchors.
 * The stamp is idempotent — once every block has a unique id it returns null.
 */
export const blockIdStamp = Extension.create({
  name: 'blockIdStamp',
  addProseMirrorPlugins() {
    return [
      new Plugin({
        key: blockIdStampKey,
        appendTransaction(transactions, oldState, newState) {
          if (!transactions.some((tr) => tr.docChanged)) return null;

          // Where each pre-edit block's CONTENT now lives: id -> mapped pos.
          // pos+1 (content start, mapped with a forward bias) tracks the
          // block's text through inserts before it and through splits at its
          // start, so the id follows the text.
          const mapForward = (pos: number): number =>
            transactions.reduce((p, tr) => tr.mapping.map(p, 1), pos);
          const rightful = new Map<string, number>();
          oldState.doc.forEach((node, pos) => {
            if (!isBlockNodeName(node.type.name)) return;
            const id = blockIdOf(node);
            if (id && !rightful.has(id)) rightful.set(id, mapForward(pos + 1));
          });

          // Current occurrences grouped by id, plus blocks with no id at all.
          type Occ = { pos: number; end: number; attrs: Record<string, unknown> };
          const byId = new Map<string, Occ[]>();
          const needStamp: Occ[] = [];
          newState.doc.forEach((node, pos) => {
            if (!isBlockNodeName(node.type.name)) return;
            const occ: Occ = { pos, end: pos + node.nodeSize, attrs: node.attrs };
            const id = blockIdOf(node);
            if (!id) {
              needStamp.push(occ);
              return;
            }
            const group = byId.get(id);
            if (group) group.push(occ);
            else byId.set(id, [occ]);
          });

          for (const [id, occs] of byId) {
            if (occs.length < 2) continue;
            // The survivor of the pre-edit node keeps the id; every other
            // occurrence (pasted copy, split remainder) is re-minted. If the
            // id has no pre-edit provenance, fall back to first-occurrence.
            const target = rightful.get(id);
            let keeper = target === undefined
              ? 0
              : occs.findIndex((o) => target >= o.pos && target < o.end);
            if (keeper === -1) keeper = 0;
            occs.forEach((o, i) => {
              if (i !== keeper) needStamp.push(o);
            });
          }

          if (needStamp.length === 0) return null;

          // Attr-only edits never change node sizes, so positions collected
          // from newState.doc stay valid as we apply them.
          const tr = newState.tr;
          for (const { pos, attrs } of needStamp) {
            tr.setNodeMarkup(pos, undefined, { ...attrs, blockId: generateBlockId() });
          }
          tr.setMeta('addToHistory', false);
          return tr;
        },
      }),
    ];
  },
});

/**
 * The exact, strict extension set the ManuscriptEditor runs on — the single
 * source of truth for the editor's schema so the component and its tests agree.
 *
 * Only Document, Text, and the origin-carrying paragraph/heading nodes are
 * registered; headings are clamped to levels 1–3; there are no mark extensions
 * (flat Block.text can't carry formatting) and none of StarterKit's
 * blockquote/list/rule/hard-break nodes. With those nodes absent from the
 * schema, ProseMirror normalizes pasted rich content down to paragraphs
 * instead of the conversion silently dropping it. UndoRedo keeps keyboard
 * undo/redo; Placeholder shows the empty-manuscript line; blockIdStamp keeps
 * block ids present and stable.
 */
export function manuscriptExtensions(): AnyExtension[] {
  return [
    Document,
    Text,
    paragraphWithOrigin,
    headingWithOrigin.configure({ levels: [1, 2, 3] }),
    UndoRedo,
    Placeholder.configure({
      placeholder: 'Start writing — or bring a passage to the table.',
      showOnlyWhenEditable: true,
    }),
    blockIdStamp,
  ];
}

/**
 * Split PLAIN-TEXT clipboard content into clean paragraphs with no embedded
 * newlines (GW3.3 X1) — the exact algorithm of the retired galley/splitParagraphs
 * and the backend `app.models.story.split_paragraphs`: each line is trimmed, a
 * single newline is a SOFT wrap (join with a space), only a BLANK line starts a
 * new paragraph, empty fragments are dropped.
 *
 * LOCKSTEP: the split boundary is Python `str.splitlines()`'s full set, not just
 * CR/LF — otherwise an exotic break (form feed, NEL, LINE/PARAGRAPH SEPARATOR,
 * the FS/GS/RS separators) survives inside a client block and the optimistic
 * client block count disagrees with what the server (`_expand_newline_blocks`)
 * stores. The server stays the sole authority; this only keeps the optimistic
 * paste from drifting.
 */
// Python str.splitlines() boundary set: \n \r \r\n \v \f \x1c \x1d \x1e \x85
// U+2028 U+2029 (\r\n first so it counts as ONE break).
// eslint-disable-next-line no-control-regex -- FS/GS/RS (0x1c-0x1e) are intentional Python str.splitlines() boundaries
const PASTE_LINE_BREAK_RE = /\r\n|[\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029]/;

export function splitPastedParagraphs(text: string): string[] {
  if (!text) return [];
  const lines = text.split(PASTE_LINE_BREAK_RE);
  const paragraphs: string[] = [];
  let current: string[] = [];
  for (const line of lines) {
    const stripped = line.trim();
    if (stripped) {
      current.push(stripped);
    } else if (current.length) {
      paragraphs.push(current.join(' '));
      current = [];
    }
  }
  if (current.length) paragraphs.push(current.join(' '));
  return paragraphs;
}

const conceptPasteParserKey = new PluginKey('conceptPasteParser');

/**
 * conceptPasteParser (GW3.3 X1) — a `clipboardTextParser` that preserves
 * soft-wraps on a PLAIN-TEXT paste into the concept. The concept schema has no
 * `hard_break` node, so ProseMirror's default plain-text paste turns EVERY
 * newline into a paragraph split — a hard-wrapped .txt / email paste explodes
 * into dozens of one-line blocks, fragmenting commit-section granularity and
 * canon `source_ref`s. This routes the pasted text through
 * `splitPastedParagraphs` (soft-wrap join, blank-line split) and builds the
 * slice ourselves. Only PLAIN text is transformed — an HTML paste keeps the DOM
 * parser, whose block structure is explicit (and the manuscript is untouched:
 * this extension ships only in `conceptExtensions`).
 */
const conceptPasteParser = Extension.create({
  name: 'conceptPasteParser',
  addProseMirrorPlugins() {
    const schema = this.editor.schema;
    return [
      new Plugin({
        key: conceptPasteParserKey,
        props: {
          // Fewer params than the full (text, $context, plain, view) signature —
          // valid: we key only on the text. maxOpen so the first/last pasted
          // paragraphs merge at the cursor exactly like a native paste.
          clipboardTextParser: (text: string): Slice => {
            const paras = splitPastedParagraphs(text);
            const nodes = (paras.length ? paras : ['']).map((t) =>
              schema.nodes.paragraph.create(null, t ? schema.text(t) : undefined),
            );
            return Slice.maxOpen(Fragment.fromArray(nodes));
          },
        },
      }),
    ];
  },
});

/**
 * The concept editor's strict extension set (GW3.3 §5.3) — the manuscript
 * schema with the concept identity attrs (data-pid + data-doc) and the concept
 * Placeholder copy. Same node discipline (Document/Text + paragraph/heading
 * only, headings clamped 1–3, no marks) so pasted rich content normalizes to
 * paragraphs, the SAME `blockIdStamp` keeps block ids present + stable, and
 * `conceptPasteParser` keeps a plain-text paste's soft-wraps from exploding into
 * one-line blocks (X1). The concept and manuscript run this as two independent
 * editors (§5.4); the shared node NAMES ('paragraph'/'heading') never collide
 * because they live in separate schema instances.
 */
export function conceptExtensions(): AnyExtension[] {
  return [
    Document,
    Text,
    conceptParagraph,
    conceptHeading.configure({ levels: [1, 2, 3] }),
    UndoRedo,
    Placeholder.configure({
      placeholder: 'No concept yet — shape it here, or ask for one at the table.',
      showOnlyWhenEditable: true,
    }),
    blockIdStamp,
    conceptPasteParser,
  ];
}

function clampLevel(level: unknown): 1 | 2 | 3 {
  const n = typeof level === 'number' ? level : 2;
  if (n <= 1) return 1;
  if (n >= 3) return 3;
  return 2;
}

/** Build a TipTap document from manuscript blocks. */
export function blocksToTiptapDoc(blocks: Block[]): JSONContent {
  return {
    type: 'doc',
    content: blocks.map((block) => {
      const attrs: Record<string, unknown> = {
        // Ingest path: a legacy "ai" (or any unknown value) from GET manuscript /
        // GET version / diff becomes ai_draft so the node renders tinted.
        origin: normalizeOrigin(block.origin),
        blockId: block.id,
      };
      if (block.type === 'heading') {
        attrs.level = clampLevel(block.level);
      }
      const node: JSONContent = {
        type: block.type,
        attrs,
      };
      // A ProseMirror text node cannot be empty, so an empty block simply has
      // no content — it round-trips back to text: "".
      if (block.text.length > 0) {
        node.content = [{ type: 'text', text: block.text }];
      }
      return node;
    }),
  };
}

/** Read the inline text out of a paragraph/heading node. */
function nodeText(node: JSONContent): string {
  if (!node.content) return '';
  return node.content
    .filter((child) => child.type === 'text')
    .map((child) => child.text ?? '')
    .join('');
}

/** Convert a TipTap document back into manuscript blocks. */
export function tiptapDocToBlocks(doc: JSONContent): Block[] {
  const nodes = doc.content ?? [];
  const blocks: Block[] = [];
  // Copy/paste preserves node attrs, so a pasted block arrives with the same
  // blockId as its source. The FIRST occurrence keeps its id (never regenerate
  // — Phase-2 anchors bind to it); later duplicates are new content and get a
  // fresh id, otherwise duplicate ids would be PUT into Mongo durably.
  const seen = new Set<string>();
  for (const node of nodes) {
    if (node.type !== 'paragraph' && node.type !== 'heading') continue;
    const attrs = node.attrs ?? {};
    // Existing ids are reused verbatim; only genuinely new nodes get one.
    const existing = typeof attrs.blockId === 'string' && attrs.blockId
      ? attrs.blockId
      : null;
    const id = existing && !seen.has(existing) ? existing : generateBlockId();
    seen.add(id);
    // A genuinely missing origin attr is a freshly typed node → writer (the
    // schema default). A PRESENT but not-yet-valid value (e.g. legacy 'ai' from
    // a round-trip) is normalized to ai_draft; valid origins pass through.
    const rawOrigin = attrs.origin;
    const origin: Origin =
      rawOrigin === undefined || rawOrigin === null ? 'writer' : normalizeOrigin(rawOrigin);
    const block: Block = {
      id,
      type: node.type,
      origin,
      text: nodeText(node),
    };
    if (node.type === 'heading') {
      block.level = clampLevel(attrs.level);
    }
    blocks.push(block);
  }
  return blocks;
}
