"""FastAPI dependencies. Everything heavy is created once, in the lifespan (main.py), and handed to the endpoints
through Depends, so the tests swap it with app.dependency_overrides: the model (get_llm) for a fake that counts its
calls, Redis for fakeredis, the agents for agents without the MCP server and the search."""

from fastapi import Depends, Header, HTTPException, Request

from .config import Client


def get_runtime(request: Request):
    return request.app.state.rt


def get_llm(rt=Depends(get_runtime)):
    return rt.llm


def get_agents(rt=Depends(get_runtime)) -> dict:
    return rt.agents


def get_client(x_api_key: str | None = Header(default=None, description="Ключ API (API_KEYS у .env)"),
               rt=Depends(get_runtime)) -> Client:
    """401 before anything else: a request without a known key does not touch the limit, the cache or the model."""
    client = rt.settings.keys.get(x_api_key or "")
    if client is None:
        raise HTTPException(status_code=401, detail="Немає або невідомий ключ API (заголовок X-API-Key)",
                            headers={"WWW-Authenticate": "X-API-Key"})
    return client


def get_agent(client: Client = Depends(get_client), agents: dict = Depends(get_agents)):
    agent = agents.get(client.user)
    if agent is None:
        raise HTTPException(status_code=503, detail=f"Агент для користувача {client.user} ще не готовий")
    return agent
