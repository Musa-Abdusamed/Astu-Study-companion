"""Agent tools. Each tool is bound to ONE logged-in user through a ToolContext."""
import ast
import json
import math
import operator
import re
from dataclasses import dataclass, field

import requests
from llama_index.core.schema import MetadataMode
from llama_index.core.settings import Settings
from llama_index.core.tools import FunctionTool
from sqlalchemy import select, text

from . import config, rag, study
from .db import PDFDocument, get_engine, session_scope
from .pdf_export import build_pdf


@dataclass
class ToolContext:
    user_id: int
    user_name: str = ""
    sources: list = field(default_factory=list)   # citations gathered during this turn
    exports: list = field(default_factory=list)   # [{"id":..,"title":..}] PDFs created this turn

    def add_sources(self, items: list[dict]) -> None:
        seen = {(s["file"], s["page"]) for s in self.sources}
        for it in items:
            if (it["file"], it["page"]) not in seen:
                self.sources.append(it)
                seen.add((it["file"], it["page"]))


# ------------------------------------------------------------------ helpers
def _complete(prompt: str) -> str:
    rag.init_models()
    return Settings.llm.complete(prompt).text


def _search(ctx: ToolContext, query: str, k: int) -> str:
    nodes = rag.get_index().as_retriever(similarity_top_k=k).retrieve(query)
    if not nodes:
        return ""
    ctx.add_sources(rag.format_sources(nodes))
    parts = []
    for i, n in enumerate(nodes, 1):
        md = n.node.metadata
        body = n.node.get_content(metadata_mode=MetadataMode.NONE)
        parts.append(f"[{i}] {md.get('file_name')} - page {md.get('page')}\n{body}")
    return "\n\n".join(parts)


def _task(ctx: ToolContext, query: str, k: int, instruction: str) -> str:
    passages = _search(ctx, query, k)
    if not passages:
        return ("NO_RESULTS: nothing relevant was found in the uploaded documents. Tell the student, "
                "and offer to search the web instead.")
    return (f"TASK: {instruction}\n\nSOURCE PASSAGES (use only these for course facts, cite file and page):\n"
            f"{passages}")


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
        ast.FloorDiv: operator.floordiv, ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {n: getattr(math, n) for n in (
    "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "log", "log10", "log2", "exp",
    "factorial", "comb", "perm", "floor", "ceil", "radians", "degrees", "gcd")}
_FUNCS.update({"abs": abs, "round": round, "min": min, "max": max})
_CONSTS = {"pi": math.pi, "e": math.e}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.Name) and node.id in _CONSTS:
        return _CONSTS[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(b) > 1000 or abs(a) > 1e100):
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        args = [_eval(a) for a in node.args]
        if node.func.id in ("factorial", "comb", "perm") and any(abs(a) > 1000 for a in args):
            raise ValueError("number too large")
        return _FUNCS[node.func.id](*args)
    raise ValueError("unsupported expression")


def safe_calculate(expression: str) -> str:
    expr = expression.replace("^", "**").replace("×", "*").replace("÷", "/").strip()
    try:
        result = _eval(ast.parse(expr, mode="eval"))
    except ZeroDivisionError:
        return "Error: division by zero"
    except Exception as e:
        return f"Error: could not evaluate ({e}). Use numbers, + - * / ** %, and functions like sqrt, log, sin."
    if isinstance(result, float):
        result = float(f"{result:.12g}")
    return str(result)


def _parse_json(raw: str):
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    start, end = raw.find("{"), raw.rfind("}")
    return json.loads(raw[start:end + 1])


# ------------------------------------------------------------------ tool factory
def build_tools(ctx: ToolContext) -> list[FunctionTool]:
    uid = ctx.user_id

    # ---- documents ----------------------------------------------------
    def list_documents() -> str:
        """List the PDF documents available in the knowledge base."""
        with session_scope() as s:
            docs = s.scalars(select(PDFDocument).order_by(PDFDocument.filename)).all()
            rows = [f"- {d.filename} ({d.pages} pages)" for d in docs]
        return "\n".join(rows) or "No documents have been uploaded yet."

    def search_uploaded_documents(query: str, max_results: int = 5) -> str:
        """Search the uploaded university PDFs and return the most relevant passages with file name and page."""
        passages = _search(ctx, query, max(1, min(int(max_results), 10)))
        return passages or "NO_RESULTS: nothing relevant was found in the uploaded documents."

    def explain_topic(topic: str, level: str = "beginner") -> str:
        """Explain a topic using the uploaded documents. level: beginner, intermediate or advanced."""
        return _task(ctx, topic, 6,
                     f"Explain '{topic}' for a {level} student: plain language, define key terms, one worked "
                     "example, and a 2-line recap.")

    def summarize_chapter(topic_or_chapter: str, document_name: str = "",
                          start_page: int = 0, end_page: int = 0) -> str:
        """Summarize a chapter or section. Give document_name with start_page and end_page for an exact page range
        (pages count inside that uploaded file), or only a topic to summarize the best-matching passages."""
        instruction = ("Write a structured summary: main ideas, key definitions, important formulas, examples "
                       "and 3-5 takeaways. Keep it concise.")
        if document_name and start_page and end_page >= start_page:
            end_page = min(end_page, start_page + 40)  # cap size
            sql = text(f'''SELECT text, metadata_->>'file_name' AS f, metadata_->>'page' AS p
                           FROM public."data_{config.VECTOR_TABLE}"
                           WHERE metadata_->>'file_name' ILIKE :f
                             AND CAST(metadata_->>'page' AS INTEGER) BETWEEN :a AND :b
                           ORDER BY CAST(metadata_->>'page' AS INTEGER), id''')
            with get_engine().connect() as conn:
                rows = conn.execute(sql, {"f": f"%{document_name}%", "a": start_page, "b": end_page}).all()
            if rows:
                body, size = [], 0
                for r in rows:
                    size += len(r.text)
                    if size > 30000:
                        break
                    body.append(f"[{r.f} - page {r.p}]\n{r.text}")
                ctx.add_sources([{"file": rows[0].f, "page": f"{start_page}-{end_page}", "snippet": ""}])
                return (f"TASK: {instruction}\n\nSOURCE PASSAGES (pages {start_page}-{end_page}):\n"
                        + "\n\n".join(body))
            return "NO_RESULTS: no text found for that document and page range. Check list_documents."
        return _task(ctx, topic_or_chapter, 12, instruction)

    # ---- study content generators -----------------------------------------
    def generate_practice_questions(topic: str, count: int = 5, difficulty: str = "medium") -> str:
        """Create open-ended practice questions (short answer / problem solving) on a topic."""
        return _task(ctx, topic, 6,
                     f"Write {int(count)} {difficulty} practice questions on '{topic}' (mix of short-answer and "
                     "problem-solving). After the questions add an 'Answer key' with brief model answers and "
                     "page references. Offer to check the student's answers.")

    def generate_mcqs(topic: str, count: int = 5, difficulty: str = "medium") -> str:
        """Create a multiple-choice quiz (A-D). The answer key is stored privately; the student answers, then
        call check_quiz_answers with the returned quiz id."""
        n = max(1, min(int(count), 15))
        passages = _search(ctx, topic, 8)
        if not passages:
            return "NO_RESULTS: nothing relevant in the uploaded documents to build a quiz from."
        prompt = (
            f"Create {n} {difficulty} multiple-choice questions about '{topic}' using ONLY the passages below.\n"
            'Return ONLY JSON: {"questions":[{"q":"...","options":{"A":"..","B":"..","C":"..","D":".."},'
            '"answer":"A","explanation":"..","subtopic":"short label"}]}\n'
            "Exactly 4 options, one correct answer, plausible distractors.\n\nPASSAGES:\n" + passages)
        quiz = None
        for _ in range(2):
            try:
                quiz = _parse_json(_complete(prompt))
                qs = quiz["questions"]
                assert qs and all(len(q["options"]) == 4 and q["answer"] in "ABCD" for q in qs)
                break
            except Exception:
                quiz = None
        if not quiz:
            return "ERROR: could not build the quiz. Tell the student to try again."
        quiz_id = study.save_quiz(uid, topic, json.dumps(quiz, ensure_ascii=False))
        lines = [f"Quiz #{quiz_id} on {topic} - {len(quiz['questions'])} questions.",
                 "Show these questions EXACTLY as written. Do not reveal answers. Ask the student to reply "
                 "like '1B 2D 3A'.", ""]
        for i, q in enumerate(quiz["questions"], 1):
            lines.append(f"{i}. {q['q']}")
            lines += [f"   {k}) {v}" for k, v in q["options"].items()]
            lines.append("")
        return "\n".join(lines)

    def check_quiz_answers(quiz_id: int, answers: str) -> str:
        """Grade the student's answers for a quiz made by generate_mcqs (for example '1B 2D 3A') and record the score."""
        quiz = study.get_quiz(uid, int(quiz_id))
        if not quiz:
            return "ERROR: quiz not found."
        qs = json.loads(quiz["payload"])["questions"]
        pairs = re.findall(r"(\d+)\s*[-:.)]?\s*([A-Da-d])\b", answers)
        given = {int(n): a.upper() for n, a in pairs}
        if not given:
            letters = re.findall(r"[A-Da-d]", answers)
            if len(letters) == len(qs):
                given = {i + 1: l.upper() for i, l in enumerate(letters)}
        if not given:
            return "ERROR: could not read the answers. Ask the student to reply like '1B 2D 3A'."
        score, weak, report = 0, [], []
        for i, q in enumerate(qs, 1):
            mine = given.get(i, "-")
            if mine == q["answer"]:
                score += 1
                report.append(f"Q{i}: correct ({mine})")
            else:
                weak.append(q.get("subtopic", ""))
                report.append(f"Q{i}: wrong - student {mine}, correct {q['answer']}. {q['explanation']}")
        study.record_quiz(uid, quiz["topic"], score, len(qs), ",".join(w for w in weak if w))
        pct = round(100 * score / len(qs))
        return (f"SCORE: {score}/{len(qs)} ({pct}%) - saved to the student's progress.\n" + "\n".join(report)
                + "\nPresent the result kindly, explain mistakes briefly, and suggest what to review.")

    def explain_calculation_steps(problem: str) -> str:
        """Solve and explain a calculation or numerical problem step by step, using formulas from the documents."""
        return _task(ctx, problem, 5,
                     f"Solve step by step: {problem}\nState the formula(s) used, define each symbol, show every "
                     "step with numbers, use the calculator tool for arithmetic, and give the final answer with "
                     "units. Finish with a quick sanity check.")

    def generate_flashcards(topic: str, count: int = 8) -> str:
        """Create question/answer flashcards for memorizing a topic."""
        return _task(ctx, topic, 6,
                     f"Make {int(count)} flashcards on '{topic}' as a list: Q: ... / A: ... (short and precise).")

    def calculator(expression: str) -> str:
        """Evaluate a math expression exactly, e.g. '(5*9.81)/2', 'sqrt(144)', 'factorial(5)', 'log10(1000)', 'comb(10,3)'."""
        return safe_calculate(expression)

    # ---- web ---------------------------------------------------------------
    def web_search(query: str, max_results: int = 5) -> str:
        """Search the web for information that is NOT in the uploaded documents or for current events. Cite the links."""
        n = max(1, min(int(max_results), 8))
        key = config.get("TAVILY_API_KEY")
        try:
            if key:
                r = requests.post("https://api.tavily.com/search", timeout=25,
                                  headers={"Authorization": f"Bearer {key}"},
                                  json={"query": query, "max_results": n})
                r.raise_for_status()
                hits = [(x["title"], x["url"], x.get("content", "")) for x in r.json().get("results", [])]
            else:
                from ddgs import DDGS
                hits = [(x["title"], x["href"], x["body"]) for x in DDGS().text(query, max_results=n)]
        except Exception as e:
            return f"ERROR: web search failed ({type(e).__name__}). Tell the student it is unavailable right now."
        if not hits:
            return "NO_RESULTS from the web."
        return "WEB RESULTS (label the answer 'From the web' and cite links):\n" + "\n\n".join(
            f"- {t}\n  {u}\n  {b[:400]}" for t, u, b in hits)

    # ---- planning, progress, memory ---------------------------------------
    def get_today() -> str:
        """Get today's date (needed for study plans and deadlines)."""
        return study.today_str()

    def save_study_plan(title: str, plan_markdown: str, target_date: str = "") -> str:
        """Save a study plan (markdown with a schedule) for the student. target_date is the exam/deadline, optional."""
        pid = study.add_plan(uid, title, plan_markdown, target_date)
        return f"Study plan saved (id {pid}). The student can open it later in 'Study space > Study plans'."

    def list_study_plans() -> str:
        """List the student's saved study plans."""
        plans = study.list_plans(uid)
        if not plans:
            return "No saved study plans."
        return "\n".join(f"- id {p['id']}: {p['title']} (target: {p['target_date'] or 'none'})\n"
                         f"  {p['content'][:300]}" for p in plans[:10])

    def update_topic_status(topic: str, status: str = "completed", course: str = "") -> str:
        """Track progress: mark a topic as 'completed' or 'in_progress' (course is optional)."""
        study.set_topic_status(uid, topic, status, course)
        return f"Progress updated: {topic} -> {status}."

    def record_quiz_score(topic: str, score: int, total: int, weak_areas: str = "") -> str:
        """Manually record a quiz/test score (e.g. from a practice test the student did elsewhere). weak_areas is comma-separated."""
        try:
            study.record_quiz(uid, topic, int(score), int(total), weak_areas)
        except ValueError as e:
            return f"ERROR: {e}"
        return "Quiz score recorded."

    def get_learning_progress() -> str:
        """Get the student's progress: completed topics, quiz scores and weak areas."""
        return study.format_report(study.progress_report(uid))

    def remember_about_user(fact: str) -> str:
        """Save a lasting fact about the student (major, year, exam dates, goals, preferences). No passwords or sensitive data."""
        return {"saved": "Remembered.", "duplicate": "Already remembered.",
                "empty": "Nothing to remember."}[study.add_memory(uid, fact)]

    def list_memories() -> str:
        """List what is remembered about the student."""
        mem = study.list_memories(uid)
        return "\n".join(f"- id {m['id']}: {m['fact']}" for m in mem) or "Nothing remembered yet."

    def forget_memory(memory_id: int) -> str:
        """Delete one remembered fact by id."""
        return "Forgotten." if study.delete_memory(uid, int(memory_id)) else "Memory not found."

    # ---- export ------------------------------------------------------------
    def export_study_notes(title: str, notes_markdown: str) -> str:
        """Create a downloadable PDF of study notes. Pass well-structured markdown (# headings, bullet lists, **bold**)."""
        if len(notes_markdown.strip()) < 20:
            return "ERROR: notes are empty. Write the notes first."
        try:
            pdf = build_pdf(title, notes_markdown, author=ctx.user_name)
            nid = study.save_note(uid, title, pdf)
        except Exception as e:
            return f"ERROR: could not create the PDF ({type(e).__name__})."
        ctx.exports.append({"id": nid, "title": title})
        return f"PDF '{title}' created. A download button appears under your reply; also in Study space > Saved notes."

    fns = [list_documents, search_uploaded_documents, explain_topic, summarize_chapter,
           generate_practice_questions, generate_mcqs, check_quiz_answers, explain_calculation_steps,
           generate_flashcards, calculator, web_search, get_today, save_study_plan, list_study_plans,
           update_topic_status, record_quiz_score, get_learning_progress, remember_about_user,
           list_memories, forget_memory, export_study_notes]
    return [FunctionTool.from_defaults(fn=f, name=f.__name__) for f in fns]


TOOL_LABELS = {
    "list_documents": "📂 Listing documents", "search_uploaded_documents": "🔎 Searching your PDFs",
    "explain_topic": "💡 Preparing an explanation", "summarize_chapter": "📖 Summarizing",
    "generate_practice_questions": "📝 Writing practice questions", "generate_mcqs": "✅ Building a quiz",
    "check_quiz_answers": "🧮 Grading your quiz", "explain_calculation_steps": "➗ Working the calculation",
    "generate_flashcards": "🃏 Making flashcards", "calculator": "🧮 Calculating",
    "web_search": "🌐 Searching the web", "get_today": "📅 Checking the date",
    "save_study_plan": "🗓 Saving your study plan", "list_study_plans": "🗓 Loading study plans",
    "update_topic_status": "📈 Updating progress", "record_quiz_score": "📈 Recording score",
    "get_learning_progress": "📈 Reading your progress", "remember_about_user": "🧠 Remembering",
    "list_memories": "🧠 Recalling", "forget_memory": "🧠 Forgetting",
    "export_study_notes": "📄 Creating your PDF",
}
