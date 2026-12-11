"""ASTU Study Companion - Streamlit entry point."""
import json
from datetime import datetime, timezone

import streamlit as st
from sqlalchemy import func, select

from core import auth, config, db, rag
from core.db import Chat, Message, PDFDocument, User, session_scope

st.set_page_config(page_title=config.APP_NAME, page_icon="🎓", layout="wide")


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
            st.caption(s.get("snippet", "") + "…")


def list_chats(user_id: int):
    with session_scope() as s:
        rows = s.scalars(select(Chat).where(Chat.user_id == user_id)
                         .order_by(Chat.updated_at.desc()).limit(50)).all()
        return [(c.id, c.title) for c in rows]


def load_messages(chat_id: int, user_id: int):
    with session_scope() as s:
        chat = s.get(Chat, chat_id)
        if not chat or chat.user_id != user_id:  # ownership check
            return None
        return [{"role": m.role, "content": m.content,
                 "sources": json.loads(m.sources) if m.sources else []}
                for m in chat.messages]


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


# ------------------------------------------------------------------ auth UI
def login_screen():
    _, col, _ = st.columns([1, 1.4, 1])  # side columns create the empty margins

    with col:
        st.markdown(
            f"<h1 style='text-align:center;margin-bottom:0'>🎓 {config.APP_NAME}</h1>"
            "<p style='text-align:center;color:gray'>Ask questions about ASTU documents "
            "and get answers with sources.</p>",
            unsafe_allow_html=True,
        )
        tab_in, tab_up = st.tabs(["Log in", "Create account"])

        with tab_in:
            with st.form("login"):
                email = st.text_input("Email")
                pw = st.text_input("Password", type="password")
                if st.form_submit_button("Log in", use_container_width=True):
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
                if st.form_submit_button("Create account", use_container_width=True):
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
    for k in ("user", "chat_id", "view"):
        st.session_state.pop(k, None)
    st.rerun()


# ------------------------------------------------------------------ sidebar
def sidebar(user: dict):
    with st.sidebar:
        st.markdown(f"### 🎓 {config.APP_NAME}")
        st.caption(f"{user['name']} · {user['role']}")

        if user["role"] == "admin":
            st.session_state.view = st.radio(
                "Section", ["chat", "admin"], horizontal=True,
                format_func=lambda v: "💬 Chat" if v == "chat" else "🛠 Admin",
                index=0 if st.session_state.get("view", "chat") == "chat" else 1)

        if st.button("➕ New chat", use_container_width=True, type="primary"):
            st.session_state.chat_id = None
            st.session_state.view = "chat"
            st.rerun()

        st.divider()
        for cid, title in list_chats(user["id"]):
            c1, c2 = st.columns([5, 1])
            is_cur = cid == st.session_state.get("chat_id")
            if c1.button(title[:40], key=f"open_{cid}", use_container_width=True,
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
        if st.button("Log out", use_container_width=True):
            logout()


# ------------------------------------------------------------------ chat view
def chat_view(user: dict):
    chat_id = st.session_state.get("chat_id")
    history = load_messages(chat_id, user["id"]) if chat_id else []
    if history is None:
        st.session_state.chat_id, history = None, []

    if not history:
        st.title("What would you like to know?")
        st.caption("I answer from the official documents uploaded by ASTU administrators.")

    for m in history:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m["role"] == "assistant":
                sources_ui(m["sources"])

    prompt = st.chat_input("Ask anything about ASTU documents…")
    if not prompt:
        return

    if messages_today(user["id"]) >= config.DAILY_MESSAGE_LIMIT:
        st.warning(f"Daily limit of {config.DAILY_MESSAGE_LIMIT} questions reached. Try again tomorrow.")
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

    with st.chat_message("assistant"):
        try:
            engine = rag.build_chat_engine([{"role": m["role"], "content": m["content"]} for m in history])
            with st.spinner("Searching documents…"):
                response = engine.stream_chat(prompt)
            answer = st.write_stream(response.response_gen)
            sources = rag.format_sources(response.source_nodes)
            sources_ui(sources)
        except Exception as e:  # keep the UI alive on API / DB hiccups
            st.error(f"Sorry, something went wrong: {e}")
            return

    with session_scope() as s:
        s.add(Message(chat_id=chat_id, role="assistant", content=answer,
                      sources=rag.dumps(sources)))
        s.get(Chat, chat_id).updated_at = datetime.now(timezone.utc)
    st.rerun()  # refresh sidebar (new chat title / ordering)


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
                use_container_width=True, hide_index=True)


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
    if user["role"] == "admin" and st.session_state.get("view") == "admin":
        admin_view(user)
    else:
        chat_view(user)
