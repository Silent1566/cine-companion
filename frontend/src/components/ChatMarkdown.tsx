import { Fragment, type ReactNode } from "react";

export type InlineNode =
  | { type: "text"; text: string }
  | { type: "code"; text: string }
  | { type: "bold" | "italic"; children: InlineNode[] };

export type MarkdownBlock =
  | { kind: "paragraph"; lines: string[] }
  | { kind: "unordered" | "ordered"; items: string[] };

const MAX_INLINE_DEPTH = 4;

export function parseInlineMarkdown(input: string, depth = 0): InlineNode[] {
  const nodes: InlineNode[] = [];
  let buffer = "";
  const flush = (): void => {
    if (buffer) { nodes.push({ type: "text", text: buffer }); buffer = ""; }
  };
  let index = 0;
  while (index < input.length) {
    const char = input[index];
    if (char === "`") {
      const end = input.indexOf("`", index + 1);
      if (end > index + 1) {
        flush();
        nodes.push({ type: "code", text: input.slice(index + 1, end) });
        index = end + 1;
        continue;
      }
    }
    if (char === "*" && depth < MAX_INLINE_DEPTH) {
      if (input[index + 1] === "*") {
        const end = input.indexOf("**", index + 2);
        if (end > index + 2) {
          const inner = input.slice(index + 2, end);
          if (inner.trim()) {
            flush();
            const children = parseInlineMarkdown(inner, depth + 1);
            nodes.push({ type: "bold", children: children.length ? children : [{ type: "text", text: inner }] });
            index = end + 2;
            continue;
          }
        }
      } else if (input[index + 1] && !/\s/.test(input[index + 1])) {
        const end = input.indexOf("*", index + 1);
        if (end > index + 1 && !/\s/.test(input[end - 1])) {
          const inner = input.slice(index + 1, end);
          if (inner.trim() && !inner.includes("\n")) {
            flush();
            const children = parseInlineMarkdown(inner, depth + 1);
            nodes.push({ type: "italic", children: children.length ? children : [{ type: "text", text: inner }] });
            index = end + 1;
            continue;
          }
        }
      }
    }
    buffer += char;
    index += 1;
  }
  flush();
  return nodes;
}

export function parseMarkdownBlocks(content: string): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = [];
  let paragraph: string[] = [];
  let list: { kind: "unordered" | "ordered"; items: string[] } | null = null;
  const flushParagraph = (): void => {
    if (paragraph.length) { blocks.push({ kind: "paragraph", lines: paragraph }); paragraph = []; }
  };
  const flushList = (): void => {
    if (list && list.items.length) blocks.push(list);
    list = null;
  };
  const lines = content.replace(/\r\n?/g, "\n").split("\n");
  for (const rawLine of lines) {
    const line = rawLine.trimEnd();
    if (!line.trim()) { flushParagraph(); flushList(); continue; }
    const bullet = /^\s*[-•]\s+(.*)$/.exec(line);
    const ordered = bullet ? null : /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (bullet) {
      flushParagraph();
      if (!list || list.kind !== "unordered") { flushList(); list = { kind: "unordered", items: [] }; }
      list.items.push(bullet[1]);
      continue;
    }
    if (ordered) {
      flushParagraph();
      if (!list || list.kind !== "ordered") { flushList(); list = { kind: "ordered", items: [] }; }
      list.items.push(ordered[1]);
      continue;
    }
    flushList();
    paragraph.push(line.trim());
  }
  flushParagraph();
  flushList();
  return blocks;
}

function renderInline(nodes: InlineNode[], keyPrefix: string): ReactNode[] {
  return nodes.map((node, index) => {
    const key = `${keyPrefix}-${index}`;
    if (node.type === "text") return <Fragment key={key}>{node.text}</Fragment>;
    if (node.type === "code") return <code key={key}>{node.text}</code>;
    if (node.type === "bold") return <strong key={key}>{renderInline(node.children, key)}</strong>;
    return <em key={key}>{renderInline(node.children, key)}</em>;
  });
}

function renderLines(lines: string[], keyPrefix: string): ReactNode[] {
  return lines.flatMap((line, lineIndex) => {
    const content = renderInline(parseInlineMarkdown(line), `${keyPrefix}-${lineIndex}`);
    return lineIndex === 0 ? content : [<br key={`${keyPrefix}-br-${lineIndex}`} />, ...content];
  });
}

export interface ChatMarkdownProps {
  content: string;
  className?: string;
}

/**
 * Lightweight, dependency-free Markdown renderer. It produces React text nodes
 * only: raw HTML is shown as escaped literal text, never injected as markup.
 */
export function ChatMarkdown({ content, className }: ChatMarkdownProps) {
  if (typeof content !== "string" || !content.trim()) return null;
  const blocks = parseMarkdownBlocks(content);
  if (!blocks.length) return null;
  return (
    <div className={className ? `chat-markdown ${className}` : "chat-markdown"}>
      {blocks.map((block, blockIndex) => {
        const key = `block-${blockIndex}`;
        if (block.kind === "paragraph") {
          return <p key={key}>{renderLines(block.lines, key)}</p>;
        }
        const children = block.items.map((item, itemIndex) => (
          <li key={`${key}-item-${itemIndex}`}>{renderInline(parseInlineMarkdown(item), `${key}-item-${itemIndex}`)}</li>
        ));
        return block.kind === "unordered" ? <ul key={key}>{children}</ul> : <ol key={key}>{children}</ol>;
      })}
    </div>
  );
}
