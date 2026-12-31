import { Fragment, type ReactNode } from "react";

type Block =
  | { kind: "heading"; text: string }
  | { kind: "list"; items: string[] }
  | { kind: "paragraph"; text: string; strong?: boolean };

const BULLET = /^\s*(?:[•\-*·▪●◦–]|\d{1,2}[.)])\s+/;
const HEADING_WORDS =
  /^(about|who we are|the role|role|overview|summary|responsibilities|what you('| wi)ll (do|need|bring|work on)|what you bring|requirements|qualifications|minimum|preferred|nice to have|bonus|skills|experience|tech(nical)? stack|benefits|perks|compensation|salary|why join|location|how to apply|you (have|are|bring|will)|we offer|what we offer|about you)/i;
const INLINE_HEADINGS =
  /\s+(?=(?:Responsibilities|Requirements|Qualifications|Minimum Qualifications|Preferred Qualifications|Nice to have|Bonus points|What you('|’)ll do|What you('|’)ll need|What you bring|About you|About the role|Benefits|Perks|Compensation|Tech stack)\s*:)/g;

/** Old rows were stored as one long paragraph. Rebuild some structure so they read like a posting. */
function restructure(text: string): string {
  const breaks = (text.match(/\n/g) ?? []).length;
  if (breaks >= 4 || text.length < 500) return text;
  let out = text.replace(INLINE_HEADINGS, "\n\n").replace(/\s+[•·▪●]\s+/g, "\n• ");
  out = out
    .split("\n\n")
    .map((part) => {
      if (part.length < 450 || part.includes("\n• ")) return part;
      const sentences = part.match(/[^.!?]+[.!?]+(\s+|$)|[^.!?]+$/g) ?? [part];
      const chunks: string[] = [];
      for (let i = 0; i < sentences.length; i += 3) chunks.push(sentences.slice(i, i + 3).join("").trim());
      return chunks.join("\n\n");
    })
    .join("\n\n");
  return out;
}

function isHeading(line: string): boolean {
  const text = line.replace(/^#+\s*/, "").trim();
  if (line.startsWith("#")) return !/[.!?]$/.test(text);
  if (!text || text.length > 70 || /[.!?]$/.test(text)) return false;
  if (text.endsWith(":")) return text.split(/\s+/).length <= 8;
  return HEADING_WORDS.test(text) && text.split(/\s+/).length <= 6;
}

function parse(text: string): Block[] {
  const blocks: Block[] = [];
  let list: string[] | null = null;
  const flush = () => {
    if (list && list.length) blocks.push({ kind: "list", items: list });
    list = null;
  };
  for (const raw of restructure(text).split("\n")) {
    const line = raw.trim();
    if (!line) {
      flush();
      continue;
    }
    if (BULLET.test(line)) {
      (list ??= []).push(line.replace(BULLET, ""));
      continue;
    }
    flush();
    const plain = line.replace(/^#+\s*/, "");
    if (line.startsWith("#") && /[.!?]$/.test(plain)) blocks.push({ kind: "paragraph", text: plain, strong: true });
    else if (isHeading(line)) blocks.push({ kind: "heading", text: plain.replace(/:$/, "") });
    else blocks.push({ kind: "paragraph", text: line });
  }
  flush();
  return blocks;
}

function escapeRegex(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Bold every place a technology the stack analysis found is named. */
function highlighter(terms: string[]) {
  const unique = Array.from(new Set(terms.filter((t) => t.trim().length > 0))).sort((a, b) => b.length - a.length);
  if (unique.length === 0) return (text: string): ReactNode => text;
  const pattern = new RegExp(`(?<![\\w.+#])(${unique.map(escapeRegex).join("|")})(?![\\w+#])`, "g");
  const known = new Set(unique);
  return (text: string): ReactNode =>
    text.split(pattern).map((part, index) =>
      known.has(part) ? (
        <strong key={index} className="font-semibold text-slate-900">
          {part}
        </strong>
      ) : (
        <Fragment key={index}>{part}</Fragment>
      )
    );
}

export function JobDescription({ text, techTerms }: { text: string; techTerms: string[] }) {
  const mark = highlighter(techTerms);
  const blocks = parse(text);
  return (
    <div className="space-y-3 text-sm leading-6 text-slate-600">
      {blocks.map((block, index) => {
        if (block.kind === "heading") {
          return (
            <h4 key={index} className="pt-3 text-sm font-semibold text-slate-900 first:pt-0">
              {block.text}
            </h4>
          );
        }
        if (block.kind === "list") {
          return (
            <ul key={index} className="list-disc space-y-1.5 pl-5 marker:text-slate-400">
              {block.items.map((item, i) => (
                <li key={i}>{mark(item)}</li>
              ))}
            </ul>
          );
        }
        return (
          <p key={index} className={block.strong ? "font-medium text-slate-800" : undefined}>
            {mark(block.text)}
          </p>
        );
      })}
    </div>
  );
}
