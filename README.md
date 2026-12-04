<div align="center">

# ◈ Agenza Research Agent

**Ask a broad question. A team of AI agents plans it, researches the web, writes a cited report, and reviews its own work.**

`Next.js` · `FastAPI` · `LangGraph` · `Server-Sent Events` · `Railway` · `Vercel`

</div>

---

## 📑 Table of contents

1. [What it does](#-what-it-does)
2. [Big picture](#-big-picture)
3. [The multi-agent workflow](#-the-multi-agent-workflow)
4. [One run, step by step](#-one-run-step-by-step)
5. [The four agents](#-the-four-agents)
6. [Shared state](#-shared-state-the-notebook)
7. [Live streaming protocol](#-live-streaming-protocol-sse)
8. [How the UI draws the workflow](#-how-the-ui-draws-the-workflow)
9. [Safety rails](#-safety-rails)
10. [Project structure](#-project-structure)
11. [Run it locally](#-run-it-locally)
12. [Deploy](#-deploy)
13. [Troubleshooting](#-troubleshooting)

---

## ✨ What it does

You type a broad question such as *"Compare electric cars in India"*. Instead of one big model call, the work is split between four specialised agents, each with **one job**:

| Agent | Icon | Job |
|---|---|---|
| **Planner** | 🧭 | Splits the question into 3–5 focused sub-questions |
| **Researcher** | 🔎 | Searches the web and reads pages to answer **one** sub-question |
| **Writer** | ✍️ | Combines all findings into a report with numbered citations |
| **Critic** | 🧐 | Fact-checks the draft and can send it back for a rewrite |

The web UI shows every step live: the plan, each search, each source, the draft, and the review, so you can watch the agents think instead of staring at a spinner.

---

## 🗺 Big picture

```mermaid
flowchart LR
    U(["👤 User"]) --> FE

    subgraph Vercel["☁️ Vercel"]
        FE["Next.js frontend<br/>React UI"]
    end

    subgraph Railway["🚂 Railway"]
        API["FastAPI<br/>GET /api/research"]
        G["LangGraph<br/>multi-agent graph"]
        API --> G
    end

    FE <-- "Server-Sent Events<br/>(live progress)" --> API

    G --> LLM["🧠 LLMs<br/>Groq · Gemini · Mistral<br/>auto-fallback"]
    G --> WEB["🌐 Tavily search<br/>+ page reader"]
```

- The **frontend** opens one long-lived HTTP connection (an `EventSource`) to the backend.
- The **backend** runs the agent graph and pushes an event every time an agent finishes.
- The **graph** calls language models for thinking and web tools for facts.

---

## 🔀 The multi-agent workflow

The agents are wired together as a **LangGraph** state machine. It has two decision points that create loops.

```mermaid
flowchart TD
    S(["▶ START"]) --> P["🧭 Planner<br/><i>break question into sub-questions</i>"]
    P --> R["🔎 Researcher<br/><i>answer ONE sub-question</i>"]
    R --> D1{"More sub-questions<br/>left?"}
    D1 -- "yes → next one" --> R
    D1 -- "no" --> W["✍️ Writer<br/><i>write cited report</i>"]
    W --> C["🧐 Critic<br/><i>check draft vs. notes</i>"]
    C --> D2{"Verdict?"}
    D2 -- "revise<br/>(max 1 time)" --> W
    D2 -- "pass" --> E(["🏁 END → final report"])

    style P fill:#eef,stroke:#4f46e5
    style R fill:#eef,stroke:#4f46e5
    style W fill:#eef,stroke:#4f46e5
    style C fill:#eef,stroke:#4f46e5
```

**Two loops, both bounded:**

| Loop | Trigger | Limit |
|---|---|---|
| **Research loop** | More sub-questions remain | One pass per sub-question (max **5**) |
| **Revision loop** | Critic says `revise` | At most **1** rewrite |

Because both loops are capped, a run can never spin forever or burn unlimited API credits.

---

## 🪜 One run, step by step

Here is what happens for the question **"How does mRNA vaccine technology work?"**

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant UI as Next.js UI
    participant API as FastAPI
    participant AG as LangGraph agents
    participant LLM as LLM
    participant Web as Tavily / web

    User->>UI: types question, clicks Research
    UI->>API: GET /api/research?question=...  (EventSource)
    API->>AG: start graph

    rect rgb(238,238,255)
    Note over AG,LLM: 🧭 Planning
    AG->>LLM: "split this into sub-questions"
    LLM-->>AG: ["How does it trigger immunity?", ...5 items]
    AG-->>API: step: planner
    API-->>UI: SSE event (plan)
    end

    loop for each sub-question
        rect rgb(236,248,240)
        Note over AG,Web: 🔎 Research
        AG->>LLM: "answer this sub-question, use tools"
        LLM-->>AG: tool call: web_search("...")
        AG->>Web: search
        Web-->>AG: titles, URLs, snippets
        LLM-->>AG: tool call: read_webpage(url)
        AG->>Web: fetch page text
        Web-->>AG: readable text
        LLM-->>AG: findings + SOURCES: urls
        AG-->>API: step: researcher
        API-->>UI: SSE event (findings, tools, sources)
        end
    end

    rect rgb(255,247,230)
    Note over AG,LLM: ✍️ Writing
    AG->>LLM: findings + numbered sources
    LLM-->>AG: draft with [1] [2] citations
    AG-->>UI: step: writer
    end

    rect rgb(253,238,238)
    Note over AG,LLM: 🧐 Review
    AG->>LLM: draft + notes → "pass or revise?"
    LLM-->>AG: {"verdict": "pass"}
    AG-->>UI: step: critic
    end

    API-->>UI: SSE event: report (final Markdown)
    UI-->>User: report with clickable citation chips
```

### In plain words

1. **You ask.** The UI opens a streaming connection to the backend.
2. **Planning.** The Planner turns one vague question into 3–5 specific, searchable sub-questions.
3. **Research.** For each sub-question, the Researcher runs a small tool loop (up to 3 rounds): search the web, read promising pages, then write short findings and list its sources.
4. **Source check.** Only URLs that a tool *actually returned* are kept. A URL the model invented is silently dropped.
5. **Writing.** The Writer receives all findings. Every distinct URL has been given a number, so it can cite claims as `[1]`, `[2]`.
6. **Review.** The Critic compares the draft with the research notes. Unsupported claims or missing angles trigger one rewrite.
7. **Delivery.** The final Markdown report appears, and the `## Sources` list is built by code, so every link is real.

---

## 🧩 The four agents

### 🧭 Planner
- **Input:** the user's question.
- **Output:** a JSON array of sub-questions (capped at 5).
- **Fallback:** if the model returns something unusable, the original question becomes the single sub-question.

### 🔎 Researcher
Runs once per sub-question with two tools:

| Tool | What it does |
|---|---|
| `web_search(query)` | Tavily search → titles, URLs, snippets |
| `read_webpage(url)` | Downloads a page and extracts the readable text |

```mermaid
flowchart LR
    A["Sub-question"] --> B["LLM decides"]
    B -- "needs facts" --> C["call tool"]
    C --> D["tool result"]
    D --> B
    B -- "has enough<br/>or 3 rounds used" --> E["findings + SOURCES"]
```

If the model is still asking for tools after 3 rounds, it is forced to answer using what it already gathered.

### ✍️ Writer
- Turns all findings into a structured report with `[n]` citations.
- On a second pass it also receives the Critic's feedback and the previous draft.
- The final `## Sources` section is **generated by code**, never by the model.

### 🧐 Critic
Checks three things: does the draft answer the question, is every claim cited, and does it claim anything the notes don't support. It replies with JSON:

```json
{ "verdict": "pass", "feedback": "" }
```

If the reply can't be parsed, the run defaults to `pass` instead of looping.

---

## 📓 Shared state (the notebook)

All agents read from and write to one shared `ResearchState`:

| Field | Written by | Meaning |
|---|---|---|
| `question` | start | The user's question |
| `sub_questions` | Planner | The plan |
| `current` | Planner / Researcher | Index of the sub-question being researched |
| `findings` | Researcher | List that each pass **appends** to: question, summary, sources, tools used |
| `draft` | Writer | Report body |
| `report` | Writer | Draft + generated Sources section |
| `drafts` | Writer | How many drafts have been written |
| `verdict` | Critic | `pass` or `revise` |
| `critique` | Critic | Feedback handed back to the Writer |

---

## 📡 Live streaming protocol (SSE)

The backend sends one `data:` line per event. Three event types exist:

```jsonc
// 1) A node finished. `data` is structured so the UI can draw it nicely.
{
  "type": "step",
  "node": "researcher",
  "detail": "Researched: How are mRNA vaccines made? (4 source(s))",
  "t": 17.4,                      // seconds since the run started
  "data": {
    "question": "How are mRNA vaccines made?",
    "summary": "…findings…",
    "sources": ["https://…", "https://…"],
    "tools": [
      { "name": "web_search",   "arg": "mRNA vaccine manufacturing", "ok": true },
      { "name": "read_webpage", "arg": "https://…",                  "ok": true }
    ]
  }
}

// 2) The final answer
{ "type": "report", "text": "# Markdown report…" }

// 3) Something went wrong (generic message; details stay in server logs)
{ "type": "error", "message": "Something went wrong while researching." }
```

`data` by node:

| `node` | `data` contents |
|---|---|
| `planner` | `sub_questions` |
| `researcher` | `question`, `summary`, `sources`, `tools` |
| `writer` | `draft` (number), `words` |
| `critic` | `verdict`, `feedback` |

---

## 🎨 How the UI draws the workflow

The frontend does **not** receive "stage = active" messages. It receives raw step events and *derives* the picture from them (`src/lib/workflow.js`). This keeps the backend simple.

```mermaid
stateDiagram-v2
    [*] --> Planning
    Planning --> Researching: plan received
    Researching --> Researching: finding N of M received
    Researching --> Writing: all sub-questions done
    Writing --> Reviewing: draft received
    Reviewing --> Writing: verdict = revise (once)
    Reviewing --> Finished: verdict = pass
    Finished --> [*]: report event
```

**Rules the UI follows:**

| Situation | What the UI shows |
|---|---|
| No plan yet | Planner is *active* |
| Plan received, fewer findings than sub-questions | Researcher *active*; next un-answered sub-question pulses |
| One finding per sub-question | Researcher *done*, Writer *active* |
| Draft received, no review yet | Critic *active* |
| Review says `revise` | Writer *active* again + a "revision" note |
| Review says `pass` (or no revisions left) | Everything *done*, waiting for the report |
| Connection drops / user clicks Stop | The current stage turns red ("halted") |

**What each part of the screen shows**

```mermaid
flowchart TB
    subgraph Screen["Research page"]
        A["Run header<br/>question + status pill"]
        B["Stats bar<br/>time · searches · pages · sources · revisions"]
        C["Pipeline graph<br/>Planner → Researcher → Writer → Critic"]
        D["Stage timeline<br/>1 Planning · 2 Research · 3 Writing · 4 Review"]
        E["Citations panel<br/>numbered sources + which sub-questions used them"]
        F["Final report<br/>clickable [n] citation chips"]
        A --> B --> C --> D --> E --> F
    end
```

---

## 🛡 Safety rails

| Protection | Where | Why |
|---|---|---|
| `MAX_SUB_QUESTIONS = 5` | `agent.py` | Bounds cost and time |
| `MAX_TOOL_ROUNDS = 3` | `agent.py` | A single sub-question can't loop forever |
| `MAX_REVISIONS = 1` | `agent.py` | Critic can't cause endless rewrites |
| `recursion_limit = 60` | `agent.py` | Hard stop on the whole graph |
| URL allow-list | `agent.py` | Only URLs a tool really returned can be cited |
| Code-built Sources list | `agent.py` | The model cannot invent links in the final report |
| Tools never raise | `tools.py` | A failing page becomes information, not a crash |
| Question length 5–500 chars | `app.py` | Input validation |
| Generic error messages | `app.py` | Internal details and keys never reach the browser |
| CORS allow-list | `app.py` | Only your frontend origin can call the API |
| Markdown rendered as React elements | `Markdown.js` | No `dangerouslySetInnerHTML`; web content is untrusted |
| LLM fallback + key cooldowns | `llm.py` | A rate-limited or bad key switches to the next candidate |

---

## 📁 Project structure

```
agenza/
├── app.py                 FastAPI app: /health and /api/research (SSE)
├── agent.py               LangGraph graph: planner, researcher, writer, critic
├── prompts.py             The system prompt for each agent
├── tools.py               web_search (Tavily) and read_webpage
├── llm.py                 Model setup with automatic fallback across providers
├── key_pool.py            API key rotation and rate-limit cooldowns
├── main.py                Command-line version of the agent
├── requirements.txt
├── tests/                 Offline tests using a scripted fake LLM
│
└── frontend/
    └── src/
        ├── app/
        │   ├── page.js            Page layout, wires everything together
        │   ├── layout.js
        │   └── globals.css        All styling (light + dark theme)
        ├── hooks/
        │   └── useResearch.js     Opens the EventSource, collects steps
        ├── lib/
        │   └── workflow.js        Turns step events into stage states
        └── components/
            ├── SearchForm.js      Input, example chips, Stop button
            ├── RunSummary.js      Stats bar
            ├── WorkflowGraph.js   Planner → Researcher → Writer → Critic
            ├── Stages.js          The four detailed stage cards
            ├── SourcesPanel.js    Numbered citations
            ├── Report.js          Final report + copy/download
            └── Markdown.js        Safe Markdown renderer + citation chips
```

---

## 💻 Run it locally

### 1. Backend

```bash
# from the project root
python -m venv .venv
.venv\Scripts\activate            # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt

# create a .env file (see variables below), then:
uvicorn app:app --reload          # → http://localhost:8000
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev                       # → http://localhost:3000
```

### 3. Environment variables

**Backend (`.env` locally, Railway → Variables in production)**

| Variable | Example | Purpose |
|---|---|---|
| `GROQ_API_KEY_1` | `gsk_…` | LLM key (add `_2`, `_3` … for rotation) |
| `GROQ_MODEL_1` | `llama-3.3-70b-versatile` | Model paired with the key |
| `GEMINI_API_KEY` / `GEMINI_MODEL_1` | `gemini-2.5-flash` | Optional fallback provider |
| `MISTRAL_API_KEY` | `…` | Optional fallback provider |
| `TAVILY_API_KEY_1` | `tvly-…` | Web search |
| `FRONTEND_ORIGINS` | `https://agenza-research.vercel.app` | Allowed browser origins, comma-separated |

**Frontend (`frontend/.env.local` locally, Vercel → Environment Variables in production)**

| Variable | Example | Purpose |
|---|---|---|
| `NEXT_PUBLIC_API_URL` | `https://agenza-production-4bce75a8.up.railway.app` | Where the backend lives |

> `NEXT_PUBLIC_*` variables are baked in at **build time**. After changing one on Vercel, trigger a **redeploy**.

### 4. Run the tests

```bash
pytest
```

The tests use a scripted fake LLM and fake tools, so they run offline and instantly.

### 5. Command-line mode

```bash
python main.py "compare electric cars in India" --out report.md
```

---

## 🚀 Deploy

```mermaid
flowchart LR
    GH["GitHub repo<br/>git push"] --> RW["Railway<br/>backend service"]
    GH --> VC["Vercel<br/>frontend (root: frontend/)"]
    RW -- "public URL" --> ENV["NEXT_PUBLIC_API_URL"]
    ENV --> VC
    VC -- "its URL" --> CORS["FRONTEND_ORIGINS"]
    CORS --> RW
```

1. **Backend on Railway**
   - Deploy the repo root. Start command: `uvicorn app:app --host 0.0.0.0 --port $PORT`.
   - Add the backend variables from the table above.
   - Generate a public domain and check `https://<your-domain>/health` returns `{"status":"ok"}`.
2. **Frontend on Vercel**
   - Set the **Root Directory** to `frontend`.
   - Add `NEXT_PUBLIC_API_URL` pointing to the Railway domain.
3. **Connect them**
   - Put the Vercel URL into `FRONTEND_ORIGINS` on Railway (no trailing slash).
   - Redeploy both.

**Deploy order when the API changes:** backend first, then frontend.

---

## 🧯 Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| UI says *"Lost connection to the backend"* | Browser blocked by **CORS**, backend down, or still waking up | Set `FRONTEND_ORIGINS` to your exact Vercel URL; open `/health`; check the browser console |
| Vercel build: *Module not found: `@/lib/workflow`* | File missing, or name has the wrong **case** (`Workflow.js` vs `workflow.js`) | Rename with `git mv`; Linux builds are case-sensitive, Windows is not |
| Page loads but stage cards show little detail | Frontend deployed without the new backend | Redeploy the backend (it adds the structured `data` field) |
| "Something went wrong while researching" | Server-side exception | Read the Railway **Deploy Logs** (details are logged there, not sent to the browser) |
| Searches fail | `TAVILY_API_KEY_1` missing | Add it in Railway Variables |
| Every request fails or is slow | LLM key invalid or rate-limited | Check `GROQ_API_KEY_*` / `GEMINI_API_KEY`; add more keys or providers |
| `git push` rejected | Remote has commits you don't | `git pull --rebase origin main`, then push |
| First request after idle is slow | Railway wakes the service | Wait ~10 s, or disable sleeping |

---

<div align="center">

**Planner → Researcher → Writer → Critic**
*Small agents, one job each, bounded loops, verifiable sources.*

</div>
