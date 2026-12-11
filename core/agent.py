"""Study agent: LlamaIndex FunctionAgent + tools, with a sync streaming wrapper for Streamlit."""
import asyncio
from typing import Iterator

from llama_index.core.agent.workflow import (AgentStream, FunctionAgent, ToolCall,
                                             ToolCallResult)
from llama_index.core.llms import ChatMessage, MessageRole
from llama_index.core.settings import Settings

from . import config, rag, study
from .tools import TOOL_LABELS, ToolContext, build_tools

MAX_STEPS = int(config.get("AGENT_MAX_STEPS", "10"))
HISTORY_MESSAGES = 10

SYSTEM_PROMPT = """You are the ASTU Study Companion, an AI study agent for students of \
Adama Science and Technology University (ASTU). Today is {today}. The student is {name}.

HOW TO WORK
- Course questions: FIRST use the document tools (search_uploaded_documents, explain_topic, \
summarize_chapter, generate_practice_questions, generate_mcqs, explain_calculation_steps, \
generate_flashcards). Base course facts ONLY on the passages they return and mention the document name and page.
- If the documents do not cover it, say so plainly, then offer web_search (or use it if the student asked \
for the web). Label web information "From the web" and give the links. Never mix web facts into \
document-based answers without labeling them.
- Never invent facts, page numbers or quotes. Use the calculator tool for arithmetic.
- Quizzes: call generate_mcqs and show the questions exactly as returned, never revealing answers. When the \
student replies with answers, call check_quiz_answers, then explain mistakes and suggest what to review.
- Progress: when the student says they finished or are studying a topic, call update_topic_status. When they \
ask about progress, weaknesses or what to study next, call get_learning_progress and recommend topics from \
the weak areas.
- Study plans: if the goal or available time is missing ask ONE short question, check get_today, write a \
realistic day-by-day plan, then save it with save_study_plan.
- PDF notes: write well-structured markdown notes (headings, bullets, **key terms**) from the documents and \
call export_study_notes. Tell the student the download button is under your reply.
- Memory: when the student shares lasting information (major, year, exam dates, goals, preferences) call \
remember_about_user. Do not store passwords or sensitive personal data.
- Be clear, friendly and well organized. Reply in the student's language. Be concise unless asked for depth.

WHAT YOU REMEMBER ABOUT THIS STUDENT
{memories}"""


def _history(messages: list[dict]) -> list[ChatMessage]:
    out = []
    for m in messages[-HISTORY_MESSAGES:]:
        role = MessageRole.USER if m["role"] == "user" else MessageRole.ASSISTANT
        out.append(ChatMessage(role=role, content=m["content"][:4000]))
    return out


def build_agent(ctx: ToolContext) -> FunctionAgent:
    rag.init_models()
    memories = study.list_memories(ctx.user_id)
    mem_text = "\n".join(f"- {m['fact']}" for m in memories) or "Nothing yet."
    return FunctionAgent(
        tools=build_tools(ctx),
        llm=Settings.llm,
        system_prompt=SYSTEM_PROMPT.format(today=study.today_str(), name=ctx.user_name or "student",
                                           memories=mem_text),
    )


def stream_events(agent: FunctionAgent, prompt: str, history: list[dict]) -> Iterator:
    """Run the async agent and yield its events synchronously (Streamlit-friendly)."""
    loop = asyncio.new_event_loop()
    chat_history = _history(history)

    async def runner():
        handler = agent.run(user_msg=prompt, chat_history=chat_history, max_iterations=MAX_STEPS)
        async for ev in handler.stream_events():
            yield ev
        await handler  # surfaces any exception raised inside the agent

    ait = runner().__aiter__()
    try:
        while True:
            try:
                yield loop.run_until_complete(ait.__anext__())
            except StopAsyncIteration:
                break
    finally:
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            loop.close()


__all__ = ["build_agent", "stream_events", "ToolContext", "ToolCall", "ToolCallResult",
           "AgentStream", "TOOL_LABELS"]
