# 🎓 ASTU Study Companion

A RAG chatbot: admins upload PDFs, students ask questions, answers come **only** from those documents (with page-level sources).

**Stack:** Streamlit · LlamaIndex · PostgreSQL + pgvector (Supabase) · Gemini (default) or OpenAI

Everything runs online. The app server stores nothing on disk:

| Data | Where |
|---|---|
| Users, chats, messages, document list | Postgres (Supabase) |
| PDF chunks + embeddings | Same Postgres, pgvector table |
| LLM / embeddings | Google Gemini API (or OpenAI) |
| App | Streamlit Community Cloud / Render / Railway / HF Spaces |

## Features
- Register / login / logout (bcrypt, roles: `user`, `admin`)
- New chat, open old chats, delete chats; follow-up questions use chat history
- Streaming answers with source file + page
- Admin panel: upload many PDFs, duplicate detection, delete documents (vectors removed too), user list
- Daily per-user question limit (protects your API quota)

## Deploy (about 15 minutes)

### 1. Database — Supabase (free)
1. Create a project at supabase.com.
2. *Project Settings → Database → Connection string → Session pooler* (port 5432). Copy it; it is your `DATABASE_URL`.
3. The `vector` extension is enabled automatically on first run (or: Database → Extensions → enable `vector`).

### 2. LLM key — Google AI Studio (free tier)
Create an API key at aistudio.google.com → `GOOGLE_API_KEY`.
(Prefer OpenAI? set `LLM_PROVIDER=openai` and `OPENAI_API_KEY`.)

### 3. Push to GitHub
```bash
git init && git add . && git commit -m "ASTU Study Companion"
git remote add origin https://github.com/<you>/astu-study-companion.git
git push -u origin main
```
Keep the repo private if you like; `.gitignore` already excludes secrets.

### 4. Host the app — Streamlit Community Cloud
1. share.streamlit.io → *New app* → pick the repo, main file `app.py`.
2. *Advanced settings → Secrets*: paste the contents of `.streamlit/secrets.toml.example` with your real values.
3. Deploy. On first start tables are created and the admin account is seeded from `ADMIN_EMAIL` / `ADMIN_PASSWORD`.

**Render / Railway / HF Spaces (Docker):** use the included `Dockerfile` and set the same values as environment variables.

### 5. Use it
Log in as admin → **Admin → Upload PDFs → Process**. Students register and start asking.

## Configuration
| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | – | required |
| `LLM_PROVIDER` | `gemini` | `gemini` or `openai` |
| `GOOGLE_API_KEY` / `OPENAI_API_KEY` | – | one is required |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | – | seeds the first admin |
| `ALLOWED_EMAIL_DOMAIN` | empty | e.g. `astu.edu.et` to limit sign-ups |
| `DAILY_MESSAGE_LIMIT` | 100 | per user |
| `LLM_MODEL`, `EMBED_MODEL`, `EMBED_DIM` | per provider | **changing embeddings means re-uploading PDFs** |
| `TOP_K`, `CHUNK_SIZE`, `CHUNK_OVERLAP` | 5, 800, 150 | retrieval tuning |

## Notes & next steps
- Scanned (image-only) PDFs have no text; run OCR first (e.g. `ocrmypdf`).
- Login lasts for the browser tab session; a full page refresh signs the user out. For persistent login add cookie-based sessions (e.g. `streamlit-authenticator` or a cookie component).
- Add email verification / password reset (e.g. via Resend or Supabase Auth) before opening to the public.
- If a library API changes, pin the versions in `requirements.txt` after your first successful deploy (`pip freeze`).
- Supabase *transaction* pooler (port 6543) can break asyncpg prepared statements; use the session pooler or direct connection.
