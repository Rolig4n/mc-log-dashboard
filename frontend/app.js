(() => {
  "use strict";

  const TYPES = [
    { id: "chat", label: "Chat" },
    { id: "join", label: "Entrou" },
    { id: "leave", label: "Saiu" },
    { id: "advancement", label: "Conquista" },
    { id: "death", label: "Morte" },
    { id: "error", label: "Erro / aviso" },
    { id: "server", label: "Servidor" },
  ];

  const state = {
    start: null,
    end: null,
    players: new Set(),
    types: new Set(),
    activeTab: "playtime",
    allPlayers: [],
    activeRange: null,
  };

  const $ = (sel) => document.querySelector(sel);
  const el = (tag, attrs = {}, children = []) => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "text") node.textContent = v;
      else if (k === "html") node.innerHTML = v;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
    for (const c of [].concat(children)) if (c) node.appendChild(c);
    return node;
  };

  function todayStr() {
    const d = new Date();
    return d.toISOString().slice(0, 10);
  }
  function daysAgoStr(n) {
    const d = new Date();
    d.setDate(d.getDate() - n);
    return d.toISOString().slice(0, 10);
  }
  function fmtHours(h) {
    if (h === null || h === undefined) return "—";
    const totalMin = Math.round(h * 60);
    const hh = Math.floor(totalMin / 60);
    const mm = totalMin % 60;
    if (hh === 0) return `${mm}min`;
    return `${hh}h ${mm}min`;
  }
  function fmtMinutes(min) {
    return fmtHours(min / 60);
  }
  function fmtTs(iso) {
    const d = new Date(iso);
    return d.toLocaleString("pt-BR", {
      day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
    });
  }
  function escapeHtml(s) {
    const div = document.createElement("div");
    div.textContent = s;
    return div.innerHTML;
  }

  function buildParams(extra = {}) {
    const p = new URLSearchParams();
    if (state.start) p.set("start", state.start);
    if (state.end) p.set("end", state.end);
    if (state.players.size) p.set("players", [...state.players].join(","));
    if (state.types.size) p.set("types", [...state.types].join(","));
    for (const [k, v] of Object.entries(extra)) p.set(k, v);
    return p.toString();
  }

  async function api(path, opts) {
    const res = await fetch(path, opts);
    if (!res.ok) {
      const body = await res.text().catch(() => "");
      throw new Error(`${res.status} ${res.statusText}: ${body}`);
    }
    return res.json();
  }

  // ---------------------------------------------------------------
  // Status + warnings
  // ---------------------------------------------------------------
  async function loadStatus() {
    try {
      const s = await api("/api/status");
      $("#logsPathLabel").textContent = `lendo de ${s.logs_dir}`;
      const dot = $("#statusDot");
      const text = $("#statusText");
      if (s.parser_warnings && s.parser_warnings.length) {
        dot.className = "dot warn";
        text.textContent = "atenção necessária";
      } else if (s.total_events === 0) {
        dot.className = "dot warn";
        text.textContent = "nenhum evento lido ainda";
      } else {
        dot.className = "dot ok";
        const range = s.date_min ? `${s.date_min} → ${s.date_max}` : "sem dados";
        text.textContent = `${s.total_events} eventos · ${range}`;
      }
      const warnBox = $("#warningsBox");
      if (s.parser_warnings && s.parser_warnings.length) {
        warnBox.hidden = false;
        warnBox.textContent = s.parser_warnings.join("\n");
      } else {
        warnBox.hidden = true;
      }
    } catch (e) {
      $("#statusDot").className = "dot warn";
      $("#statusText").textContent = "falha ao consultar a API";
    }
  }

  async function loadPlayers() {
    const data = await api("/api/players");
    state.allPlayers = data.players || [];
    renderPlayersDropdown();
  }

  // ---------------------------------------------------------------
  // Dropdowns (jogadores / tipos)
  // ---------------------------------------------------------------
  function renderPlayersDropdown() {
    const panel = $("#playersPanel");
    panel.innerHTML = "";
    if (state.allPlayers.length === 0) {
      panel.appendChild(el("div", { class: "dropdown-item", text: "nenhum jogador encontrado ainda" }));
    }
    for (const name of state.allPlayers) {
      const checkbox = el("input", { type: "checkbox" });
      checkbox.checked = state.players.has(name);
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) state.players.add(name); else state.players.delete(name);
        updateDropdownLabels();
        applyFilters();
      });
      const label = el("label", { class: "dropdown-item" }, [checkbox, el("span", { text: name })]);
      panel.appendChild(label);
    }
    updateDropdownLabels();
  }

  function renderTypesDropdown() {
    const panel = $("#typesPanel");
    panel.innerHTML = "";
    for (const t of TYPES) {
      const checkbox = el("input", { type: "checkbox" });
      checkbox.checked = state.types.has(t.id);
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) state.types.add(t.id); else state.types.delete(t.id);
        updateDropdownLabels();
        applyFilters();
      });
      const label = el("label", { class: "dropdown-item" }, [checkbox, el("span", { text: t.label })]);
      panel.appendChild(label);
    }
    updateDropdownLabels();
  }

  function updateDropdownLabels() {
    $("#playersCount").textContent = state.players.size ? `(${state.players.size})` : "";
    $("#playersToggle").firstChild.textContent = state.players.size
      ? [...state.players].slice(0, 2).join(", ") + (state.players.size > 2 ? "…" : "")
      : "todos ";
    $("#typesCount").textContent = state.types.size ? `(${state.types.size})` : "";
    $("#typesToggle").firstChild.textContent = state.types.size
      ? [...state.types].map((id) => TYPES.find((t) => t.id === id)?.label || id).slice(0, 2).join(", ") + (state.types.size > 2 ? "…" : "")
      : "todos ";
  }

  function setupDropdownToggles() {
    const pairs = [["#playersToggle", "#playersPanel"], ["#typesToggle", "#typesPanel"]];
    for (const [toggleSel, panelSel] of pairs) {
      $(toggleSel).addEventListener("click", (e) => {
        e.stopPropagation();
        const panel = $(panelSel);
        const willOpen = !panel.classList.contains("open");
        document.querySelectorAll(".dropdown-panel").forEach((p) => p.classList.remove("open"));
        if (willOpen) panel.classList.add("open");
      });
    }
    document.addEventListener("click", () => {
      document.querySelectorAll(".dropdown-panel").forEach((p) => p.classList.remove("open"));
    });
  }

  // ---------------------------------------------------------------
  // Filtros: datas rápidas + limpar
  // ---------------------------------------------------------------
  function setupDateInputs() {
    $("#startDate").addEventListener("change", (e) => {
      state.start = e.target.value || null;
      state.activeRange = null;
      syncRangeChips();
      applyFilters();
    });
    $("#endDate").addEventListener("change", (e) => {
      state.end = e.target.value || null;
      state.activeRange = null;
      syncRangeChips();
      applyFilters();
    });
  }

  function syncRangeChips() {
    document.querySelectorAll(".chip").forEach((c) => {
      c.classList.toggle("active", c.dataset.range === state.activeRange);
    });
  }

  function setupRangeChips() {
    document.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const range = chip.dataset.range;
        state.activeRange = range;
        if (range === "today") {
          state.start = state.end = todayStr();
        } else if (range === "7") {
          state.start = daysAgoStr(6);
          state.end = todayStr();
        } else if (range === "30") {
          state.start = daysAgoStr(29);
          state.end = todayStr();
        } else if (range === "all") {
          state.start = null;
          state.end = null;
        }
        $("#startDate").value = state.start || "";
        $("#endDate").value = state.end || "";
        syncRangeChips();
        applyFilters();
      });
    });
  }

  function setupClearFilters() {
    $("#clearFiltersBtn").addEventListener("click", () => {
      state.start = null;
      state.end = null;
      state.players.clear();
      state.types.clear();
      state.activeRange = null;
      $("#startDate").value = "";
      $("#endDate").value = "";
      renderPlayersDropdown();
      renderTypesDropdown();
      syncRangeChips();
      applyFilters();
    });
  }

  // ---------------------------------------------------------------
  // KPIs
  // ---------------------------------------------------------------
  async function loadKpis() {
    try {
      const s = await api(`/api/summary?${buildParams()}`);
      $("#kpiPlaytime").textContent = fmtHours(s.total_playtime_hours);
      $("#kpiPlayers").textContent = s.active_players;
      $("#kpiMessages").textContent = s.total_messages;
      $("#kpiAchievements").textContent = s.total_achievements;
      $("#kpiErrors").textContent = s.total_warnings_errors;
    } catch (e) {
      // silencioso: os paineis das abas ja mostram o erro com mais contexto
    }
  }

  // ---------------------------------------------------------------
  // Tabs
  // ---------------------------------------------------------------
  function setupTabs() {
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.activeTab = btn.dataset.tab;
        renderActiveTab();
      });
    });
  }

  function applyFilters() {
    loadKpis();
    renderActiveTab();
  }

  function renderActiveTab() {
    const renderers = {
      playtime: renderPlaytimeTab,
      chat: renderChatTab,
      achievements: renderAchievementsTab,
      startups: renderStartupsTab,
      events: renderEventsTab,
      links: renderLinksTab,
    };
    const fn = renderers[state.activeTab];
    const content = $("#tabContent");
    content.innerHTML = '<div class="empty-state"><p class="empty-detail">carregando…</p></div>';
    fn().catch((e) => {
      content.innerHTML = "";
      content.appendChild(
        el("div", { class: "empty-state" }, [
          el("p", { class: "empty-title", text: "Não deu pra carregar esses dados" }),
          el("p", { class: "empty-detail", text: String(e.message || e) }),
        ])
      );
    });
  }

  function emptyState(container, title, detail) {
    container.appendChild(
      el("div", { class: "empty-state" }, [
        el("p", { class: "empty-title", text: title }),
        el("p", { class: "empty-detail", text: detail }),
      ])
    );
  }

  // ---------------------------------------------------------------
  // Aba: tempo de jogo
  // ---------------------------------------------------------------
  async function renderPlaytimeTab() {
    const data = await api(`/api/playtime?${buildParams()}`);
    const content = $("#tabContent");
    content.innerHTML = "";

    const rankPanel = el("div", { class: "panel" }, [
      el("div", { class: "panel-header" }, [
        el("h2", { text: "Tempo por jogador" }),
        el("span", { class: "hint", text: `${data.ranking.length} jogadores no período` }),
      ]),
    ]);
    if (data.ranking.length === 0) {
      emptyState(rankPanel, "Nenhum tempo de jogo nesse período", "Tente ampliar o intervalo de datas ou limpar os filtros.");
    } else {
      const maxMin = Math.max(...data.ranking.map((r) => r.minutes), 1);
      for (const r of data.ranking) {
        rankPanel.appendChild(
          el("div", { class: "bar-row" }, [
            el("span", { class: "bar-name", text: r.player }),
            el("div", { class: "bar-track" }, [
              el("div", { class: "bar-fill", style: `width:${(r.minutes / maxMin) * 100}%` }),
            ]),
            el("span", { class: "bar-value", text: fmtMinutes(r.minutes) }),
          ])
        );
      }
    }
    content.appendChild(rankPanel);

    const sessPanel = el("div", { class: "panel" }, [
      el("div", { class: "panel-header" }, [
        el("h2", { text: "Sessões" }),
        el("span", { class: "hint", text: `${data.sessions.length} sessões` }),
      ]),
    ]);
    if (data.sessions.length === 0) {
      emptyState(sessPanel, "Sem sessões registradas", "Isso acontece se os logs não tiverem pares de entrada e saída no período.");
    } else {
      const table = el("table", {}, [
        el("thead", {}, [el("tr", {}, [
          el("th", { text: "Jogador" }), el("th", { text: "Início" }),
          el("th", { text: "Fim" }), el("th", { text: "Duração" }),
        ])]),
      ]);
      const tbody = el("tbody");
      for (const s of data.sessions.slice(0, 300)) {
        tbody.appendChild(el("tr", {}, [
          el("td", { text: s.player }),
          el("td", { class: "mono", text: fmtTs(s.start) }),
          el("td", { class: "mono", text: s.end ? fmtTs(s.end) : "ainda online" }),
          el("td", { class: "mono", text: fmtMinutes(s.minutes) }),
        ]));
      }
      table.appendChild(tbody);
      sessPanel.appendChild(table);
    }
    content.appendChild(sessPanel);
  }

  // ---------------------------------------------------------------
  // Aba: conversas
  // ---------------------------------------------------------------
  async function renderChatTab() {
    const data = await api(`/api/chat?${buildParams({ limit: 300 })}`);
    const content = $("#tabContent");
    content.innerHTML = "";

    const rankPanel = el("div", { class: "panel" }, [
      el("div", { class: "panel-header" }, [
        el("h2", { text: "Mensagens por jogador" }),
        el("span", { class: "hint", text: `${data.total_messages} mensagens no período` }),
      ]),
    ]);
    if (data.ranking.length === 0) {
      emptyState(rankPanel, "Nenhuma mensagem nesse período", "Tente ampliar o intervalo de datas ou limpar os filtros.");
    } else {
      const maxMsg = Math.max(...data.ranking.map((r) => r.messages), 1);
      for (const r of data.ranking) {
        rankPanel.appendChild(
          el("div", { class: "bar-row" }, [
            el("span", { class: "bar-name", text: r.player }),
            el("div", { class: "bar-track" }, [
              el("div", { class: "bar-fill", style: `width:${(r.messages / maxMsg) * 100}%` }),
            ]),
            el("span", { class: "bar-value", text: `${r.messages} msgs` }),
          ])
        );
      }
    }
    content.appendChild(rankPanel);

    const msgPanel = el("div", { class: "panel" }, [
      el("div", { class: "panel-header" }, [
        el("h2", { text: "Linha do chat" }),
        el("span", { class: "hint", text: data.total_messages > 300 ? "mostrando as 300 mais recentes" : "" }),
      ]),
    ]);
    if (data.messages.length === 0) {
      emptyState(msgPanel, "Sem mensagens para mostrar", "Ajuste os filtros de data ou jogador.");
    } else {
      for (const m of data.messages) {
        msgPanel.appendChild(
          el("div", { class: "chat-line" }, [
            el("span", { class: "chat-ts", text: fmtTs(m.ts) }),
            el("span", { class: "chat-player", text: m.player }),
            el("span", { class: "chat-text", text: m.text }),
          ])
        );
      }
    }
    content.appendChild(msgPanel);
  }

  // ---------------------------------------------------------------
  // Aba: conquistas
  // ---------------------------------------------------------------
  async function renderAchievementsTab() {
    const data = await api(`/api/achievements?${buildParams({ limit: 500 })}`);
    const content = $("#tabContent");
    content.innerHTML = "";
    const panel = el("div", { class: "panel" }, [
      el("div", { class: "panel-header" }, [
        el("h2", { text: "Conquistas, metas e desafios" }),
        el("span", { class: "hint", text: `${data.count} no período` }),
      ]),
    ]);
    if (data.achievements.length === 0) {
      emptyState(panel, "Nenhuma conquista nesse período", "Tente ampliar o intervalo de datas ou limpar os filtros.");
    } else {
      const table = el("table", {}, [
        el("thead", {}, [el("tr", {}, [
          el("th", { text: "Quando" }), el("th", { text: "Jogador" }),
          el("th", { text: "Tipo" }), el("th", { text: "Nome" }),
        ])]),
      ]);
      const tbody = el("tbody");
      for (const a of data.achievements) {
        tbody.appendChild(el("tr", {}, [
          el("td", { class: "mono", text: fmtTs(a.ts) }),
          el("td", { text: a.player }),
          el("td", {}, [el("span", { class: "tag tag-advancement", text: a.kind })]),
          el("td", { text: a.name }),
        ]));
      }
      table.appendChild(tbody);
      panel.appendChild(table);
    }
    content.appendChild(panel);
  }

  // ---------------------------------------------------------------
  // Aba: inicialização
  // ---------------------------------------------------------------
  async function renderStartupsTab() {
    const data = await api(`/api/startups?${(() => {
      const p = new URLSearchParams();
      if (state.start) p.set("start", state.start);
      if (state.end) p.set("end", state.end);
      return p.toString();
    })()}`);
    const content = $("#tabContent");
    content.innerHTML = "";
    const panel = el("div", { class: "panel" }, [
      el("div", { class: "panel-header" }, [
        el("h2", { text: "Tentativas de inicialização do servidor" }),
        el("span", { class: "hint", text: `${data.count} no período · ${data.failed_count} falharam` }),
      ]),
    ]);
    if (data.startups.length === 0) {
      emptyState(panel, "Nenhuma inicialização registrada nesse período", "Isso é esperado se o servidor não foi reiniciado nessas datas.");
    } else {
      for (const boot of data.startups) {
        const card = el("div", { class: "boot-card" }, [
          el("div", { class: "boot-head" }, [
            el("span", { class: `boot-status ${boot.success ? "ok" : "fail"}`, text: boot.success ? "iniciou" : "falhou" }),
            el("span", { class: "boot-meta", text: `${boot.file} · ${fmtTs(boot.start_ts)}${boot.seconds ? ` · pronto em ${boot.seconds}s` : ""}` }),
          ]),
        ]);
        if (!boot.success) {
          card.appendChild(el("p", { class: "empty-detail", style: "margin:0 0 6px;color:var(--err)", text: "O servidor não chegou a terminar de iniciar — o log acaba no meio do boot (provável crash) ou foi reiniciado logo em seguida." }));
        }
        if (boot.problems.length) {
          const list = el("ul", { class: "boot-problems" });
          for (const p of boot.problems) {
            list.appendChild(el("li", {}, [
              el("span", { class: `level-${p.level}`, text: `[${p.level}] ` }),
              document.createTextNode(p.message),
            ]));
          }
          card.appendChild(list);
        } else {
          card.appendChild(el("p", { class: "empty-detail", style: "margin:4px 0 0", text: "nenhum aviso ou erro nessa inicialização" }));
        }
        panel.appendChild(card);
      }
    }
    content.appendChild(panel);
  }

  // ---------------------------------------------------------------
  // Aba: eventos (lista bruta filtrável)
  // ---------------------------------------------------------------
  async function renderEventsTab() {
    const data = await api(`/api/events?${buildParams({ limit: 500 })}`);
    const content = $("#tabContent");
    content.innerHTML = "";
    const panel = el("div", { class: "panel" }, [
      el("div", { class: "panel-header" }, [
        el("h2", { text: "Eventos" }),
        el("span", { class: "hint", text: `${data.count} encontrados` }),
      ]),
    ]);
    if (data.events.length === 0) {
      emptyState(panel, "Nenhum evento com esses filtros", "Tente outro intervalo de datas, jogador ou tipo.");
    } else {
      const table = el("table", {}, [
        el("thead", {}, [el("tr", {}, [
          el("th", { text: "Quando" }), el("th", { text: "Tipo" }),
          el("th", { text: "Jogador" }), el("th", { text: "Mensagem" }),
        ])]),
      ]);
      const tbody = el("tbody");
      for (const ev of data.events) {
        const msg = ev.type === "chat" ? (ev.extra.text || "") : ev.message;
        tbody.appendChild(el("tr", {}, [
          el("td", { class: "mono", text: fmtTs(ev.ts) }),
          el("td", {}, [el("span", { class: `tag tag-${ev.type}`, text: ev.type })]),
          el("td", { text: ev.player || "—" }),
          el("td", { text: msg }),
        ]));
      }
      table.appendChild(tbody);
      panel.appendChild(table);
      if (data.count > data.events.length) {
        panel.appendChild(el("div", { class: "pagination-hint", text: `mostrando ${data.events.length} de ${data.count} — refine os filtros para ver outros` }));
      }
    }
    content.appendChild(panel);
  }

  // ---------------------------------------------------------------
  // Aba: links úteis
  // ---------------------------------------------------------------
  async function renderLinksTab() {
    const data = await api("/api/links");
    const content = $("#tabContent");
    content.innerHTML = "";
    const panel = el("div", { class: "panel" });

    const form = el("div", { class: "add-link-form" });
    const titleInput = el("input", { type: "text", placeholder: "título (ex: painel do servidor)" });
    const urlInput = el("input", { type: "text", placeholder: "https://…" });
    const addBtn = el("button", { class: "btn btn-primary", text: "Adicionar link" });
    addBtn.addEventListener("click", async () => {
      const title = titleInput.value.trim();
      const url = urlInput.value.trim();
      if (!title || !url) return;
      addBtn.disabled = true;
      try {
        await api("/api/links", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title, url }),
        });
        titleInput.value = "";
        urlInput.value = "";
        renderLinksTab();
      } finally {
        addBtn.disabled = false;
      }
    });
    form.appendChild(titleInput);
    form.appendChild(urlInput);
    form.appendChild(addBtn);
    panel.appendChild(form);

    const grid = el("div", { class: "links-grid" });
    if (data.links.length === 0) {
      emptyState(grid, "Nenhum link adicionado ainda", "Use o campo acima para guardar painéis, wikis ou qualquer link que você use com frequência.");
    } else {
      for (const link of data.links) {
        const card = el("div", { class: "link-card" }, [
          el("a", { href: link.url, target: "_blank", rel: "noopener", text: link.title }),
          el("span", { class: "link-url", text: link.url }),
        ]);
        const removeBtn = el("button", { class: "link-remove", title: "remover", text: "✕" });
        removeBtn.addEventListener("click", async () => {
          await api(`/api/links/${link.id}`, { method: "DELETE" });
          renderLinksTab();
        });
        card.appendChild(removeBtn);
        grid.appendChild(card);
      }
    }
    panel.appendChild(grid);
    content.appendChild(panel);
  }

  // ---------------------------------------------------------------
  // Boot
  // ---------------------------------------------------------------
  async function init() {
    setupDropdownToggles();
    setupDateInputs();
    setupRangeChips();
    setupClearFilters();
    setupTabs();
    renderTypesDropdown();

    $("#refreshBtn").addEventListener("click", async () => {
      const btn = $("#refreshBtn");
      btn.disabled = true;
      btn.textContent = "Atualizando…";
      try {
        await api("/api/refresh", { method: "POST" });
        await loadStatus();
        await loadPlayers();
        await loadKpis();
        await renderActiveTab();
      } finally {
        btn.disabled = false;
        btn.textContent = "Atualizar logs";
      }
    });

    await loadStatus();
    await loadPlayers();
    await loadKpis();
    renderActiveTab();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
