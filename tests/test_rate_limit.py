import json
from contextlib import asynccontextmanager

import httpx
import pytest

from agent.errors import GroqAPIError
from agent.llm import GroqClient, LLMResponse, LLMToolCall, compact_tool_messages
from agent.orchestrator import TwiggyAgent
from agent.schemas import UserProfile


@pytest.mark.asyncio
async def test_rate_limit_cooldown_respects_retry_after():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={"retry-after": "30"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GroqClient(api_key="test", http_client=http)
        for _ in range(2):
            with pytest.raises(GroqAPIError) as exc:
                await client.chat([{"role": "user", "content": "hello"}])
            assert exc.value.error == "groq_rate_limited"
            assert 1 <= exc.value.details["retry_after_seconds"] <= 30
    assert len(calls) == 1


def test_compact_menu_preserves_local_data():
    data = {"count": 12, "dishes": [{"id": str(i), "name": "Dosa", "rating": i,
                                    "price": 100, "allergens": [], "extra": "long text"} for i in range(12)]}
    messages = [{"role": "user", "content": "Dosa"},
                {"role": "tool", "name": "get_menu", "content": json.dumps(data)}]
    compact = json.loads(compact_tool_messages(messages)[1]["content"])
    assert len(compact["dishes"]) == 8
    assert "extra" not in compact["dishes"][0]
    assert len(json.loads(messages[1]["content"])["dishes"]) == 12


@pytest.mark.asyncio
async def test_rate_limit_keeps_completed_search_results():
    class LLM:
        def __init__(self):
            self.n = 0

        async def chat(self, messages, tools=None):
            self.n += 1
            if self.n == 1:
                return LLMResponse(tool_calls=[LLMToolCall("1", "search_restaurants", {})])
            raise GroqAPIError("Try again in 15 seconds.", error="groq_rate_limited", status_code=429)

    class MCP:
        @asynccontextmanager
        async def session(self):
            yield self

        async def list_groq_tools(self):
            return []

        async def call_tool(self, name, args):
            return {"ok": True, "restaurants": [{"id": "R001"}]}, 1

    agent = TwiggyAgent(llm=LLM(), mcp_client=MCP(), profile=UserProfile())
    turn = await agent.handle_message("Find restaurants")
    assert turn.error_code == "groq_rate_limited"
    assert turn.tool_calls[0].result["restaurants"][0]["id"] == "R001"
    assert agent.messages[-1]["role"] == "assistant"
    assert "results" in turn.reply
