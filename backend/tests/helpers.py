"""Shared test helpers: a scripted stand-in for the chat model, and SSE parsing."""

import json

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver


class ScriptedLLM:
    """Plays back a fixed list of AI messages, one per .invoke(). Records every
    prompt it was shown so tests can check what the model could see."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    def invoke(self, messages, *args, **kwargs):
        self.seen.append(list(messages))
        if not self.replies:
            raise AssertionError("The scripted model was called more times than the test expected.")
        return self.replies.pop(0)


def call(name, args=None, call_id="call_1"):
    """An AI message that asks for one tool call."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args or {}, "id": call_id}])


def say(text):
    return AIMessage(content=text)


def make_graph(agent, replies):
    llm = ScriptedLLM(replies)
    return agent.build_graph(llm, InMemorySaver()), llm


def parse_sse(text):
    events = []
    for frame in text.split("\n\n"):
        frame = frame.strip()
        if frame.startswith("data:"):
            events.append(json.loads(frame[5:].strip()))
    return events


def tokens(events):
    return "".join(e["token"] for e in events if "token" in e)