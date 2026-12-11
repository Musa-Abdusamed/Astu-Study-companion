# 🎓 ASTU Study Companion

An **AI study agent** for **Adama Science and Technology University (ASTU)**. Administrators upload official PDF documents (course modules, curricula, regulations, handbooks). Students chat with an agent that explains topics, summarizes chapters, creates quizzes, solves problems step by step, plans studies, tracks progress and exports notes as PDF. Course answers are grounded in the uploaded documents and cite the source file and page.

**Live app:** `https://<your-app-name>.streamlit.app`
**Repository:** https://github.com/Musa-Abdusamed/Astu-Study-companion

---

## ✨ Features

**AI agent tools (21)**

| Skill | Tools |
|---|---|
| Learn | `explain_topic`, `summarize_chapter` (topic or exact page range), `explain_calculation_steps`, `generate_flashcards` |
| Practice | `generate_practice_questions`, `generate_mcqs` (hidden answer key), `check_quiz_answers` (auto-grades and records the score) |
| Search | `search_uploaded_documents`, `list_documents`, `web_search` (Tavily or DuckDuckGo) |
| Plan and track | `save_study_plan`, `list_study_plans`, `update_topic_status`, `record_quiz_score`, `get_learning_progress` (completed topics, quiz scores, weak areas), `get_today` |
| Remember | `remember_about_user`, `list_memories`, `forget_memory` (long-term memory, plus per-chat history) |
| Export | `export_study_notes` (PDF with download button) |
| Utility | `calculator` (safe, exact arithmetic) |

**For students**
- Register, log in and log out
- **Study space**: progress dashboard, saved study plans, saved PDF notes, memory manager
- Start a new chat, reopen previous chats, delete chats
- Ask anything about the uploaded documents in natural language
- Streaming answers with **source file + page** for every claim
- Follow-up questions understand earlier messages in the same chat
- Replies in the same language the student writes in

**For administrators**
- Upload one or many PDFs from the browser
- Automatic text extraction, chunking, embedding and indexing
- Duplicate-file detection (SHA-256)
- Delete a document (its vectors are removed too)
- View registered users

**Production-ready**
- Everything runs online; the app server stores nothing on disk
- Passwords hashed with bcrypt, role-based access (`user` / `admin`)
- Users can only open their own chats
- Daily per-user question limit to protect API quota
- Optional restriction of sign-ups to a university email domain

---

## 🧱 Tech Stack

| Layer | Technology |
|---|---|
| UI | [Streamlit](https://streamlit.io) |
| RAG + agent framework | [LlamaIndex](https://www.llamaindex.ai) (`FunctionAgent` workflow, tool calling) |
| Database + vector store | PostgreSQL with `pgvector` (hosted on [Supabase](https://supabase.com)) |
| ORM | SQLAlchemy 2.0 |
| LLM & embeddings | Google Gemini (default) or OpenAI |
| PDF parsing / export | pypdf / reportlab |
| Web search | Tavily API (optional) or DuckDuckGo (`ddgs`) |
| Auth | bcrypt |
| Hosting | Streamlit Community Cloud (or any Docker host) |

---

## 🏗 Architecture

```
                ┌────────────────────────────┐
                │   Streamlit app (app.py)   │
                │  login · chat · admin UI   │
                └─────────────┬──────────────┘
                              │
        ┌─────────────────────┼─────────────────────┐
        │                     │                     │
  core/auth.py           core/db.py            core/rag.py
  bcrypt, roles      users, chats, study data  ingest + retrieval
                                                     │
                                  core/agent.py ── core/tools.py ── core/study.py
                                  FunctionAgent     21 tools          progress, plans,
                                  + streaming       (bound per user)  memory, notes
        │              documents tables              │
        └──────────────┬──────────┘                  │
                       ▼                              ▼
              ┌──────────────────┐         ┌───────────────────┐
              │ Supabase Postgres│◄────────│ pgvector table    │
              │ (relational data)│         │ (chunks+embeddings)│
              └──────────────────┘         └─────────┬─────────┘
                                                     │
                                           ┌─────────▼─────────┐
                                           │ Gemini / OpenAI   │
                                           │ embeddings + LLM  │
                                           └───────────────────┘
```

### How the agent works

1. The student's message and the last 10 messages of the chat go to a LlamaIndex `FunctionAgent` (Gemini tool calling).
2. The agent decides which tools to call (for example search the PDFs, then build a quiz). Each tool is created per request and bound to the logged-in user, so users can never see each other's data.
3. Document tools return retrieved passages plus task instructions; the agent writes the final answer with citations.
4. Quiz answer keys stay in the database, hidden from the chat until the student answers. Grading is automatic and the score is added to the progress record.
5. Text streams live to the UI while a status line shows which tools are running.

### How ingestion works

1. **Ingestion (admin):** PDF → text per page → split into ~800-character chunks → embedded → stored in pgvector with `file_name`, `page` and `document_id` metadata.
2. **Question (student):** the question and recent chat history are condensed into a standalone query → the top-K most similar chunks are retrieved → the LLM answers using only that context.
3. **Grounding:** the system prompt forbids outside knowledge. If the context has no answer, the assistant says it could not find it in the documents.
4. **Citations:** retrieved chunks are shown under each answer as sources.

---

## 📁 Project Structure

```
astu-study-companion/
├── app.py                      # Streamlit UI (login, agent chat, study space, admin)
├── core/
│   ├── __init__.py
│   ├── config.py               # Settings from secrets / environment variables
│   ├── db.py                   # SQLAlchemy models and engine
│   ├── auth.py                 # Registration, login, admin seeding
│   ├── rag.py                  # PDF ingestion, vector store, retrieval
│   ├── agent.py                # LlamaIndex FunctionAgent + streaming wrapper
│   ├── tools.py                # The 21 agent tools
│   ├── study.py                # Progress, plans, memory, quizzes, notes services
│   └── pdf_export.py           # Markdown -> PDF (reportlab)
├── .streamlit/
│   ├── config.toml             # Streamlit server/theme settings
│   └── secrets.toml            # LOCAL secrets (git-ignored, never committed)
├── requirements.txt
├── packages.txt                # system packages for Streamlit Cloud (PDF fonts)
├── Dockerfile
├── .gitignore
└── README.md
```

---

## 🚀 Run Locally

The app uses the same online services as production (Supabase and Gemini), so you only need your keys.

```bash
# 1. Clone
git clone https://github.com/Musa-Abdusamed/Astu-Study-companion.git
cd Astu-Study-companion

# 2. Virtual environment
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

# 3. Install
pip install -r requirements.txt

# 4. Create .streamlit/secrets.toml (see Configuration below)

# 5. Run
streamlit run app.py
```

Open **http://localhost:8501**.

---

## ⚙️ Configuration

Create `.streamlit/secrets.toml` locally. On Streamlit Cloud paste the same content into **App settings → Secrets**. With Docker, set them as environment variables.

```toml
DATABASE_URL   = "postgresql://postgres.PROJECTREF:PASSWORD@aws-0-REGION.pooler.supabase.com:5432/postgres"
LLM_PROVIDER   = "gemini"
LLM_MODEL      = "gemini-3.5-flash-lite"
GOOGLE_API_KEY = "your-google-ai-studio-key"
ADMIN_EMAIL    = "admin@astu.edu.et"
ADMIN_PASSWORD = "a-strong-password"
```

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | – | **Required.** Supabase *Session pooler* URI (port 5432). Encode special characters in the password (`#` → `%23`, `@` → `%40`). |
| `LLM_PROVIDER` | `gemini` | `gemini` or `openai` |
| `GOOGLE_API_KEY` | – | Required for Gemini |
| `OPENAI_API_KEY` | – | Required for OpenAI |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | – | Seeds the first administrator on startup |
| `LLM_MODEL` | provider default | Chat model name (must support function calling) |
| `TAVILY_API_KEY` | empty | Optional. Better web search ([tavily.com](https://tavily.com), free tier). Without it DuckDuckGo is used. |
| `AGENT_MAX_STEPS` | `10` | Maximum tool-calling steps per question |
| `EMBED_MODEL`, `EMBED_DIM` | provider default | **Changing these requires re-uploading all PDFs** |
| `ALLOWED_EMAIL_DOMAIN` | empty | e.g. `astu.edu.et` to restrict sign-ups |
| `DAILY_MESSAGE_LIMIT` | `100` | Questions per user per day |
| `TOP_K` | `5` | Chunks retrieved per question |
| `CHUNK_SIZE`, `CHUNK_OVERLAP` | `800`, `150` | Chunking parameters |
| `VECTOR_TABLE` | `astu_chunks` | pgvector table name |

> 🔒 **Never commit secrets.** `.streamlit/secrets.toml` and `.env` are in `.gitignore`. Use only placeholders in any file that is uploaded to GitHub.

---

## ☁️ Deployment (Streamlit Community Cloud)

1. **Database:** create a free Supabase project. In **Connect → Session pooler**, copy the URI and put your password in it.
2. **LLM key:** create an API key at [aistudio.google.com](https://aistudio.google.com).
3. **GitHub:** push this repository (without secrets).
4. **Deploy:** at [share.streamlit.io](https://share.streamlit.io) choose **Create app**, select the repository, branch `main`, main file `app.py`.
5. **Secrets:** under *Advanced settings → Secrets*, paste your configuration. Choose Python 3.12.
6. Click **Deploy**. Tables are created and the admin account is seeded on first start.

To update the app: `git add . && git commit -m "update" && git push`. Streamlit redeploys automatically.

**Docker hosts (Render, Railway, Hugging Face Spaces):** use the included `Dockerfile` and set the configuration as environment variables.

---

## 📖 Usage

**Administrator**
1. Log in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`.
2. Open **🛠 Admin** in the sidebar.
3. Upload PDFs and click **Process & add to knowledge base**.
4. Remove outdated documents with the 🗑 button.

**Student: example requests**
- "Explain random variables like I'm a beginner"
- "Summarize pages 20 to 45 of the probability book"
- "Quiz me with 5 MCQs on conditional probability" → answer `1B 2D 3A…` → get graded
- "Solve this step by step: …"
- "Make me a 2-week study plan, my exam is on 28 December"
- "I finished chapter 3" / "What are my weak areas?"
- "Export my notes on chapter 3 as a PDF"
- "Search the web for …"
- "Remember that I am a 3rd-year Software Engineering student"

Open **📚 Study space** for your progress dashboard, plans, PDF notes and memory. Expand **📚 Sources** under an answer to see the file and page.

---

## 🛡 Security Notes

- Passwords are stored as bcrypt hashes, never in plain text.
- Agent tools are bound to the logged-in user; progress, plans, notes and memory are never shared across users.
- Chat access is checked against the logged-in user on every load.
- Secrets live only in Streamlit Secrets / environment variables.
- GitHub push protection is enabled by default and blocks commits that contain API keys. Rotate any key that was ever exposed.
- Add email verification and password reset before opening registration to the public.

---

## 🧰 Troubleshooting

| Problem | Cause and fix |
|---|---|
| `DATABASE_URL is not set` | Secrets file is missing or misnamed. It must be `.streamlit/secrets.toml` (not `.example`). Restart after editing. |
| `could not translate host name` | You used the *Direct* connection (IPv6 only). Use the **Session pooler** URI. |
| `password authentication failed` | Wrong password, or special characters not percent-encoded. |
| `429 RESOURCE_EXHAUSTED` while uploading | Gemini free tier allows 100 embedding requests per minute. Upload one PDF at a time and wait, or enable billing. |
| `404 NOT_FOUND ... model no longer available` | Set `LLM_MODEL` to a current Gemini model name from Google AI Studio and fully restart the app. |
| `429` / "AI service is busy" in chat | The agent makes several model calls per question. On the free tier wait a minute, lower `AGENT_MAX_STEPS`, or enable billing. |
| Web search says unavailable | DuckDuckGo may block cloud servers. Add a free `TAVILY_API_KEY`. |
| PDF shows boxes instead of symbols | `packages.txt` must contain `fonts-dejavu-core` (Streamlit Cloud). |
| "No extractable text found" | The PDF is a scan. Run OCR (for example `ocrmypdf`) first. |
| Logged out after refreshing the page | Known limitation: sessions last for the browser tab. See the roadmap. |

---

## 🗺 Roadmap

- [ ] Persistent login (cookie-based sessions)
- [ ] OCR for scanned PDFs
- [ ] Email verification and password reset
- [ ] Admin tools: promote, deactivate and reset users
- [x] AI agent with 21 tools (quizzes, plans, progress, memory, PDF export, web search)
- [ ] Support for DOCX and PPTX uploads
- [ ] Per-course document collections and filtered search
- [ ] Answer feedback (👍 / 👎) and usage analytics

---

## 📄 License

Choose a license for your project (for example MIT) and add a `LICENSE` file.

---

Built for ASTU students and staff.
