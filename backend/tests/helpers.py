"""A scripted stand-in for the real LLM, so tests run offline and instantly."""

from langchain_core.messages import AIMessage
from langchain_core.tools import tool


class FakeLLM:
    """responder(kind, role, messages) -> AIMessage, where kind is "plain" or
    "tools" (the version returned by bind_tools). Every call is recorded."""

    def __init__(self, responder):
        self.responder = responder
        self.calls = []   # (kind, role, messages)

    def _role(self, messages):
        system = messages[0].content
        for role, marker in (
            ("planner", "research planner"),
            ("researcher", "ONE sub-question"),
            ("writer", "report writer"),
            ("critic", "strict reviewer"),
        ):
            if marker in system:
                return role
        return "other"

    def invoke(self, messages):
        return self._call("plain", messages)

    def bind_tools(self, tools):
        outer = self

        class Bound:
            def invoke(self, messages):
                return outer._call("tools", messages)

        return Bound()

    def _call(self, kind, messages):
        role = self._role(messages)
        self.calls.append((kind, role, messages))
        return self.responder(kind, role, messages)

    def roles(self):
        return [role for _, role, _ in self.calls]


def tool_call(name, args, call_id="c1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}])


def make_fake_tools(log=None):
    """Same names as the real tools, no network."""
    log = log if log is not None else []

    @tool
    def web_search(query: str) -> str:
        """Fake search."""
        log.append(("web_search", query))
        slug = query.replace(" ", "-")
        return f"Search results for '{query}':\n- Page (https://example.com/{slug}): some snippet"

    @tool
    def read_webpage(url: str) -> str:
        """Fake reader."""
        log.append(("read_webpage", url))
        return f"Content of {url}:\nfull text"

    return [web_search, read_webpage]
