const state = { settings: {}, characters: [], personas: [], chats: [], lorebooks: [], mini_apps: [], currentChatId: null, messages: [], selectedTags: new Set() };
const $ = (id) => document.getElementById(id);
const esc = (s) => (s || "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  return r.json();
}

window.AhkmedSDK = {
  memory: {
    add: (text, character_id = "char_ahkmed") => api("/api/memory/add", { method: "POST", body: JSON.stringify({ text, character_id }) }),
    search: (q, character_id = "char_ahkmed") => api(`/api/memory?character_id=${encodeURIComponent(character_id)}&q=${encodeURIComponent(q)}`),
  },
  characters: { list: () => state.characters },
  tts: { speak: (text) => speakText(text) }
};

document.querySelectorAll("#tabs button").forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll("#tabs button, .tab").forEach(el => el.classList.remove("active"));
    btn.classList.add("active");
    $("tab-" + btn.dataset.tab).classList.add("active");
    if (btn.dataset.tab === "memory") loadMemoryTab();
    if (btn.dataset.tab === "hub") renderHub();
  };
});

async function bootstrap() {
  const data = await api("/api/bootstrap");
  Object.assign(state, data);
  renderSelectors();
  renderHub();
  renderMiniApps();
  renderSettings();
  if (!state.currentChatId && state.chats.length) selectChat(state.chats[0].id);
  else if (!state.chats.length) await createChat();
}

function renderSelectors() {
  $("new-chat-chars").innerHTML = state.characters.map(c => `<option value="${c.id}" ${c.id==="char_ahkmed"?"selected":""}>${esc(c.name)}</option>`).join("");
  $("new-chat-persona").innerHTML = state.personas.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join("");
  $("mem-char").innerHTML = state.characters.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join("");
  $("chat-list").innerHTML = state.chats.map(c => `<button class="small-btn" style="text-align:left;padding:8px;${c.id===state.currentChatId?'border-color:var(--accent);color:#fff':''}" onclick="selectChat('${c.id}')">${esc(c.title)}</button>`).join("");
}

async function createChat() {
  const charIds = Array.from($("new-chat-chars").selectedOptions).map(o => o.value);
  const ids = charIds.length ? charIds : ["char_ahkmed"];
  const title = ids.map(id => (state.characters.find(c => c.id === id) || {}).name || id).join(" + ");
  const res = await api("/api/chats", { method: "POST", body: JSON.stringify({ title, character_ids: ids, persona_id: $("new-chat-persona").value }) });
  state.currentChatId = res.id;
  await bootstrap();
  await selectChat(res.id);
}

window.selectChat = async (id) => {
  state.currentChatId = id;
  const chat = state.chats.find(c => c.id === id);
  if (!chat) return;
  $("chat-title").textContent = chat.title;
  $("speaker-select").innerHTML = chat.character_ids.map(cid => {
    const ch = state.characters.find(x => x.id === cid) || { id: cid, name: cid };
    return `<option value="${ch.id}">Speak as: ${esc(ch.name)}</option>`;
  }).join("");
  const res = await api(`/api/chats/${id}/messages`);
  state.messages = res.messages;
  renderMessages();
  renderSelectors();
};

function renderMessages() {
  $("messages").innerHTML = state.messages.map((m, idx) => {
    const memTag = m.injected_memories && m.injected_memories.length
      ? `<details><summary>Memory Inspector (${m.injected_memories.length} recalled)</summary>${m.injected_memories.map(x => `<div>[${esc(x.source)}] ${esc(x.text)}</div>`).join("")}</details>` : "";
    const reasonTag = m.reasoning ? `<details><summary>Reasoning</summary><div>${esc(m.reasoning)}</div></details>` : "";
    const branchNav = m.siblings && m.siblings.length > 1
      ? `<button onclick="switchBranch('${m.siblings[(m.sibling_index - 1 + m.siblings.length) % m.siblings.length]}')">&lt;</button><span>${m.sibling_index + 1}/${m.siblings.length}</span><button onclick="switchBranch('${m.siblings[(m.sibling_index + 1) % m.siblings.length]}')">&gt;</button>` : "";
    return `<div class="msg ${m.role}">
      <div class="msg-meta"><span>${esc(m.speaker_name || m.role)}</span><span>${m.sentiment && m.role==='assistant' ? esc(m.sentiment) : ''}</span></div>
      ${memTag}${reasonTag}
      <div>${esc(m.content)}</div>
      <div class="msg-actions">
        ${branchNav}
        <button onclick="editMessage('${m.id}')">Edit</button>
        ${m.role==='assistant' ? `<button onclick="regenFrom(${idx})">Regenerate</button><button onclick="speakText(state.messages[${idx}].content)">Speak</button>` : ''}
      </div>
    </div>`;
  }).join("");
  $("messages").scrollTop = $("messages").scrollHeight;
}

window.switchBranch = async (node_id) => {
  const res = await api("/api/chats/switch-branch", { method: "POST", body: JSON.stringify({ chat_id: state.currentChatId, node_id }) });
  state.messages = res.messages;
  renderMessages();
};

window.editMessage = async (id) => {
  const msg = state.messages.find(m => m.id === id);
  const next = prompt("Edit message (creates branch):", msg.content);
  if (next == null || next === msg.content) return;
  const res = await api("/api/chats/edit-message", { method: "POST", body: JSON.stringify({ message_id: id, content: next }) });
  state.messages = res.messages;
  renderMessages();
};

window.regenFrom = async (idx) => {
  const m = state.messages[idx];
  await streamReply({ chat_id: state.currentChatId, parent_id: m.parent_id, speaker_id: $("speaker-select").value });
};

async function streamReply(payload) {
  const box = $("messages");
  const live = document.createElement("div");
  live.className = "msg assistant";
  live.innerHTML = `<div class="msg-meta"><span>${esc($("speaker-select").selectedOptions[0]?.textContent || "Assistant")}</span><span>streaming</span></div><div class="live-body">...</div>`;
  box.appendChild(live);
  box.scrollTop = box.scrollHeight;

  const bodyEl = live.querySelector(".live-body");
  let buf = "";
  let pending = "";

  try {
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });

    if (!resp.ok) throw new Error(`HTTP ${resp.status}: ${await resp.text()}`);
    if (!resp.body) throw new Error("Streaming response body unavailable");

    const reader = resp.body.getReader();
    const dec = new TextDecoder();

    async function processEvent(raw) {
      const lines = raw.split(/\r?\n/);
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (!data) continue;

        const ev = JSON.parse(data);

        if (ev.type === "token") {
          buf += ev.delta || "";
          bodyEl.textContent = buf;
          box.scrollTop = box.scrollHeight;
        } else if (ev.type === "error") {
          throw new Error(ev.error || "Unknown streaming error");
        } else if (ev.type === "done") {
          await selectChat(state.currentChatId);
        }
      }
    }

    while (true) {
      const { done, value } = await reader.read();
      pending += dec.decode(value || new Uint8Array(), { stream: !done });

      const events = pending.split(/\r?\n\r?\n/);
      pending = events.pop() || "";

      for (const event of events) {
        if (event.trim()) await processEvent(event);
      }

      if (done) break;
    }

    if (pending.trim()) await processEvent(pending);

  } catch (err) {
    bodyEl.textContent = "Error: " + err.message;
  }
}

$("send-btn").onclick = async () => {
  const txt = $("prompt-input").value.trim();
  if (!txt || !state.currentChatId) return;
  $("prompt-input").value = "";
  const uDiv = document.createElement("div");
  uDiv.className = "msg user";
  uDiv.textContent = txt;
  $("messages").appendChild(uDiv);
  await streamReply({ chat_id: state.currentChatId, user_text: txt, speaker_id: $("speaker-select").value });
};

$("new-chat-btn").onclick = createChat;
$("mobile-new-chat").onclick = createChat;
$("ingest-btn").onclick = async () => {
  const res = await api("/api/memory/ingest", { method: "POST", body: JSON.stringify({ chat_id: state.currentChatId, character_id: $("speaker-select").value }) });
  alert(`LTM Ingested: ${res.facts_added} facts, ${res.edges_added} graph triples`);
};

function renderHub() {
  const allTags = new Set();
  state.characters.forEach(c => (c.tags || []).forEach(t => allTags.add(t)));
  const tagArray = Array.from(allTags).sort();
  const tagFilterDiv = $("tag-filters");
  tagFilterDiv.innerHTML = tagArray.map(tag => `
    <button class="tag-filter-chip ${state.selectedTags.has(tag) ? 'active' : ''}" data-tag="${esc(tag)}" style="background:${state.selectedTags.has(tag) ? 'var(--accent)' : 'var(--card)'};color:${state.selectedTags.has(tag) ? '#fff' : 'var(--text)'};border:1px solid var(--border);padding:4px 10px;border-radius:99px;cursor:pointer;font-size:12px;">
      ${esc(tag)}
    </button>
  `).join("");
  tagFilterDiv.querySelectorAll(".tag-filter-chip").forEach(btn => {
    btn.onclick = () => {
      const tag = btn.dataset.tag;
      if (state.selectedTags.has(tag)) state.selectedTags.delete(tag);
      else state.selectedTags.add(tag);
      renderHub();
    };
  });

  const filteredChars = state.characters.filter(c => {
    if (state.selectedTags.size === 0) return true;
    return (c.tags || []).some(t => state.selectedTags.has(t));
  });

  $("hub-grid").innerHTML = filteredChars.map(c => `<div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center"><strong>${esc(c.name)}</strong><div><button class="small-btn" onclick="startWith('${c.id}')">Chat</button><button class="small-btn" style="background:#3a1a1a;color:#ff6b6b;border-color:#5a2a2a" onclick="deleteCharacter('${c.id}')">Delete</button></div></div>
    <div style="font-size:12px;color:var(--muted)">${esc(c.tagline || c.personality)}</div>
    <div>${(c.tags || []).map(t => `<span class="tag">${esc(t)}</span>`).join("")}</div>
  </div>`).join("");

  $("lore-list").innerHTML = state.lorebooks.map(l => `<div style="font-size:12px;margin-top:6px;display:flex;justify-content:space-between;align-items:center"><span><b>${esc(l.title)}</b> [${esc(l.keywords)}]: ${esc(l.content)}</span><button class="small-btn" style="background:#3a1a1a;color:#ff6b6b;border-color:#5a2a2a" onclick="deleteLorebook('${l.id}')">Delete</button></div>`).join("");

  const personaList = $("persona-list");
  personaList.innerHTML = state.personas.map(p => `<div style="display:flex;justify-content:space-between;align-items:center;padding:8px;background:var(--card);border:1px solid var(--border);border-radius:8px">
    <div>
      <strong>${esc(p.name)}</strong>
      <div style="font-size:12px;color:var(--muted)">${esc(p.bio)}</div>
    </div>
    <div>
      <button class="small-btn" onclick="editPersona('${p.id}')">Edit</button>
      <button class="small-btn" style="background:#3a1a1a;color:#ff6b6b;border-color:#5a2a2a" onclick="deletePersona('${p.id}')">Delete</button>
    </div>
  </div>`).join("");

  $("p-name").value = "";
  $("p-bio").value = "";
  $("p-edit-id").value = "";
}

window.startWith = async (cid) => {
  const ch = state.characters.find(c => c.id === cid);
  const res = await api("/api/chats", { method: "POST", body: JSON.stringify({ title: ch.name, character_ids: [cid], persona_id: $("new-chat-persona").value }) });
  document.querySelector('[data-tab="chat"]').click();
  await bootstrap();
  await selectChat(res.id);
};

$("tavern-file").onchange = async (e) => {
  const f = e.target.files[0]; if (!f) return;
  const r = new FileReader();
  r.onload = async () => { await api("/api/characters/import-tavern", { method: "POST", body: JSON.stringify({ base64: r.result }) }); await bootstrap(); alert("Imported character!"); };
  r.readAsDataURL(f);
};

$("save-char-btn").onclick = async () => {
  await api("/api/characters", { method: "POST", body: JSON.stringify({ name: $("c-name").value, tags: $("c-tags").value.split(",").map(s=>s.trim()).filter(Boolean), voice_id: $("c-voice").value, description: $("c-desc").value, first_message: $("c-first").value, avatar_b64: $("c-avatar") ? $("c-avatar").value : undefined }) });
  await bootstrap();
};

(function injectAvatarGenerator() {
  if (document.getElementById("avatar-generator")) return;
  const box = document.createElement("div");
  box.id = "avatar-generator";
  box.style = "margin-top:16px;padding:12px;border:1px solid var(--border);background:var(--panel);border-radius:8px;display:flex;flex-direction:column;gap:8px;max-width:420px;";
  box.innerHTML = `
    <div style="font-weight:bold;font-size:14px">Generate Character Avatar</div>
    <input type="text" id="c-avatar-prompt" placeholder="Portrait prompt (e.g. anime woman, cyberpunk, fantasy elf)" style="padding:6px;width:100%;box-sizing:border-box">
    <button id="gen-avatar-btn" class="small-btn">Generate Portrait</button>
    <img id="c-avatar-preview" src="" style="max-width:100%;max-height:220px;display:none;margin-top:6px;border-radius:4px;border:1px solid var(--border)">
    <input type="hidden" id="c-avatar">
  `;
  document.body.appendChild(box);
})();

$("gen-avatar-btn").onclick = async () => {
  const prompt = $("c-avatar-prompt").value.trim();
  if (!prompt) return alert("Please enter a portrait prompt first");
  try {
    const res = await api("/api/cloud/image", { method: "POST", body: JSON.stringify({ prompt }) });
    let b64 = res.image || res.b64 || res.data || res.base64 || (typeof res === "string" ? res : null);
    if (!b64) throw new Error("No image data returned by server");
    if (b64.startsWith("data:")) b64 = b64.split(",")[1];
    const img = $("c-avatar-preview");
    img.src = "data:image/png;base64," + b64;
    img.style.display = "block";
    $("c-avatar").value = b64;
  } catch (e) {
    alert("Portrait generation failed: " + e.message);
  }
};

$("save-lore-btn").onclick = async () => {
  await api("/api/lorebooks", { method: "POST", body: JSON.stringify({ title: $("l-title").value, keywords: $("l-keys").value, content: $("l-content").value }) });
  await bootstrap();
};

async function loadMemoryTab() {
  const cid = $("mem-char").value;
  const q = $("mem-query").value;
  const data = await api(`/api/memory?character_id=${encodeURIComponent(cid)}&q=${encodeURIComponent(q)}`);
  $("imp-text").value = data.impression?.summary || "";
  $("mem-list").innerHTML = data.memories.map(m => `<div style="font-size:12px;display:flex;justify-content:space-between;gap:6px;padding:4px 0;border-bottom:1px solid var(--border)"><span>${esc(m.text)}</span><button class="small-btn" onclick="delMem('${m.id}')">x</button></div>`).join("");
  $("kg-list").innerHTML = data.kg_edges.map(e => `<div style="font-size:12px;display:flex;justify-content:space-between;gap:6px;padding:4px 0;border-bottom:1px solid var(--border)"><span>${esc(e.subject)} → <b>${esc(e.relation)}</b> → ${esc(e.object)}</span><button class="small-btn" onclick="delMem('${e.id}')">x</button></div>`).join("");
  $("mem-recall-out").textContent = data.recall ? ("Recall hits: " + data.recall.facts.map(f => `[${f.source}:${f.score}] ${f.text}`).join(" | ")) : "";
}
window.delMem = async (id) => { await fetch("/api/memory/" + id, { method: "DELETE" }); loadMemoryTab(); };
$("mem-char").onchange = loadMemoryTab;
$("mem-search-btn").onclick = loadMemoryTab;
$("save-imp-btn").onclick = async () => { await api("/api/memory/impression", { method: "POST", body: JSON.stringify({ character_id: $("mem-char").value, summary: $("imp-text").value }) }); alert("Impression updated!"); };

function renderMiniApps() {
  $("miniapps-list").innerHTML = state.mini_apps.map(m => `<div class="card"><strong>${esc(m.name)}</strong><div style="font-size:12px;color:var(--muted)">${esc(m.description)}</div><div>${m.html_code}</div></div>`).join("");
}

function renderSettings() {
  const s = state.settings;
  $("s-provider").value = s.provider || "cloud";
  $("s-cloud-url").value = s.cloud_base_url || "";
  $("s-cloud-key").placeholder = s.cloud_api_key_masked ? `Saved (${s.cloud_api_key_masked})` : "Paste API key...";
  $("s-cloud-model").value = s.cloud_model || "";
  $("s-local-url").value = s.local_base_url || "";
  $("s-local-model").value = s.local_model || "";
  $("s-temp").value = s.temperature ?? 0.75;
  $("s-dry").value = s.dry_multiplier ?? 0.8;
  $("s-tts").value = s.tts_mode || "browser";
  $("dan-mode-toggle").checked = s.dan_mode || false;
  $("agent-framework-toggle").checked = !!s.agent_framework_enabled;
  $("dan-mode-badge").style.display = s.dan_mode ? "inline-block" : "none";
}

$("agent-run-btn").onclick = async () => {
  const prompt = $("agent-prompt").value.trim();
  if (!prompt) {
    $("agent-status").textContent = "Enter a task first.";
    return;
  }
  const button = $("agent-run-btn");
  button.disabled = true;
  $("agent-status").textContent = "Running agent...";
  $("agent-result").textContent = "";
  try {
    const result = await api("/api/agents/run", {
      method: "POST",
      body: JSON.stringify({ text: prompt, agent: $("agent-choice").value || undefined,
        conversation_id: state.currentChatId || undefined })
    });
    if (result.error) throw new Error(result.error);
    $("agent-status").textContent = "Completed · " + result.agent + " · " + result.route_reason;
    $("agent-result").textContent = typeof result.output === "string"
      ? result.output : JSON.stringify(result.output, null, 2);
  } catch (error) {
    $("agent-status").textContent = "Agent request failed.";
    $("agent-result").textContent = error.message;
  } finally {
    button.disabled = false;
  }
};

$("save-settings-btn").onclick = async () => {
  await api("/api/settings", { method: "POST", body: JSON.stringify({
    provider: $("s-provider").value, cloud_base_url: $("s-cloud-url").value, cloud_api_key: $("s-cloud-key").value,
    cloud_model: $("s-cloud-model").value, local_base_url: $("s-local-url").value, local_model: $("s-local-model").value,
    temperature: parseFloat($("s-temp").value), dry_multiplier: parseFloat($("s-dry").value), tts_mode: $("s-tts").value,
    dan_mode: $("dan-mode-toggle").checked,
    agent_framework_enabled: $("agent-framework-toggle").checked
  }) });
  $("s-cloud-key").value = "";
  await bootstrap();
  alert("Settings saved!");
};

$("export-sync-btn").onclick = async () => {
  const b = await api("/api/cloud/sync/export");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(b, null, 2)], { type: "application/json" }));
  a.download = "ahkmed-cloud-sync.json";
  a.click();
};
$("import-sync-file").onchange = async (e) => {
  const f = e.target.files[0]; if (!f) return;
  const text = await f.text();
  await api("/api/cloud/sync/import", { method: "POST", body: text });
  await bootstrap();
  alert("Cloud bundle restored!");
};

async function speakText(text) {
  const clean = (text || "").replace(/\*[^*]+\*/g, "").trim();
  if (!clean) return;
  if (state.settings.tts_mode === "cloud") {
    const r = await fetch("/api/tts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: clean }) });
    const url = URL.createObjectURL(await r.blob());
    new Audio(url).play();
  } else if ("speechSynthesis" in window) {
    speechSynthesis.cancel();
    speechSynthesis.speak(new SpeechSynthesisUtterance(clean));
  }
}

$("mic-btn").onclick = () => {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return alert("SpeechRecognition not supported in this browser; type or use FUTO Voice Input on Pixel 7.");
  const rec = new SR();
  rec.onresult = (e) => { $("prompt-input").value += (e.results[0][0].transcript + " "); };
  rec.start();
};

$("save-persona-btn").onclick = async () => {
  const id = $("p-edit-id").value || ("persona_" + Math.random().toString(36).substr(2, 8));
  await api("/api/personas", { method: "POST", body: JSON.stringify({ id, name: $("p-name").value, bio: $("p-bio").value }) });
  await bootstrap();
  renderHub();
};

window.editPersona = (id) => {
  const p = state.personas.find(x => x.id === id);
  if (!p) return;
  $("p-name").value = p.name;
  $("p-bio").value = p.bio;
  $("p-edit-id").value = p.id;
};

window.deletePersona = async (id) => {
  if (!confirm("Delete this persona?")) return;
  await fetch("/api/personas/" + id, { method: "DELETE" });
  await bootstrap();
  renderHub();
};

window.deleteCharacter = async (id) => {
  if (!confirm("Delete this character?")) return;
  await fetch("/api/characters/" + id, { method: "DELETE" });
  await bootstrap();
  renderHub();
};

window.deleteLorebook = async (id) => {
  if (!confirm("Delete this lorebook entry?")) return;
  await fetch("/api/lorebooks/" + id, { method: "DELETE" });
  await bootstrap();
  renderHub();
};

bootstrap();
