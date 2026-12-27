"""Interactive CLI for the Twiggy Genie AI Agent (Stage 4)."""

from __future__ import annotations

import argparse
import asyncio
import sys

import httpx

from agent.config import AgentConfig
from agent.llm import GroqClient
from agent.mcp_client import TwiggyMCPClient
from agent.orchestrator import TwiggyAgent
from agent.schemas import UserProfile


async def mint_eval_token(api_base_url: str, profile: UserProfile) -> str:
    payload: dict = {
        "diet": profile.diet,
        "allergens": profile.allergens,
        "city": profile.city,
    }
    if profile.budget is not None:
        payload["budget"] = profile.budget
    async with httpx.AsyncClient(base_url=api_base_url, timeout=15.0) as client:
        resp = await client.post("/api/eval/token", json=payload)
        resp.raise_for_status()
        return resp.json()["access_token"]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Twiggy Genie AI Agent CLI (Stage 4)")
    parser.add_argument(
        "--diet",
        default="veg",
        choices=["veg", "nonveg", "eggetarian", "jain"],
        help="User diet profile",
    )
    parser.add_argument(
        "--allergens",
        default="",
        help="Comma-separated allergens to avoid (e.g. peanut,dairy)",
    )
    parser.add_argument("--city", default="Bengaluru", help="Default city")
    parser.add_argument("--budget", type=int, default=None, help="Optional budget in Rs")
    return parser


async def run_cli(args: argparse.Namespace) -> int:
    config = AgentConfig.from_env()
    if not config.groq_api_key:
        print(
            "ERROR: GROQ_API_KEY is not set. Copy .env.example to .env and add your key.",
            file=sys.stderr,
        )
        return 1

    allergens = [a.strip() for a in args.allergens.split(",") if a.strip()]
    profile = UserProfile(
        diet=args.diet,
        allergens=allergens,
        city=args.city,
        budget=args.budget,
    )

    token = config.access_token
    if not token:
        try:
            token = await mint_eval_token(config.api_base_url, profile)
        except Exception as exc:
            print(
                f"ERROR: Could not mint bearer token from {config.api_base_url}/api/eval/token: {exc}",
                file=sys.stderr,
            )
            return 1

    llm = GroqClient(
        api_key=config.groq_api_key,
        model=config.groq_model,
        base_url=config.groq_base_url,
        timeout_seconds=config.groq_timeout_seconds,
    )
    mcp_client = TwiggyMCPClient(
        mcp_url=config.mcp_url,
        access_token=token,
        timeout_seconds=config.mcp_timeout_seconds,
    )
    agent = TwiggyAgent(
        llm=llm,
        mcp_client=mcp_client,
        profile=profile,
        max_tool_iterations=config.max_tool_iterations,
    )

    print("Twiggy Genie AI Agent ready.")
    print(f"  Model:   {config.groq_model}")
    print(f"  MCP URL: {config.mcp_url}")
    print(f"  Profile: diet={profile.diet}, allergens={profile.allergens}, city={profile.city}, budget={profile.budget}")
    print("Type 'exit' or 'quit' to stop.\n")

    while True:
        try:
            user_input = input("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            return 0
        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit"):
            print("Goodbye!")
            return 0

        turn = await agent.handle_message(user_input)
        trace = turn.format_trace()
        if trace:
            print("Tools>")
            print(trace)
        print(f"Genie> {turn.reply}\n")


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run_cli(args)))


if __name__ == "__main__":
    main()
