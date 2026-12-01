// Subconjunto de Markdown (encabezados, listas, tablas, código, negritas, cursivas).
// Construye nodos DOM con textContent y nunca usa innerHTML: el texto del modelo
// puede venir de fuentes externas y no debe poder inyectar HTML.

const INLINE = /(`[^`]+`)|(\*\*[^*]+\*\*)|(__[^_]+__)|(\*[^*\s][^*]*\*)|(_[^_\s][^_]*_)/g;
const TABLE_SEPARATOR = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const UNORDERED = /^\s*[-*+]\s+(.*)$/;
const ORDERED = /^\s*\d+[.)]\s+(.*)$/;
const HEADING = /^(#{1,6})\s+(.*)$/;
const QUOTE = /^\s*>\s?(.*)$/;

function appendInline(parent, text) {
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    if (match.index > last) parent.append(text.slice(last, match.index));
    const token = match[0];
    let node;
    if (token.startsWith("`")) {
      node = document.createElement("code");
      node.textContent = token.slice(1, -1);
    } else if (token.startsWith("**") || token.startsWith("__")) {
      node = document.createElement("strong");
      appendInline(node, token.slice(2, -2));
    } else {
      node = document.createElement("em");
      appendInline(node, token.slice(1, -1));
    }
    parent.append(node);
    last = match.index + token.length;
  }
  if (last < text.length) parent.append(text.slice(last));
}

function splitRow(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

function buildTable(lines) {
  const table = document.createElement("table");
  const head = table.createTHead().insertRow();
  for (const cell of splitRow(lines[0])) {
    const th = document.createElement("th");
    appendInline(th, cell);
    head.append(th);
  }
  const body = table.createTBody();
  for (const line of lines.slice(2)) {
    const row = body.insertRow();
    for (const cell of splitRow(line)) appendInline(row.insertCell(), cell);
  }
  const wrapper = document.createElement("div");
  wrapper.className = "table-wrapper";
  wrapper.append(table);
  return wrapper;
}

export function renderMarkdown(text) {
  const fragment = document.createDocumentFragment();
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  let paragraph = [];
  let list = null;

  const flushParagraph = () => {
    if (!paragraph.length) return;
    const p = document.createElement("p");
    paragraph.forEach((line, index) => {
      if (index) p.append(document.createElement("br"));
      appendInline(p, line);
    });
    fragment.append(p);
    paragraph = [];
  };
  const closeList = () => {
    list = null;
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];

    if (line.trim().startsWith("```")) {
      flushParagraph();
      closeList();
      const code = [];
      for (i += 1; i < lines.length && !lines[i].trim().startsWith("```"); i += 1) {
        code.push(lines[i]);
      }
      const pre = document.createElement("pre");
      const codeNode = document.createElement("code");
      codeNode.textContent = code.join("\n");
      pre.append(codeNode);
      fragment.append(pre);
      continue;
    }

    if (line.includes("|") && TABLE_SEPARATOR.test(lines[i + 1] || "")) {
      flushParagraph();
      closeList();
      const rows = [line, lines[i + 1]];
      for (i += 2; i < lines.length && lines[i].includes("|") && lines[i].trim(); i += 1) {
        rows.push(lines[i]);
      }
      i -= 1;
      fragment.append(buildTable(rows));
      continue;
    }

    const heading = line.match(HEADING);
    if (heading) {
      flushParagraph();
      closeList();
      const level = Math.min(heading[1].length + 2, 6);
      const h = document.createElement(`h${level}`);
      appendInline(h, heading[2]);
      fragment.append(h);
      continue;
    }

    if (QUOTE.test(line)) {
      flushParagraph();
      closeList();
      const quote = document.createElement("blockquote");
      const quoted = [];
      for (; i < lines.length && QUOTE.test(lines[i]); i += 1) {
        quoted.push(lines[i].match(QUOTE)[1]);
      }
      i -= 1;
      quote.append(renderMarkdown(quoted.join("\n")));
      fragment.append(quote);
      continue;
    }

    if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) {
      flushParagraph();
      closeList();
      fragment.append(document.createElement("hr"));
      continue;
    }

    const unordered = line.match(UNORDERED);
    const ordered = unordered ? null : line.match(ORDERED);
    if (unordered || ordered) {
      flushParagraph();
      const tag = unordered ? "UL" : "OL";
      if (!list || list.tagName !== tag) {
        list = document.createElement(tag.toLowerCase());
        fragment.append(list);
      }
      const item = document.createElement("li");
      appendInline(item, (unordered || ordered)[1]);
      list.append(item);
      continue;
    }

    if (!line.trim()) {
      flushParagraph();
      closeList();
      continue;
    }

    closeList();
    paragraph.push(line.trim());
  }
  flushParagraph();
  return fragment;
}
