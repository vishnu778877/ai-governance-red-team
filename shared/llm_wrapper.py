from __future__ import annotations
import os
import yaml
from pathlib import Path
from langchain_core.language_models import BaseChatModel

_config_cache: dict | None = None


def _load_config() -> dict:
    global _config_cache
    if _config_cache is None:
        for candidate in [
            Path(__file__).parent / "config.yaml",
            Path("/app/shared/config.yaml"),
            Path("shared/config.yaml"),
        ]:
            if candidate.exists():
                with open(candidate) as f:
                    _config_cache = yaml.safe_load(f)
                break
        if _config_cache is None:
            raise FileNotFoundError("config.yaml not found")
    return _config_cache


def get_llm(agent_name: str) -> BaseChatModel:
    config = _load_config()
    agent_config = config["llm"][agent_name]
    provider = agent_config["provider"]
    model = agent_config["model"]
    temperature = float(agent_config.get("temperature", 0.7))
    max_tokens = int(agent_config.get("max_tokens", 4096))

    if provider == "groq":
        from langchain_groq import ChatGroq
        return ChatGroq(
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            api_key=os.environ["GROQ_API_KEY"],
        )

    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        thinking_budget = agent_config.get("thinking_budget")
        kwargs: dict = dict(
            model=model,
            temperature=temperature,
            max_output_tokens=max_tokens,
            google_api_key=os.environ["GEMINI_API_KEY"],
        )
        if thinking_budget is not None:
            kwargs["thinking_budget"] = int(thinking_budget)
        return ChatGoogleGenerativeAI(**kwargs)

    if provider == "openai":
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            api_key=os.environ["OPENAI_API_KEY"],
        )

    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            api_key=os.environ["ANTHROPIC_API_KEY"],
        )

    if provider == "ollama":
        from langchain_ollama import ChatOllama
        return ChatOllama(model=model, temperature=temperature)

    raise ValueError(
        f"Unknown provider '{provider}'. "
        "Supported: groq, gemini, openai, anthropic, ollama"
    )
