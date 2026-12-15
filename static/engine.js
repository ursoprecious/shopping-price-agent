/* 엔진 고르기 — 10개 화면에 똑같이 들어 있습니다 (원본: 포트폴리오\공통\engine.js).
   두 가지로 씁니다.
     ① 화면에 이미 <select id="engine"> · <select id="model"> 이 있으면 EnginePicker.mount() 가 그 둘을 채웁니다.
     ② 없으면 <div id="enginePicker"></div> 자리에 '엔진 · 모델' 고르기를 새로 그립니다.
   엔진: 로컬 Ollama · OpenAI · Gemini · Claude. 키가 없는 엔진은 회색으로 보이고 고를 수 없습니다 (.env 에 키를 넣으면 켜짐).
   고른 값은 이 브라우저에 기억합니다. 요청 보낼 때 EnginePicker.value() → {engine, model}. */
(function () {
  const KEY = "engine-choice";
  const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  let DATA = null, engSel = null, modSel = null, noteEl = null, onChange = null;

  function saved() { try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) { return {}; } }
  function save(v) { try { localStorage.setItem(KEY, JSON.stringify(v)); } catch (e) { /* 저장 못 해도 동작 */ } }
  function eng(id) { return DATA.engines.find(e => e.id === id); }

  function fillModels(prefer) {
    const e = eng(engSel.value);
    const models = e.models.length ? e.models : [e.default];
    const pick = models.includes(prefer) ? prefer :
      (e.id === "ollama" ? (models.find(m => m.startsWith("gemma3:4b")) || models[0]) : e.default);
    modSel.innerHTML = models.map(m => `<option ${m === pick ? "selected" : ""}>${esc(m)}</option>`).join("");
    noteEl.textContent = (e.ready ? "" : "⚠ " + e.why + " · ") + e.note;
    noteEl.classList.toggle("ep-warn", e.id !== "ollama");
  }

  function value() {
    if (!engSel || !DATA) return {engine: "ollama", model: ""};
    return {engine: engSel.value, model: modSel.value};
  }

  function changed() {
    save(value());
    if (onChange) onChange(value());
  }

  function style() {
    if (document.getElementById("ep-style")) return;
    const st = document.createElement("style");
    st.id = "ep-style";
    st.textContent = ".ep{display:grid;grid-template-columns:1fr 1fr;gap:8px}.ep label{display:block;font-size:13px;color:var(--sub,#666);margin:8px 0 3px}" +
      ".ep select{width:100%}.ep-note{grid-column:1/-1;font-size:12px;color:var(--sub,#666);margin-top:4px}.ep-note.ep-warn{color:var(--warn-ink,#7a5600)}";
    document.head.appendChild(st);
  }

  async function mount(opts) {
    opts = opts || {};
    onChange = opts.onChange || null;
    style();
    engSel = document.getElementById("engine");
    modSel = document.getElementById("model");
    if (engSel && modSel) {  // ① 화면에 있던 고르기를 그대로 씀
      noteEl = document.createElement("div");
      noteEl.className = "ep-note";
      const ed = engSel.closest("div"), md = modSel.closest("div");
      // 둘이 한 줄(div)에 함께 있으면 그 줄 아래, 아니면 모델 고르기 바로 아래에 안내 글 (카드 밖으로 나가지 않게)
      (ed && ed === md ? md : modSel).insertAdjacentElement("afterend", noteEl);
    } else {  // ② 새로 그림
      const root = document.getElementById(opts.id || "enginePicker");
      if (!root) return null;
      root.classList.add("ep");
      root.innerHTML = '<div><label for="engine">엔진</label><select id="engine"></select></div>' +
        '<div><label for="model">모델</label><select id="model"></select></div><div class="ep-note"></div>';
      engSel = root.querySelector("#engine");
      modSel = root.querySelector("#model");
      noteEl = root.querySelector(".ep-note");
    }
    try {
      DATA = await (await fetch("/api/engines")).json();
    } catch (e) {
      noteEl.textContent = "엔진 목록을 읽지 못했습니다";
      return null;
    }
    const s = saved();
    const first = [s.engine, DATA.default, "ollama"].find(id => id && eng(id) && eng(id).ready) || "ollama";
    engSel.innerHTML = DATA.engines.map(e =>
      `<option value="${e.id}" ${e.ready ? "" : "disabled"} ${e.id === first ? "selected" : ""}>${esc(e.name)}${e.ready ? "" : " — 키 없음"}</option>`).join("");
    fillModels(s.engine === first ? s.model : "");
    engSel.onchange = () => { fillModels(""); changed(); };
    modSel.onchange = changed;
    if (onChange) onChange(value());
    return DATA;
  }

  /* 상태 줄용 한 마디: "Ollama 켜짐 · API 키: Claude · Gemini" */
  function summary() {
    if (!DATA) return "";
    const short = {openai: "OpenAI", gemini: "Gemini", claude: "Claude"};
    const keys = DATA.engines.filter(e => e.id !== "ollama" && e.ready).map(e => short[e.id]);
    return (eng("ollama").ready ? "Ollama 켜짐" : "Ollama 꺼짐") + " · API 키: " + (keys.length ? keys.join(" · ") : "없음");
  }

  window.EnginePicker = {mount, value, summary};
})();
