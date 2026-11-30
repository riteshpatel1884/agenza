# from dotenv import load_dotenv
# import os
# import certifi

# load_dotenv()

# os.environ["SSL_CERT_FILE"] = certifi.where()
# os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

# import hashlib
# import json
# import logging
# from contextlib import asynccontextmanager
# from pathlib import Path

# import uvicorn
# from fastapi import Depends, FastAPI, File, Request, UploadFile
# from fastapi.responses import StreamingResponse, JSONResponse
# from fastapi.middleware.cors import CORSMiddleware

# from langgraph.types import Command
# from langchain_core.messages import HumanMessage, AIMessage, AIMessageChunk

# logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# logger = logging.getLogger("agenza")

# from agent import get_agent, extract_resume_data
# from auth import get_current_user_id
# from digest_routes import router as digest_router
# from scheduler import start_scheduler, stop_scheduler
# from database import (
#     init_db,
#     save_chat_message,
#     get_chat_history,
#     create_or_update_conversation,
#     list_conversations,
#     rename_conversation,
#     delete_conversation,
#     get_job_preferences,
#     save_job_preferences,
#     get_resume,
#     save_resume,
#     delete_resume,
#     update_resume_fields,
#     resume_to_dict,
#     save_job,
#     list_saved_jobs,
#     delete_saved_job,
#     saved_job_to_dict,
#     get_usage_status,
#     add_usage,
#     UNLIMITED_TOKEN_LIMIT,
# )
# from resume_parsing import extract_text_from_upload, validate_upload, UnsupportedResumeFormat

# Path("data").mkdir(exist_ok=True)



# @asynccontextmanager
# async def lifespan(_app: FastAPI):
#     """Starts the daily-digest scheduler with the server and stops it cleanly
#     on shutdown. (start_scheduler() quietly does nothing if SMTP/DIGEST_SECRET
#     aren't configured, or ENABLE_SCHEDULER=0.)"""
#     start_scheduler()
#     yield
#     stop_scheduler()


# app = FastAPI(lifespan=lifespan)

# # Allow your Next.js dev server (and deployed frontend origin) to call this API.
# # Add your production frontend URL here once you deploy.
# FRONTEND_ORIGINS = [
#     "http://localhost:3000",
#     "http://127.0.0.1:3000",
#     "https://agenza-jobs.vercel.app",
#     "https://agenza-job.vercel.app"
# ]

# app.add_middleware(
#     CORSMiddleware,
#     allow_origins=FRONTEND_ORIGINS,
#     allow_credentials=True,
#     allow_methods=["*"],
#     allow_headers=["*"],
# )

# init_db()

# # Daily job digest: /digest settings API + the public confirm/unsubscribe pages.
# app.include_router(digest_router)

# # ---------------------------------------------------------------------------
# # Hourly token budget per user — a soft rate limit so one heavy user or one
# # runaway conversation can't run up the whole app's provider bill. Override
# # via HOURLY_TOKEN_LIMIT in .env; defaults to a conservative 20,000.
# #
# # Usage is approximated as len(text) // 4 (a common rule of thumb for
# # English text) rather than counted with a real tokenizer — the providers
# # in this app's model registry (Gemini, Groq, Mistral) each tokenize
# # differently, so no single exact count would be correct for all of them
# # anyway. This is intentionally a soft safety net, not a billing meter.
# # ---------------------------------------------------------------------------

# HOURLY_TOKEN_LIMIT = int(os.getenv("HOURLY_TOKEN_LIMIT", "2500"))


# def approx_token_count(text: str) -> int:
#     return max(1, len(text) // 4)


# @app.get("/usage")
# async def get_usage_route(user_id: str = Depends(get_current_user_id)):
#     allowed, tokens_used, seconds_until_reset, total_tokens_used, limit = get_usage_status(
#         user_id, HOURLY_TOKEN_LIMIT
#     )
#     unlimited = limit == UNLIMITED_TOKEN_LIMIT
#     return {
#         # This is the *effective* limit — the app-wide default unless this
#         # user has a manual override set (see set_user_token_limit in
#         # database.py), in which case that override is returned instead.
#         # Sent as null (not -1) when the user is unlimited, since the
#         # frontend formats this as a plain number.
#         "limit": None if unlimited else limit,
#         "unlimited": unlimited,
#         "tokens_used": tokens_used,
#         "allowed": allowed,
#         "seconds_until_reset": seconds_until_reset,
#         # Lifetime counter, never cleared by the hourly window reset — shown
#         # in full (not abbreviated) in the usage popup on the frontend.
#         "total_tokens_used": total_tokens_used,
#     }


# # ---------------------------------------------------------------------------
# # Conversations — every route below requires a valid Clerk session
# # (`user_id: str = Depends(get_current_user_id)`) and every query is scoped
# # to that user_id, so one signed-in user can never see or touch another's
# # chats, even if they guess a thread_id.
# # ---------------------------------------------------------------------------


# @app.get("/conversations")
# async def conversations(user_id: str = Depends(get_current_user_id)):
#     items = list_conversations(user_id)

#     return {
#         "conversations": [
#             {
#                 "thread_id": item.thread_id,
#                 "title": item.title,
#                 "created_at": item.created_at.isoformat(),
#                 "updated_at": item.updated_at.isoformat(),
#             }
#             for item in items
#         ]
#     }


# @app.get("/history/{thread_id}")
# async def history(thread_id: str, user_id: str = Depends(get_current_user_id)):
#     messages = get_chat_history(user_id, thread_id)

#     return {
#         "messages": [
#             {"role": msg.role, "content": msg.content}
#             for msg in messages
#         ]
#     }


# @app.patch("/conversations/{thread_id}")
# async def rename_conversation_route(
#     thread_id: str, request: Request, user_id: str = Depends(get_current_user_id)
# ):
#     try:
#         data = await request.json()
#     except Exception:
#         return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

#     title = (data.get("title") or "").strip()
#     if not title:
#         return JSONResponse({"error": "title is required."}, status_code=400)

#     conversation = rename_conversation(user_id, thread_id, title)
#     if not conversation:
#         return JSONResponse({"error": "Conversation not found."}, status_code=404)

#     return {"thread_id": conversation.thread_id, "title": conversation.title}


# @app.delete("/conversations/{thread_id}")
# async def delete_conversation_route(thread_id: str, user_id: str = Depends(get_current_user_id)):
#     delete_conversation(user_id, thread_id)
#     return {"deleted": thread_id}


# def _job_preferences_to_dict(p):
#     return {
#         "role": p.role or "",
#         "location": p.location or "",
#         "country": p.country or "in",
#         "max_days_old": p.max_days_old or 3,
#         "results_per_page": p.results_per_page or 40,
#         "min_salary": p.min_salary,
#         "job_type": p.job_type or "any",
#         "remote_only": bool(p.remote_only),
#         "keywords_exclude": p.keywords_exclude or "",
#     }


# @app.get("/job-preferences")
# async def get_job_preferences_route(user_id: str = Depends(get_current_user_id)):
#     prefs = get_job_preferences(user_id)

#     if not prefs:
#         return {"configured": False}

#     return {"configured": True, **_job_preferences_to_dict(prefs)}


# @app.post("/job-preferences")
# async def save_job_preferences_route(request: Request, user_id: str = Depends(get_current_user_id)):
#     try:
#         data = await request.json()
#     except Exception:
#         return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

#     role = (data.get("role") or "").strip()
#     if not role:
#         return JSONResponse({"error": "role is required."}, status_code=400)

#     min_salary = data.get("min_salary")
#     try:
#         min_salary = int(min_salary) if min_salary not in (None, "") else None
#     except (TypeError, ValueError):
#         return JSONResponse({"error": "min_salary must be a number."}, status_code=400)

#     try:
#         max_days_old = int(data.get("max_days_old") or 3)
#         results_per_page = int(data.get("results_per_page") or 40)
#     except (TypeError, ValueError):
#         return JSONResponse({"error": "max_days_old and results_per_page must be numbers."}, status_code=400)

#     job_type = data.get("job_type") or "any"
#     if job_type not in ("any", "full_time", "part_time", "contract", "permanent"):
#         return JSONResponse({"error": "Invalid job_type."}, status_code=400)

#     prefs = save_job_preferences(
#         user_id=user_id,
#         role=role,
#         location=(data.get("location") or "").strip(),
#         country=(data.get("country") or "in").strip().lower(),
#         max_days_old=max_days_old,
#         results_per_page=results_per_page,
#         min_salary=min_salary,
#         job_type=job_type,
#         remote_only=bool(data.get("remote_only")),
#         keywords_exclude=(data.get("keywords_exclude") or "").strip(),
#     )

#     return {"configured": True, **_job_preferences_to_dict(prefs)}


# # ---------------------------------------------------------------------------
# # Resume — upload once, parsed into structured skills/experience/education/
# # projects/preferred_roles (see agent.extract_resume_data), then used
# # automatically by search_jobs (to infer a role when none is set, and to
# # score every listing's relevance — see job_scoring.py) without the user
# # ever pasting it into the chat.
# # ---------------------------------------------------------------------------


# @app.get("/resume")
# async def get_resume_route(user_id: str = Depends(get_current_user_id)):
#     data = resume_to_dict(get_resume(user_id))

#     if not data:
#         return {"configured": False}

#     return {"configured": True, **data}


# @app.post("/resume")
# async def upload_resume_route(file: UploadFile = File(...), user_id: str = Depends(get_current_user_id)):
#     content = await file.read()

#     try:
#         validate_upload(file.filename, content)
#     except UnsupportedResumeFormat as e:
#         return JSONResponse({"error": str(e)}, status_code=400)

#     text = extract_text_from_upload(file.filename, content)
#     if not text.strip():
#         return JSONResponse(
#             {
#                 "error": "Couldn't read any text out of that file — try a different PDF/DOCX export, "
#                 "or paste the resume into a .txt file and upload that instead."
#             },
#             status_code=400,
#         )

#     extracted = extract_resume_data(text)

#     resume = save_resume(
#         user_id,
#         filename=file.filename or "resume",
#         raw_text=text,
#         skills=extracted["skills"],
#         experience=extracted["experience"],
#         education=extracted["education"],
#         projects=extracted["projects"],
#         preferred_roles=extracted["preferred_roles"],
#         experience_years=extracted["experience_years"],
#     )

#     return {"configured": True, **resume_to_dict(resume)}


# @app.delete("/resume")
# async def delete_resume_route(user_id: str = Depends(get_current_user_id)):
#     delete_resume(user_id)
#     return {"configured": False}


# @app.patch("/resume")
# async def update_resume_route(request: Request, user_id: str = Depends(get_current_user_id)):
#     """
#     Hand-edits the signed-in user's parsed resume — used by the Settings >
#     Job Search > Resume "Edit" mode to fix up preferred roles, years of
#     experience, and skills (including deleting one) without re-uploading a
#     file. Always overwrites all three fields with what's sent, so the
#     frontend should submit the user's full current lists each time (not a
#     diff) — an empty skills array is a deliberate "clear all skills",
#     not "leave alone".
#     """
#     try:
#         data = await request.json()
#     except Exception:
#         return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

#     raw_skills = data.get("skills")
#     raw_roles = data.get("preferred_roles")

#     if not isinstance(raw_skills, list) or not isinstance(raw_roles, list):
#         return JSONResponse({"error": "skills and preferred_roles must be lists."}, status_code=400)

#     experience_years = data.get("experience_years")
#     if experience_years is not None:
#         try:
#             experience_years = float(experience_years)
#         except (TypeError, ValueError):
#             return JSONResponse({"error": "experience_years must be a number."}, status_code=400)
#         if experience_years < 0:
#             return JSONResponse({"error": "experience_years can't be negative."}, status_code=400)

#     skills = [s.strip() for s in raw_skills if isinstance(s, str) and s.strip()]
#     preferred_roles = [r.strip() for r in raw_roles if isinstance(r, str) and r.strip()]

#     resume = update_resume_fields(
#         user_id, skills=skills, preferred_roles=preferred_roles, experience_years=experience_years
#     )

#     return {"configured": True, **resume_to_dict(resume)}


# # ---------------------------------------------------------------------------
# # Saved jobs — bookmarking a listing from a search result so the user can
# # come back to it later. Surfaced in the header's saved-jobs popup.
# # job_id is a stable string computed the same way on the frontend (see
# # computeJobId in lib/api.js) — the listing's URL when it has one,
# # otherwise a "title::company::location" fallback — since none of the
# # sources in job_aggregator.py hand back a real id of their own.
# # ---------------------------------------------------------------------------


# @app.get("/saved-jobs")
# async def get_saved_jobs_route(user_id: str = Depends(get_current_user_id)):
#     jobs = list_saved_jobs(user_id)
#     return {"jobs": [saved_job_to_dict(j) for j in jobs]}


# @app.post("/saved-jobs")
# async def save_job_route(request: Request, user_id: str = Depends(get_current_user_id)):
#     try:
#         data = await request.json()
#     except Exception:
#         return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

#     job_id = (data.get("job_id") or "").strip()
#     if not job_id:
#         return JSONResponse({"error": "job_id is required."}, status_code=400)

#     saved = save_job(user_id, job_id, data)
#     return {"saved": True, "job": saved_job_to_dict(saved)}


# @app.delete("/saved-jobs")
# async def delete_saved_job_route(job_id: str, user_id: str = Depends(get_current_user_id)):
#     """job_id comes in as a query param (?job_id=...) rather than a path
#     segment — saved job ids are often full URLs, which don't survive being
#     embedded in a path segment cleanly across every server/proxy."""
#     delete_saved_job(user_id, job_id)
#     return {"deleted": job_id}


# def sse_data(payload: dict) -> str:
#     return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# def should_stream_chunk(chunk) -> bool:
#     if not isinstance(chunk, (AIMessage, AIMessageChunk)):
#         return False
#     if getattr(chunk, "tool_calls", None):
#         return False
#     return True


# def extract_text_from_chunk(chunk) -> str:
#     content = getattr(chunk, "content", "")

#     if not content:
#         return ""

#     if isinstance(content, str):
#         return content

#     if isinstance(content, list):
#         text_parts = []
#         for item in content:
#             if isinstance(item, str):
#                 text_parts.append(item)
#             elif isinstance(item, dict) and isinstance(item.get("text"), str):
#                 text_parts.append(item["text"])
#         return "".join(text_parts)

#     return ""


# SSE_HEADERS = {
#     "Cache-Control": "no-cache",
#     "Connection": "keep-alive",
#     "X-Accel-Buffering": "no",
# }

# MAX_EMAIL_SUBJECT = 200
# MAX_EMAIL_BODY = 10000


# def sse_response(generator) -> StreamingResponse:
#     return StreamingResponse(generator, media_type="text/event-stream", headers=SSE_HEADERS)


# def sse_error_response(message: str, extra: dict | None = None) -> StreamingResponse:
#     def stream():
#         if extra:
#             yield sse_data(extra)
#         yield sse_data({"error": message})
#         yield sse_data({"done": True})

#     return sse_response(stream())


# def usage_blocked_response(seconds_until_reset: int) -> StreamingResponse:
#     minutes_left = max(1, (seconds_until_reset + 59) // 60)
#     return sse_error_response(
#         f"You've reached your usage limit for this hour. "
#         f"Please try again in about {minutes_left} minute{'s' if minutes_left != 1 else ''}."
#     )


# def _short_hash(value: str) -> str:
#     return hashlib.sha256(value.encode()).hexdigest()[:12]


# def build_agent_config(user_id: str, thread_id: str) -> dict:
#     """Everything the agent needs for ONE request, passed through LangGraph's run
#     config: the namespaced thread, the caller's id (set here, server-side, so
#     tools that touch per-user data can never be pointed at someone else), their
#     saved job preferences, and their parsed resume.

#     `tags`/`metadata` make each run filterable in LangSmith when tracing is on
#     (LANGSMITH_TRACING=true). Only short hashes of the ids go there - raw Clerk
#     ids shouldn't be shipped to a third-party tracing service.
#     """
#     configurable = {"thread_id": f"{user_id}:{thread_id}", "user_id": user_id}

#     job_prefs = get_job_preferences(user_id)
#     if job_prefs:
#         configurable["job_preferences"] = {
#             "role": job_prefs.role,
#             "location": job_prefs.location,
#             "country": job_prefs.country,
#             "max_days_old": job_prefs.max_days_old,
#             "results_per_page": job_prefs.results_per_page,
#             "min_salary": job_prefs.min_salary,
#             "job_type": job_prefs.job_type,
#             "remote_only": bool(job_prefs.remote_only),
#             "keywords_exclude": job_prefs.keywords_exclude,
#         }

#     resume_dict = resume_to_dict(get_resume(user_id))
#     if resume_dict:
#         # search_jobs uses this to infer a role when none is set, and
#         # job_scoring.py uses it to score Skills Match / Experience Match.
#         configurable["resume"] = resume_dict

#     return {
#         "configurable": configurable,
#         "run_name": "agenza-chat",
#         "tags": ["agenza", "chat"],
#         "metadata": {"user": _short_hash(user_id), "thread": _short_hash(thread_id)},
#     }


# def get_pending_approval(agent, config) -> dict | None:
#     """The email (if any) this thread is currently paused on, waiting for the
#     user's OK. LangGraph's streams don't surface interrupts in the "messages"
#     mode we use, so we read the checkpointed state instead."""
#     snapshot = agent.get_state(config)
#     for task in snapshot.tasks:
#         for pending in task.interrupts:
#             value = pending.value
#             if isinstance(value, dict) and value.get("type") == "approve_email":
#                 return {
#                     "type": "approve_email",
#                     "to": value.get("to", ""),
#                     "subject": value.get("subject", ""),
#                     "body": value.get("body", ""),
#                 }
#     return None


# def clean_decision(data) -> dict | None:
#     """Validates the approve / edit / reject decision coming from the browser.
#     The recipient is not editable: the tool re-checks `to` against the user's
#     confirmed address and only ever sends there."""
#     if not isinstance(data, dict) or data.get("action") not in ("approve", "edit", "reject"):
#         return None
#     subject = " ".join(str(data.get("subject") or "").split())[:MAX_EMAIL_SUBJECT]
#     return {
#         "action": data["action"],
#         "to": str(data.get("to") or "")[:254],
#         "subject": subject,
#         "body": str(data.get("body") or "")[:MAX_EMAIL_BODY],
#     }


# def run_agent_stream(agent, agent_input, config, *, user_id: str, thread_id: str, prompt_tokens: int):
#     """Runs one agent step (a new user message, or the resumption of a paused
#     one) and yields it as server-sent events:

#         {"token": ...}            streamed assistant text
#         {"jobs": [...], ...}      search results, straight to the UI
#         {"saved_job": {...}}      the agent bookmarked a job
#         {"approval": {...}}       the run paused: the UI must ask the user
#         {"error": ...} / {"done": true}
#     """
#     final_answer = ""
#     try:
#         # "messages" streams token-by-token AI output. "custom" carries what
#         # tools emit via get_stream_writer() (job lists, saved-job events) -
#         # kept out of conversation memory, see the comment above search_jobs.
#         for stream_mode, payload in agent.stream(agent_input, config=config, stream_mode=["messages", "custom"]):
#             if stream_mode == "custom":
#                 if isinstance(payload, dict) and payload.get("type") == "jobs":
#                     yield sse_data(
#                         {
#                             "jobs": payload.get("jobs", []),
#                             "count": payload.get("count"),
#                             "page_size": payload.get("page_size"),
#                         }
#                     )
#                 elif isinstance(payload, dict) and payload.get("type") == "saved_job":
#                     yield sse_data({"saved_job": payload.get("job", {})})
#                 continue

#             chunk, _metadata = payload
#             if not should_stream_chunk(chunk):
#                 continue
#             token = extract_text_from_chunk(chunk)
#             if token:
#                 final_answer += token
#                 yield sse_data({"token": token})

#         if final_answer.strip():
#             save_chat_message(user_id, thread_id, "assistant", final_answer)

#         add_usage(user_id, prompt_tokens + approx_token_count(final_answer))

#         approval = get_pending_approval(agent, config)
#         if approval:
#             yield sse_data({"approval": approval})

#         yield sse_data({"done": True})

#     except Exception:
#         # Never forward raw provider/SDK exception text to the client - it can
#         # include internal identifiers (org IDs, billing links) and isn't
#         # something a user can act on anyway. Full details go to the log.
#         logger.exception("agent stream failed for user_id=%s thread_id=%s", user_id, thread_id)
#         yield sse_data({"error": "Something went wrong while generating a response. Please try again in a moment."})
#         yield sse_data({"done": True})


# @app.post("/chat/stream")
# async def chat_stream(request: Request, user_id: str = Depends(get_current_user_id)):
#     try:
#         data = await request.json()
#     except Exception:
#         return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

#     user_message = data.get("message", "")
#     thread_id = data.get("thread_id", "default")

#     if not user_message.strip():
#         return JSONResponse({"error": "Message is required."}, status_code=400)

#     allowed, _tokens_used, seconds_until_reset, _total_tokens_used, _limit = get_usage_status(
#         user_id, HOURLY_TOKEN_LIMIT
#     )
#     if not allowed:
#         return usage_blocked_response(seconds_until_reset)

#     try:
#         agent = get_agent()
#     except ValueError as e:
#         return JSONResponse({"error": str(e)}, status_code=400)

#     config = build_agent_config(user_id, thread_id)

#     # A paused run is waiting on the user. A new message can't be slotted in
#     # underneath it (the model's pending tool call would never get its result),
#     # so ask them to settle the email first and show the card again.
#     pending = get_pending_approval(agent, config)
#     if pending:
#         return sse_error_response(
#             "There's an email waiting for your approval - send or cancel it first.",
#             extra={"approval": pending},
#         )

#     create_or_update_conversation(user_id, thread_id, user_message)
#     save_chat_message(user_id, thread_id, "user", user_message)

#     return sse_response(
#         run_agent_stream(
#             agent,
#             {"messages": [HumanMessage(content=user_message)]},
#             config,
#             user_id=user_id,
#             thread_id=thread_id,
#             prompt_tokens=approx_token_count(user_message),
#         )
#     )


# @app.get("/chat/pending/{thread_id}")
# def chat_pending(thread_id: str, user_id: str = Depends(get_current_user_id)):
#     """Lets the UI restore the approval card after a reload / when reopening a
#     conversation that was left paused."""
#     try:
#         agent = get_agent()
#     except ValueError:
#         return {"pending": None}
#     return {"pending": get_pending_approval(agent, build_agent_config(user_id, thread_id))}


# @app.post("/chat/resume")
# async def chat_resume(request: Request, user_id: str = Depends(get_current_user_id)):
#     """The user's answer to an approval card: approve, edit-then-approve, or
#     reject. Resumes the paused run and streams the rest of it."""
#     try:
#         data = await request.json()
#     except Exception:
#         return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

#     thread_id = data.get("thread_id")
#     decision = clean_decision(data.get("decision"))
#     if not thread_id or not decision:
#         return JSONResponse({"error": "thread_id and a valid decision are required."}, status_code=400)

#     allowed, _tokens_used, seconds_until_reset, _total_tokens_used, _limit = get_usage_status(
#         user_id, HOURLY_TOKEN_LIMIT
#     )
#     if not allowed:
#         return usage_blocked_response(seconds_until_reset)

#     try:
#         agent = get_agent()
#     except ValueError as e:
#         return JSONResponse({"error": str(e)}, status_code=400)

#     config = build_agent_config(user_id, thread_id)

#     # The thread id is namespaced by user_id, so another user's paused thread
#     # simply isn't visible here - the same "nothing pending" answer as a stale tab.
#     if not get_pending_approval(agent, config):
#         return JSONResponse({"error": "There's nothing waiting for approval in this chat."}, status_code=409)

#     return sse_response(
#         run_agent_stream(
#             agent,
#             Command(resume=decision),
#             config,
#             user_id=user_id,
#             thread_id=thread_id,
#             prompt_tokens=0,
#         )
#     )


# if __name__ == "__main__":
#     uvicorn.run("app:app", host="0.0.0.0", port=8080, reload=True)



from dotenv import load_dotenv
import os
import certifi

load_dotenv()

os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

import hashlib
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, File, Request, UploadFile
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from langgraph.types import Command
from langchain_core.messages import HumanMessage, AIMessage, AIMessageChunk

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("agenza")

from agent import get_agent, extract_resume_data
from auth import get_current_user_id
from digest_routes import router as digest_router
from scheduler import start_scheduler, stop_scheduler
from database import (
    init_db,
    save_chat_message,
    get_chat_history,
    create_or_update_conversation,
    list_conversations,
    rename_conversation,
    delete_conversation,
    get_job_preferences,
    save_job_preferences,
    get_resume,
    save_resume,
    delete_resume,
    update_resume_fields,
    resume_to_dict,
    save_job,
    list_saved_jobs,
    delete_saved_job,
    saved_job_to_dict,
    get_usage_status,
    add_usage,
    UNLIMITED_TOKEN_LIMIT,
)
from resume_parsing import extract_text_from_upload, validate_upload, UnsupportedResumeFormat
from chat_attachments import (
    UnsupportedAttachment,
    build_user_message,
    clean_attachments,
    extract_attachment_text,
    stored_user_message,
    truncate,
    validate_attachment,
)

Path("data").mkdir(exist_ok=True)



@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Starts the daily-digest scheduler with the server and stops it cleanly
    on shutdown. (start_scheduler() quietly does nothing if SMTP/DIGEST_SECRET
    aren't configured, or ENABLE_SCHEDULER=0.)"""
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(lifespan=lifespan)

# Allow your Next.js dev server (and deployed frontend origin) to call this API.
# Add your production frontend URL here once you deploy.
FRONTEND_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "https://agenza-jobs.vercel.app",
    "https://agenza-job.vercel.app"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

init_db()

# Daily job digest: /digest settings API + the public confirm/unsubscribe pages.
app.include_router(digest_router)

# ---------------------------------------------------------------------------
# Hourly token budget per user — a soft rate limit so one heavy user or one
# runaway conversation can't run up the whole app's provider bill. Override
# via HOURLY_TOKEN_LIMIT in .env; defaults to a conservative 20,000.
#
# Usage is approximated as len(text) // 4 (a common rule of thumb for
# English text) rather than counted with a real tokenizer — the providers
# in this app's model registry (Gemini, Groq, Mistral) each tokenize
# differently, so no single exact count would be correct for all of them
# anyway. This is intentionally a soft safety net, not a billing meter.
# ---------------------------------------------------------------------------

HOURLY_TOKEN_LIMIT = int(os.getenv("HOURLY_TOKEN_LIMIT", "2500"))


def approx_token_count(text: str) -> int:
    return max(1, len(text) // 4)


@app.get("/usage")
async def get_usage_route(user_id: str = Depends(get_current_user_id)):
    allowed, tokens_used, seconds_until_reset, total_tokens_used, limit = get_usage_status(
        user_id, HOURLY_TOKEN_LIMIT
    )
    unlimited = limit == UNLIMITED_TOKEN_LIMIT
    return {
        # This is the *effective* limit — the app-wide default unless this
        # user has a manual override set (see set_user_token_limit in
        # database.py), in which case that override is returned instead.
        # Sent as null (not -1) when the user is unlimited, since the
        # frontend formats this as a plain number.
        "limit": None if unlimited else limit,
        "unlimited": unlimited,
        "tokens_used": tokens_used,
        "allowed": allowed,
        "seconds_until_reset": seconds_until_reset,
        # Lifetime counter, never cleared by the hourly window reset — shown
        # in full (not abbreviated) in the usage popup on the frontend.
        "total_tokens_used": total_tokens_used,
    }


# ---------------------------------------------------------------------------
# Conversations — every route below requires a valid Clerk session
# (`user_id: str = Depends(get_current_user_id)`) and every query is scoped
# to that user_id, so one signed-in user can never see or touch another's
# chats, even if they guess a thread_id.
# ---------------------------------------------------------------------------


@app.get("/conversations")
async def conversations(user_id: str = Depends(get_current_user_id)):
    items = list_conversations(user_id)

    return {
        "conversations": [
            {
                "thread_id": item.thread_id,
                "title": item.title,
                "created_at": item.created_at.isoformat(),
                "updated_at": item.updated_at.isoformat(),
            }
            for item in items
        ]
    }


@app.get("/history/{thread_id}")
async def history(thread_id: str, user_id: str = Depends(get_current_user_id)):
    messages = get_chat_history(user_id, thread_id)

    return {
        "messages": [
            {"role": msg.role, "content": msg.content}
            for msg in messages
        ]
    }


@app.patch("/conversations/{thread_id}")
async def rename_conversation_route(
    thread_id: str, request: Request, user_id: str = Depends(get_current_user_id)
):
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    title = (data.get("title") or "").strip()
    if not title:
        return JSONResponse({"error": "title is required."}, status_code=400)

    conversation = rename_conversation(user_id, thread_id, title)
    if not conversation:
        return JSONResponse({"error": "Conversation not found."}, status_code=404)

    return {"thread_id": conversation.thread_id, "title": conversation.title}


@app.delete("/conversations/{thread_id}")
async def delete_conversation_route(thread_id: str, user_id: str = Depends(get_current_user_id)):
    delete_conversation(user_id, thread_id)
    return {"deleted": thread_id}


def _job_preferences_to_dict(p):
    return {
        "role": p.role or "",
        "location": p.location or "",
        "country": p.country or "in",
        "max_days_old": p.max_days_old or 3,
        "results_per_page": p.results_per_page or 40,
        "min_salary": p.min_salary,
        "job_type": p.job_type or "any",
        "remote_only": bool(p.remote_only),
        "keywords_exclude": p.keywords_exclude or "",
    }


@app.get("/job-preferences")
async def get_job_preferences_route(user_id: str = Depends(get_current_user_id)):
    prefs = get_job_preferences(user_id)

    if not prefs:
        return {"configured": False}

    return {"configured": True, **_job_preferences_to_dict(prefs)}


@app.post("/job-preferences")
async def save_job_preferences_route(request: Request, user_id: str = Depends(get_current_user_id)):
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    role = (data.get("role") or "").strip()
    if not role:
        return JSONResponse({"error": "role is required."}, status_code=400)

    min_salary = data.get("min_salary")
    try:
        min_salary = int(min_salary) if min_salary not in (None, "") else None
    except (TypeError, ValueError):
        return JSONResponse({"error": "min_salary must be a number."}, status_code=400)

    try:
        max_days_old = int(data.get("max_days_old") or 3)
        results_per_page = int(data.get("results_per_page") or 40)
    except (TypeError, ValueError):
        return JSONResponse({"error": "max_days_old and results_per_page must be numbers."}, status_code=400)

    job_type = data.get("job_type") or "any"
    if job_type not in ("any", "full_time", "part_time", "contract", "permanent"):
        return JSONResponse({"error": "Invalid job_type."}, status_code=400)

    prefs = save_job_preferences(
        user_id=user_id,
        role=role,
        location=(data.get("location") or "").strip(),
        country=(data.get("country") or "in").strip().lower(),
        max_days_old=max_days_old,
        results_per_page=results_per_page,
        min_salary=min_salary,
        job_type=job_type,
        remote_only=bool(data.get("remote_only")),
        keywords_exclude=(data.get("keywords_exclude") or "").strip(),
    )

    return {"configured": True, **_job_preferences_to_dict(prefs)}


# ---------------------------------------------------------------------------
# Resume — upload once, parsed into structured skills/experience/education/
# projects/preferred_roles (see agent.extract_resume_data), then used
# automatically by search_jobs (to infer a role when none is set, and to
# score every listing's relevance — see job_scoring.py) without the user
# ever pasting it into the chat.
# ---------------------------------------------------------------------------


@app.get("/resume")
async def get_resume_route(user_id: str = Depends(get_current_user_id)):
    data = resume_to_dict(get_resume(user_id))

    if not data:
        return {"configured": False}

    return {"configured": True, **data}


@app.post("/resume")
async def upload_resume_route(file: UploadFile = File(...), user_id: str = Depends(get_current_user_id)):
    content = await file.read()

    try:
        validate_upload(file.filename, content)
    except UnsupportedResumeFormat as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    text = extract_text_from_upload(file.filename, content)
    if not text.strip():
        return JSONResponse(
            {
                "error": "Couldn't read any text out of that file — try a different PDF/DOCX export, "
                "or paste the resume into a .txt file and upload that instead."
            },
            status_code=400,
        )

    extracted = extract_resume_data(text)

    resume = save_resume(
        user_id,
        filename=file.filename or "resume",
        raw_text=text,
        skills=extracted["skills"],
        experience=extracted["experience"],
        education=extracted["education"],
        projects=extracted["projects"],
        preferred_roles=extracted["preferred_roles"],
        experience_years=extracted["experience_years"],
    )

    return {"configured": True, **resume_to_dict(resume)}


@app.delete("/resume")
async def delete_resume_route(user_id: str = Depends(get_current_user_id)):
    delete_resume(user_id)
    return {"configured": False}


@app.patch("/resume")
async def update_resume_route(request: Request, user_id: str = Depends(get_current_user_id)):
    """
    Hand-edits the signed-in user's parsed resume — used by the Settings >
    Job Search > Resume "Edit" mode to fix up preferred roles, years of
    experience, and skills (including deleting one) without re-uploading a
    file. Always overwrites all three fields with what's sent, so the
    frontend should submit the user's full current lists each time (not a
    diff) — an empty skills array is a deliberate "clear all skills",
    not "leave alone".
    """
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    raw_skills = data.get("skills")
    raw_roles = data.get("preferred_roles")

    if not isinstance(raw_skills, list) or not isinstance(raw_roles, list):
        return JSONResponse({"error": "skills and preferred_roles must be lists."}, status_code=400)

    experience_years = data.get("experience_years")
    if experience_years is not None:
        try:
            experience_years = float(experience_years)
        except (TypeError, ValueError):
            return JSONResponse({"error": "experience_years must be a number."}, status_code=400)
        if experience_years < 0:
            return JSONResponse({"error": "experience_years can't be negative."}, status_code=400)

    skills = [s.strip() for s in raw_skills if isinstance(s, str) and s.strip()]
    preferred_roles = [r.strip() for r in raw_roles if isinstance(r, str) and r.strip()]

    resume = update_resume_fields(
        user_id, skills=skills, preferred_roles=preferred_roles, experience_years=experience_years
    )

    return {"configured": True, **resume_to_dict(resume)}


# ---------------------------------------------------------------------------
# Saved jobs — bookmarking a listing from a search result so the user can
# come back to it later. Surfaced in the header's saved-jobs popup.
# job_id is a stable string computed the same way on the frontend (see
# computeJobId in lib/api.js) — the listing's URL when it has one,
# otherwise a "title::company::location" fallback — since none of the
# sources in job_aggregator.py hand back a real id of their own.
# ---------------------------------------------------------------------------


@app.get("/saved-jobs")
async def get_saved_jobs_route(user_id: str = Depends(get_current_user_id)):
    jobs = list_saved_jobs(user_id)
    return {"jobs": [saved_job_to_dict(j) for j in jobs]}


@app.post("/saved-jobs")
async def save_job_route(request: Request, user_id: str = Depends(get_current_user_id)):
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    job_id = (data.get("job_id") or "").strip()
    if not job_id:
        return JSONResponse({"error": "job_id is required."}, status_code=400)

    saved = save_job(user_id, job_id, data)
    return {"saved": True, "job": saved_job_to_dict(saved)}


@app.delete("/saved-jobs")
async def delete_saved_job_route(job_id: str, user_id: str = Depends(get_current_user_id)):
    """job_id comes in as a query param (?job_id=...) rather than a path
    segment — saved job ids are often full URLs, which don't survive being
    embedded in a path segment cleanly across every server/proxy."""
    delete_saved_job(user_id, job_id)
    return {"deleted": job_id}


# ---------------------------------------------------------------------------
# Chat attachments -- a file attached to a chat MESSAGE (as opposed to the saved
# resume above). We only extract its text here and hand it back; the browser
# sends that text with the next /chat/stream request so the model can read it.
# Nothing is stored server-side by this route.
# ---------------------------------------------------------------------------


@app.post("/chat/attachments")
async def upload_chat_attachment_route(
    file: UploadFile = File(...), user_id: str = Depends(get_current_user_id)
):
    content = await file.read()

    try:
        validate_attachment(file.filename, content)
        text = extract_attachment_text(file.filename, content)
    except UnsupportedAttachment as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    if not text.strip():
        return JSONResponse(
            {
                "error": "Couldn't read any text out of that file. If it's a scanned PDF or an image-only "
                "document, export a text-based version (or a .txt) and attach that instead."
            },
            status_code=400,
        )

    text, was_truncated = truncate(text)
    return {
        "filename": file.filename or "attachment",
        "text": text,
        "chars": len(text),
        "truncated": was_truncated,
    }


def sse_data(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def should_stream_chunk(chunk) -> bool:
    if not isinstance(chunk, (AIMessage, AIMessageChunk)):
        return False
    if getattr(chunk, "tool_calls", None):
        return False
    return True


def extract_text_from_chunk(chunk) -> str:
    content = getattr(chunk, "content", "")

    if not content:
        return ""

    if isinstance(content, str):
        return content

    if isinstance(content, list):
        text_parts = []
        for item in content:
            if isinstance(item, str):
                text_parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                text_parts.append(item["text"])
        return "".join(text_parts)

    return ""


SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

MAX_EMAIL_SUBJECT = 200
MAX_EMAIL_BODY = 10000


def sse_response(generator) -> StreamingResponse:
    return StreamingResponse(generator, media_type="text/event-stream", headers=SSE_HEADERS)


def sse_error_response(message: str, extra: dict | None = None) -> StreamingResponse:
    def stream():
        if extra:
            yield sse_data(extra)
        yield sse_data({"error": message})
        yield sse_data({"done": True})

    return sse_response(stream())


def usage_blocked_response(seconds_until_reset: int) -> StreamingResponse:
    minutes_left = max(1, (seconds_until_reset + 59) // 60)
    return sse_error_response(
        f"You've reached your usage limit for this hour. "
        f"Please try again in about {minutes_left} minute{'s' if minutes_left != 1 else ''}."
    )


def _short_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def build_agent_config(user_id: str, thread_id: str) -> dict:
    """Everything the agent needs for ONE request, passed through LangGraph's run
    config: the namespaced thread, the caller's id (set here, server-side, so
    tools that touch per-user data can never be pointed at someone else), their
    saved job preferences, and their parsed resume.

    `tags`/`metadata` make each run filterable in LangSmith when tracing is on
    (LANGSMITH_TRACING=true). Only short hashes of the ids go there - raw Clerk
    ids shouldn't be shipped to a third-party tracing service.
    """
    configurable = {"thread_id": f"{user_id}:{thread_id}", "user_id": user_id}

    job_prefs = get_job_preferences(user_id)
    if job_prefs:
        configurable["job_preferences"] = {
            "role": job_prefs.role,
            "location": job_prefs.location,
            "country": job_prefs.country,
            "max_days_old": job_prefs.max_days_old,
            "results_per_page": job_prefs.results_per_page,
            "min_salary": job_prefs.min_salary,
            "job_type": job_prefs.job_type,
            "remote_only": bool(job_prefs.remote_only),
            "keywords_exclude": job_prefs.keywords_exclude,
        }

    resume_dict = resume_to_dict(get_resume(user_id))
    if resume_dict:
        # search_jobs uses this to infer a role when none is set, and
        # job_scoring.py uses it to score Skills Match / Experience Match.
        configurable["resume"] = resume_dict

    return {
        "configurable": configurable,
        "run_name": "agenza-chat",
        "tags": ["agenza", "chat"],
        "metadata": {"user": _short_hash(user_id), "thread": _short_hash(thread_id)},
    }


def get_pending_approval(agent, config) -> dict | None:
    """The email (if any) this thread is currently paused on, waiting for the
    user's OK. LangGraph's streams don't surface interrupts in the "messages"
    mode we use, so we read the checkpointed state instead."""
    snapshot = agent.get_state(config)
    for task in snapshot.tasks:
        for pending in task.interrupts:
            value = pending.value
            if isinstance(value, dict) and value.get("type") == "approve_email":
                return {
                    "type": "approve_email",
                    "to": value.get("to", ""),
                    "subject": value.get("subject", ""),
                    "body": value.get("body", ""),
                }
    return None


def clean_decision(data) -> dict | None:
    """Validates the approve / edit / reject decision coming from the browser.
    The recipient is not editable: the tool re-checks `to` against the user's
    confirmed address and only ever sends there."""
    if not isinstance(data, dict) or data.get("action") not in ("approve", "edit", "reject"):
        return None
    subject = " ".join(str(data.get("subject") or "").split())[:MAX_EMAIL_SUBJECT]
    return {
        "action": data["action"],
        "to": str(data.get("to") or "")[:254],
        "subject": subject,
        "body": str(data.get("body") or "")[:MAX_EMAIL_BODY],
    }


def run_agent_stream(agent, agent_input, config, *, user_id: str, thread_id: str, prompt_tokens: int):
    """Runs one agent step (a new user message, or the resumption of a paused
    one) and yields it as server-sent events:

        {"token": ...}            streamed assistant text
        {"jobs": [...], ...}      search results, straight to the UI
        {"saved_job": {...}}      the agent bookmarked a job
        {"approval": {...}}       the run paused: the UI must ask the user
        {"error": ...} / {"done": true}
    """
    final_answer = ""
    try:
        # "messages" streams token-by-token AI output. "custom" carries what
        # tools emit via get_stream_writer() (job lists, saved-job events) -
        # kept out of conversation memory, see the comment above search_jobs.
        for stream_mode, payload in agent.stream(agent_input, config=config, stream_mode=["messages", "custom"]):
            if stream_mode == "custom":
                if isinstance(payload, dict) and payload.get("type") == "jobs":
                    yield sse_data(
                        {
                            "jobs": payload.get("jobs", []),
                            "count": payload.get("count"),
                            "page_size": payload.get("page_size"),
                        }
                    )
                elif isinstance(payload, dict) and payload.get("type") == "saved_job":
                    yield sse_data({"saved_job": payload.get("job", {})})
                continue

            chunk, _metadata = payload
            if not should_stream_chunk(chunk):
                continue
            token = extract_text_from_chunk(chunk)
            if token:
                final_answer += token
                yield sse_data({"token": token})

        if final_answer.strip():
            save_chat_message(user_id, thread_id, "assistant", final_answer)

        add_usage(user_id, prompt_tokens + approx_token_count(final_answer))

        approval = get_pending_approval(agent, config)
        if approval:
            yield sse_data({"approval": approval})

        yield sse_data({"done": True})

    except Exception:
        # Never forward raw provider/SDK exception text to the client - it can
        # include internal identifiers (org IDs, billing links) and isn't
        # something a user can act on anyway. Full details go to the log.
        logger.exception("agent stream failed for user_id=%s thread_id=%s", user_id, thread_id)
        yield sse_data({"error": "Something went wrong while generating a response. Please try again in a moment."})
        yield sse_data({"done": True})


@app.post("/chat/stream")
async def chat_stream(request: Request, user_id: str = Depends(get_current_user_id)):
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    typed_message = data.get("message", "")
    if not isinstance(typed_message, str):
        typed_message = ""
    thread_id = data.get("thread_id", "default")
    attachments = clean_attachments(data.get("attachments"))

    # A message may be just a file ("what's in this?") -- but not nothing at all.
    if not typed_message.strip() and not attachments:
        return JSONResponse({"error": "Message is required."}, status_code=400)

    # What the model sees (user text + file contents) vs. what the history shows
    # (user text + file names only).
    user_message = build_user_message(typed_message, attachments)
    display_message = stored_user_message(typed_message, attachments)

    allowed, _tokens_used, seconds_until_reset, _total_tokens_used, _limit = get_usage_status(
        user_id, HOURLY_TOKEN_LIMIT
    )
    if not allowed:
        return usage_blocked_response(seconds_until_reset)

    try:
        agent = get_agent()
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    config = build_agent_config(user_id, thread_id)

    # A paused run is waiting on the user. A new message can't be slotted in
    # underneath it (the model's pending tool call would never get its result),
    # so ask them to settle the email first and show the card again.
    pending = get_pending_approval(agent, config)
    if pending:
        return sse_error_response(
            "There's an email waiting for your approval - send or cancel it first.",
            extra={"approval": pending},
        )

    create_or_update_conversation(user_id, thread_id, display_message)
    save_chat_message(user_id, thread_id, "user", display_message)

    return sse_response(
        run_agent_stream(
            agent,
            {"messages": [HumanMessage(content=user_message)]},
            config,
            user_id=user_id,
            thread_id=thread_id,
            prompt_tokens=approx_token_count(user_message),
        )
    )


@app.get("/chat/pending/{thread_id}")
def chat_pending(thread_id: str, user_id: str = Depends(get_current_user_id)):
    """Lets the UI restore the approval card after a reload / when reopening a
    conversation that was left paused."""
    try:
        agent = get_agent()
    except ValueError:
        return {"pending": None}
    return {"pending": get_pending_approval(agent, build_agent_config(user_id, thread_id))}


@app.post("/chat/resume")
async def chat_resume(request: Request, user_id: str = Depends(get_current_user_id)):
    """The user's answer to an approval card: approve, edit-then-approve, or
    reject. Resumes the paused run and streams the rest of it."""
    try:
        data = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    thread_id = data.get("thread_id")
    decision = clean_decision(data.get("decision"))
    if not thread_id or not decision:
        return JSONResponse({"error": "thread_id and a valid decision are required."}, status_code=400)

    allowed, _tokens_used, seconds_until_reset, _total_tokens_used, _limit = get_usage_status(
        user_id, HOURLY_TOKEN_LIMIT
    )
    if not allowed:
        return usage_blocked_response(seconds_until_reset)

    try:
        agent = get_agent()
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    config = build_agent_config(user_id, thread_id)

    # The thread id is namespaced by user_id, so another user's paused thread
    # simply isn't visible here - the same "nothing pending" answer as a stale tab.
    if not get_pending_approval(agent, config):
        return JSONResponse({"error": "There's nothing waiting for approval in this chat."}, status_code=409)

    return sse_response(
        run_agent_stream(
            agent,
            Command(resume=decision),
            config,
            user_id=user_id,
            thread_id=thread_id,
            prompt_tokens=0,
        )
    )


if __name__ == "__main__":
    uvicorn.run("app:app", host="0.0.0.0", port=8080, reload=True)