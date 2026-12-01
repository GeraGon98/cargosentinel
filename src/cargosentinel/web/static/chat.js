import { renderMarkdown } from "./markdown.js";

const STORAGE_KEY = "cargosentinel.chats.v1";
const TITLE_CHARS = 40;
const GREETING = [
  "Hola. Puedo indagar la operación por ti, por ejemplo:",
  "- **Resumen:** ¿Cómo va la operación hoy?",
  "- **Riesgo:** ¿Qué embarques tienen alertas externas hoy?",
  "- **Embarque:** ¿Cuál es el estado de SHP-0001?",
  "- **Orden:** ¿Llegará a tiempo la orden ORD-1002?",
  "- **Cliente:** ¿Qué tiene abierto Hospital Central?",
  "- **Producto:** ¿Dónde están las vacunas refrigeradas?",
  "- **Política:** ¿Qué hago si un contenedor refrigerado pierde temperatura?",
  "- **Logística general:** ¿Qué Incoterm conviene para importar por mar?",
].join("\n");
const ROUTE_LABELS = { operations: "datos", general: "general", off_topic: "fuera de tema" };
const SESSION_ID = /^[A-Za-z0-9_-]{8,64}$/;

const form = document.querySelector("#chat-form");
const input = document.querySelector("#message");
const messages = document.querySelector("#messages");
const send = document.querySelector("#send");
const chatList = document.querySelector("#chat-list");
const newChatButton = document.querySelector("#new-chat");

const pending = new Set();
let chats = loadChats();
let activeId = chats[0]?.id ?? createChat().id;

function newId() {
  return crypto.randomUUID
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function loadChats() {
  try {
    const stored = JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]");
    return Array.isArray(stored) ? stored.sort((a, b) => b.updatedAt - a.updatedAt) : [];
  } catch {
    return [];
  }
}

function saveChats() {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(chats));
}

function createChat() {
  const chat = { id: newId(), title: "Nuevo chat", messages: [], updatedAt: Date.now() };
  chats.unshift(chat);
  saveChats();
  return chat;
}

function findChat(id) {
  return chats.find((chat) => chat.id === id);
}

function activeChat() {
  return findChat(activeId);
}

function refreshExternalEvents() {
  fetch("/api/external-events/refresh", { method: "POST" }).catch(() => {});
}

function messageElement({ role, content, metadata }) {
  const article = document.createElement("article");
  article.className = `message ${role}`;

  if (role === "assistant") {
    const body = document.createElement("div");
    body.className = "markdown";
    body.append(renderMarkdown(content));
    article.append(body);
  } else {
    const paragraph = document.createElement("p");
    paragraph.textContent = content;
    article.append(paragraph);
  }

  if (metadata) {
    const meta = document.createElement("p");
    meta.className = "metadata";
    meta.textContent = metadata;
    article.append(meta);
  }
  return article;
}

function renderMessages() {
  const chat = activeChat();
  messages.replaceChildren(
    messageElement({ role: "assistant", content: GREETING }),
    ...chat.messages.map(messageElement),
  );
  if (pending.has(chat.id)) {
    messages.append(messageElement({ role: "assistant pending", content: "Pensando…" }));
  }
  messages.scrollTop = messages.scrollHeight;
}

function renderChatList() {
  const items = [...chats]
    .sort((a, b) => b.updatedAt - a.updatedAt)
    .map((chat) => {
      const item = document.createElement("li");
      item.className = chat.id === activeId ? "chat-item active" : "chat-item";

      const open = document.createElement("button");
      open.type = "button";
      open.className = "chat-open";
      open.textContent = chat.title;
      open.title = chat.title;
      open.addEventListener("click", () => selectChat(chat.id));

      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "chat-delete";
      remove.textContent = "×";
      remove.setAttribute("aria-label", `Eliminar ${chat.title}`);
      remove.addEventListener("click", () => deleteChat(chat.id));

      item.append(open, remove);
      return item;
    });
  chatList.replaceChildren(...items);
}

function renderComposer() {
  const busy = pending.has(activeId);
  send.disabled = busy;
  send.textContent = busy ? "Pensando…" : "Enviar";
}

function render() {
  renderChatList();
  renderMessages();
  renderComposer();
}

function selectChat(id) {
  activeId = id;
  render();
  input.focus();
}

function deleteChat(id) {
  chats = chats.filter((chat) => chat.id !== id);
  pending.delete(id);
  if (!chats.length) createChat();
  if (id === activeId) activeId = chats[0].id;
  saveChats();
  render();
}

function startNewChat() {
  const current = activeChat();
  if (!current.messages.length) {
    input.focus();
    return;
  }
  activeId = createChat().id;
  refreshExternalEvents();
  render();
  input.focus();
}

function appendMessage(chatId, message) {
  const chat = findChat(chatId);
  if (!chat) return;
  chat.messages.push(message);
  chat.updatedAt = Date.now();
  if (message.role === "user" && chat.title === "Nuevo chat") {
    chat.title =
      message.content.length > TITLE_CHARS
        ? `${message.content.slice(0, TITLE_CHARS)}…`
        : message.content;
  }
  saveChats();
}

async function submitMessage() {
  const message = input.value.trim();
  const chatId = activeId;
  if (!message || pending.has(chatId)) return;

  const history = activeChat().messages
    .filter((m) => !m.failed)
    .map(({ role, content }) => ({ role, content }));
  appendMessage(chatId, { role: "user", content: message });
  input.value = "";
  pending.add(chatId);
  render();

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        history,
        session_id: SESSION_ID.test(chatId) ? chatId : undefined,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Error inesperado.");

    const tools = data.tools_used.length
      ? ` · tools: ${data.tools_used.map((t) => (t.ok ? t.name : `${t.name} (error)`)).join(", ")}`
      : "";
    appendMessage(chatId, {
      role: "assistant",
      content: data.answer,
      metadata: `${ROUTE_LABELS[data.route] ?? data.route} · ${data.provider} · ${data.latency_ms} ms${tools}`,
    });
  } catch (error) {
    const chat = findChat(chatId);
    if (chat) chat.messages[chat.messages.length - 1].failed = true;
    appendMessage(chatId, {
      role: "assistant",
      content: `No pude responder: ${error.message}`,
      failed: true,
    });
  } finally {
    pending.delete(chatId);
    render();
    if (chatId === activeId) input.focus();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  submitMessage();
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    submitMessage();
  }
});

newChatButton.addEventListener("click", startNewChat);

refreshExternalEvents();
render();
input.focus();
