"""ASTU Study Companion - Streamlit entry point (AI study agent)."""
import json
from datetime import datetime, timezone

import pandas as pd
import streamlit as st
from sqlalchemy import func, select

from core import auth, config, db, rag, study
from core.agent import AgentStream, ToolCall, build_agent, stream_events
from core.db import Chat, Message, PDFDocument, User, session_scope
from core.tools import TOOL_LABELS, ToolContext

st.set_page_config(page_title=config.APP_NAME, page_icon="🎓", layout="wide")

STARTERS = [
    ("📂 What can you do?", "Which documents are available, and what can you help me with?"),
    ("✅ Quiz me", "Quiz me with 5 multiple-choice questions. Ask me which topic first."),
    ("🗓 Study plan", "Help me make a study plan for my upcoming exam."),
    ("📈 My progress", "Show my learning progress and tell me what to study next."),
]


@st.cache_resource(show_spinner="Starting up...")
def bootstrap() -> bool:
    db.init_db()
    auth.ensure_admin()
    return True


# ------------------------------------------------------------------ helpers
def sources_ui(sources: list[dict]):
    if not sources:
        return
    with st.expander(f"📚 Sources ({len(sources)})"):
        for s in sources:
            st.markdown(f"**{s['file']}** — page {s.get('page', '?')}")
            if s.get("snippet"):
                st.caption(s["snippet"] + "…")


def exports_ui(exports: list[dict], user_id: int, key: str):
    for ex in exports or []:
        got = study.get_note(user_id, ex["id"])
        if got:
            title, data = got
            st.download_button(f"📄 Download “{title}” (PDF)", data=data,
                               file_name=f"{title[:60]}.pdf", mime="application/pdf",
                               key=f"dl_{key}_{ex['id']}")


def list_chats(user_id: int):
    with session_scope() as s:
        rows = s.scalars(select(Chat).where(Chat.user_id == user_id)
                         .order_by(Chat.updated_at.desc()).limit(50)).all()
        return [(c.id, c.title) for c in rows]


def _payload(raw: str | None) -> dict:
    if not raw:
        return {"sources": [], "exports": []}
    data = json.loads(raw)
    if isinstance(data, list):  # older messages stored only the sources list
        return {"sources": data, "exports": []}
    return {"sources": data.get("sources", []), "exports": data.get("exports", [])}


def load_messages(chat_id: int, user_id: int):
    with session_scope() as s:
        chat = s.get(Chat, chat_id)
        if not chat or chat.user_id != user_id:  # ownership check
            return None
        return [{"role": m.role, "content": m.content, **_payload(m.sources)} for m in chat.messages]


def delete_chat(chat_id: int, user_id: int):
    with session_scope() as s:
        chat = s.get(Chat, chat_id)
        if chat and chat.user_id == user_id:
            s.delete(chat)


def messages_today(user_id: int) -> int:
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    with session_scope() as s:
        return s.scalar(
            select(func.count(Message.id)).join(Chat).where(
                Chat.user_id == user_id, Message.role == "user", Message.created_at >= start)
        ) or 0


def friendly_error(e: Exception) -> str:
    msg = str(e)
    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
        return "The AI service is busy or the free quota is used up. Please wait a minute and try again."
    if "404" in msg and "model" in msg.lower():
        return "The configured AI model is unavailable. Ask the administrator to update LLM_MODEL."
    return f"Sorry, something went wrong: {msg[:300]}"


# ------------------------------------------------------------------ auth UI
def login_screen():
    _, col, _ = st.columns([1, 1.4, 1])  # side columns create the empty margins

    with col:
        st.markdown(
            f"<h1 style='text-align:center;margin-bottom:0'>🎓 {config.APP_NAME}</h1>"
            "<p style='text-align:center;color:gray'>Your AI study agent: ask, quiz, plan and track "
            "your progress from ASTU documents.</p>",
            unsafe_allow_html=True,
        )
        tab_in, tab_up = st.tabs(["Log in", "Create account"])

        with tab_in:
            with st.form("login"):
                email = st.text_input("Email")
                pw = st.text_input("Password", type="password")
                if st.form_submit_button("Log in", width="stretch"):
                    user = auth.authenticate(email, pw)
                    if user:
                        st.session_state.user = user
                        st.session_state.chat_id = None
                        st.session_state.view = "chat"
                        st.rerun()
                    else:
                        st.error("Invalid email or password.")

        with tab_up:
            with st.form("register"):
                name = st.text_input("Full name")
                email = st.text_input("Email", key="reg_email")
                pw = st.text_input("Password (min 8 characters)", type="password", key="reg_pw")
                pw2 = st.text_input("Confirm password", type="password")
                if st.form_submit_button("Create account", width="stretch"):
                    if pw != pw2:
                        st.error("Passwords do not match.")
                    else:
                        try:
                            st.session_state.user = auth.register_user(name, email, pw)
                            st.session_state.chat_id = None
                            st.session_state.view = "chat"
                            st.rerun()
                        except ValueError as e:
                            st.error(str(e))


def logout():
    for k in ("user", "chat_id", "view", "pending_prompt"):
        st.session_state.pop(k, None)
    st.rerun()


# ------------------------------------------------------------------ sidebar
def sidebar(user: dict):
    with st.sidebar:
        st.markdown(f"### 🎓 {config.APP_NAME}")
        st.caption(f"{user['name']} · {user['role']}")

        labels = {"chat": "💬 Chat", "study": "📚 Study space", "admin": "🛠 Admin"}
        views = ["chat", "study"] + (["admin"] if user["role"] == "admin" else [])
        cur = st.session_state.get("view", "chat")
        st.session_state.view = st.radio(
            "Section", views, index=views.index(cur) if cur in views else 0,
            format_func=labels.get, label_visibility="collapsed")

        if st.button("➕ New chat", width="stretch", type="primary"):
            st.session_state.chat_id = None
            st.session_state.view = "chat"
            st.rerun()

        st.divider()
        for cid, title in list_chats(user["id"]):
            c1, c2 = st.columns([5, 1])
            is_cur = cid == st.session_state.get("chat_id")
            if c1.button(title[:40], key=f"open_{cid}", width="stretch",
                         type="primary" if is_cur else "secondary"):
                st.session_state.chat_id = cid
                st.session_state.view = "chat"
                st.rerun()
            if c2.button("🗑", key=f"del_{cid}", help="Delete chat"):
                delete_chat(cid, user["id"])
                if is_cur:
                    st.session_state.chat_id = None
                st.rerun()

        st.divider()
        if st.button("Log out", width="stretch"):
            logout()


# ------------------------------------------------------------------ chat view
def chat_view(user: dict):
    chat_id = st.session_state.get("chat_id")
    history = load_messages(chat_id, user["id"]) if chat_id else []
    if history is None:
        st.session_state.chat_id, history = None, []

    if not history:
        st.title("What would you like to study today?")
        st.caption("I can explain topics, summarize chapters, make quizzes, solve problems step by step, "
                   "plan your studies, track progress and export notes as PDF.")
        cols = st.columns(len(STARTERS))
        for col, (label, text) in zip(cols, STARTERS):
            if col.button(label, width="stretch"):
                st.session_state.pending_prompt = text
                st.rerun()

    for i, m in enumerate(history):
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m["role"] == "assistant":
                sources_ui(m["sources"])
                exports_ui(m["exports"], user["id"], f"{chat_id}_{i}")

    prompt = st.chat_input("Ask, request a quiz, a summary, a study plan…")
    if not prompt:
        prompt = st.session_state.pop("pending_prompt", None)
    if not prompt:
        return

    if messages_today(user["id"]) >= config.DAILY_MESSAGE_LIMIT:
        st.warning(f"Daily limit of {config.DAILY_MESSAGE_LIMIT} messages reached. Try again tomorrow.")
        return

    new_chat = chat_id is None
    with session_scope() as s:
        if new_chat:
            chat = Chat(user_id=user["id"], title=prompt.strip()[:60])
            s.add(chat)
            s.flush()
            chat_id = chat.id
        s.add(Message(chat_id=chat_id, role="user", content=prompt))
    st.session_state.chat_id = chat_id

    with st.chat_message("user"):
        st.markdown(prompt)

    ctx = ToolContext(user_id=user["id"], user_name=user["name"])
    with st.chat_message("assistant"):
        status = st.status("Thinking…", expanded=False)
        placeholder = st.empty()
        current, used = "", []
        try:
            agent = build_agent(ctx)
            for ev in stream_events(agent, prompt, history):
                if isinstance(ev, ToolCall):
                    label = TOOL_LABELS.get(ev.tool_name, ev.tool_name)
                    used.append(label)
                    status.update(label=f"{label}…")
                    status.write(label)
                    current = ""            # text before a tool call is just "thinking out loud"
                    placeholder.empty()
                elif isinstance(ev, AgentStream):
                    current = ev.response
                    placeholder.markdown(current + " ▌")
            answer = current.strip() or "I couldn't produce an answer. Please try again."
            placeholder.markdown(answer)
            status.update(label="Used: " + ", ".join(dict.fromkeys(used)) if used else "Answered",
                          state="complete", expanded=False)
        except Exception as e:  # keep the UI alive on API / DB hiccups
            status.update(label="Error", state="error")
            st.error(friendly_error(e))
            return

    payload = {"sources": ctx.sources, "exports": ctx.exports, "tools": used}
    with session_scope() as s:
        s.add(Message(chat_id=chat_id, role="assistant", content=answer,
                      sources=json.dumps(payload, ensure_ascii=False)))
        s.get(Chat, chat_id).updated_at = datetime.now(timezone.utc)
    st.rerun()  # reload from DB: sidebar title, sources and download buttons


# ------------------------------------------------------------------ study space
def study_space(user: dict):
    uid = user["id"]
    st.title("📚 My study space")
    t_prog, t_plans, t_notes, t_mem = st.tabs(
        ["📈 Progress", "🗓 Study plans", "📒 Saved notes", "🧠 Memory"])

    with t_prog:
        r = study.progress_report(uid)
        done = [t for t in r["topics"] if t["status"] == "completed"]
        avg = round(sum(q["pct"] for q in r["quizzes"]) / len(r["quizzes"])) if r["quizzes"] else None
        c1, c2, c3 = st.columns(3)
        c1.metric("Topics completed", len(done))
        c2.metric("Quizzes taken", len(r["quizzes"]))
        c3.metric("Average score", f"{avg}%" if avg is not None else "–")

        if r["quiz_summary"]:
            st.subheader("Quiz performance by topic")
            df = pd.DataFrame(r["quiz_summary"]).set_index("topic")
            st.bar_chart(df["avg_pct"], y_label="Average score (%)")
            st.subheader("Score trend")
            st.line_chart(pd.DataFrame({"score %": [q["pct"] for q in r["quizzes"]]}))
        if r["weak_areas"] or r["weak_topics"]:
            st.subheader("⚠️ Needs attention")
            for w, n in r["weak_areas"]:
                st.write(f"- {w} (missed {n}×)")
            for t in r["weak_topics"]:
                st.write(f"- {t}: latest quiz below {study.WEAK_THRESHOLD}%")
        if r["topics"]:
            st.subheader("Topics")
            st.dataframe([{"topic": t["topic"], "course": t["course"], "status": t["status"],
                           "updated": t["updated"].strftime("%d %b %Y")} for t in r["topics"]],
                         width="stretch", hide_index=True)
        if not r["topics"] and not r["quizzes"]:
            st.info("Nothing tracked yet. Ask the assistant to quiz you or say “I finished chapter 2”.")

    with t_plans:
        plans = study.list_plans(uid)
        if not plans:
            st.info("No saved plans. Ask: “Make me a 2-week study plan for my exam”.")
        for p in plans:
            with st.expander(f"{p['title']}" + (f" · target {p['target_date']}" if p["target_date"] else "")):
                st.markdown(p["content"])
                if st.button("Delete plan", key=f"dp_{p['id']}"):
                    study.delete_plan(uid, p["id"])
                    st.rerun()

    with t_notes:
        notes = study.list_notes(uid)
        if not notes:
            st.info("No notes yet. Ask: “Export my notes on chapter 3 as a PDF”.")
        for n in notes:
            c1, c2, c3 = st.columns([5, 3, 1])
            c1.markdown(f"📄 **{n['title']}**")
            c2.caption(n["created"].strftime("%d %b %Y"))
            got = study.get_note(uid, n["id"])
            if got:
                c2.download_button("Download", got[1], file_name=f"{n['title'][:60]}.pdf",
                                   mime="application/pdf", key=f"nd_{n['id']}")
            if c3.button("🗑", key=f"dn_{n['id']}"):
                study.delete_note(uid, n["id"])
                st.rerun()

    with t_mem:
        st.caption("Facts the assistant remembers to personalize help. Tell it “remember that…” to add more.")
        mem = study.list_memories(uid)
        if not mem:
            st.info("Nothing remembered yet.")
        for m in mem:
            c1, c2 = st.columns([8, 1])
            c1.write(f"🧠 {m['fact']}")
            if c2.button("🗑", key=f"dm_{m['id']}"):
                study.delete_memory(uid, m["id"])
                st.rerun()


# ------------------------------------------------------------------ admin view
def admin_view(user: dict):
    st.title("🛠 Admin panel")
    tab_docs, tab_users = st.tabs(["Documents", "Users"])

    with tab_docs:
        files = st.file_uploader("Upload PDF documents", type="pdf", accept_multiple_files=True)
        if files and st.button("Process & add to knowledge base", type="primary"):
            for f in files:
                with st.status(f"Processing {f.name}…", expanded=False) as status:
                    try:
                        r = rag.ingest_pdf(f.getvalue(), f.name, user["id"])
                        status.update(label=f"✅ {f.name}: {r['pages']} pages, {r['chunks']} chunks",
                                      state="complete")
                    except Exception as e:
                        status.update(label=f"❌ {f.name}: {e}", state="error")

        st.subheader("Knowledge base")
        with session_scope() as s:
            docs = s.scalars(select(PDFDocument).order_by(PDFDocument.created_at.desc())).all()
            rows = [(d.id, d.filename, d.pages, d.chunks, d.created_at) for d in docs]
        if not rows:
            st.info("No documents yet. Upload PDFs above.")
        for did, name, pages, chunks, created in rows:
            c1, c2, c3 = st.columns([6, 3, 1])
            c1.markdown(f"📄 **{name}**")
            c2.caption(f"{pages} pages · {chunks} chunks · {created:%Y-%m-%d}")
            if c3.button("🗑", key=f"deldoc_{did}", help="Remove from knowledge base"):
                rag.delete_document(did)
                st.rerun()

    with tab_users:
        with session_scope() as s:
            users = s.scalars(select(User).order_by(User.created_at.desc())).all()
            st.metric("Registered users", len(users))
            st.dataframe(
                [{"name": u.name, "email": u.email, "role": u.role,
                  "joined": u.created_at.strftime("%Y-%m-%d")} for u in users],
                width="stretch", hide_index=True)


# ------------------------------------------------------------------ main
try:
    bootstrap()
except Exception as e:
    st.error(f"Startup failed: {e}")
    st.info("Check DATABASE_URL and other secrets (see README.md).")
    st.stop()

user = st.session_state.get("user")
if not user:
    login_screen()
else:
    sidebar(user)
    view = st.session_state.get("view", "chat")
    if view == "admin" and user["role"] == "admin":
        admin_view(user)
    elif view == "study":
        study_space(user)
    else:
        chat_view(user)
