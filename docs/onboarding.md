# Developer Onboarding

Welcome to the Blue Pencil engineering team!

## Getting Started
1.  **Read the Docs**: Start with `architecture.md` to understand the big picture.
2.  **Environment Setup**: Follow `configuration.md` to get your local environment running.
3.  **Explore the Code**:
    *   `app/agents/`: Where the AI logic lives.
    *   `app/routers/`: How the API calls the agents.
    *   `app/core/`: Config and DB connections.

## Common Workflows

### Running a Test Crew
Currently, there are no dedicated CLI scripts for running crews outside the API. You can use the debug scripts in `backend/` (e.g., `debug_agent.py`) as a starting point, but be aware they might be outdated.

### Adding a New Agent
1.  Create a new file in `app/agents/` (e.g., `poet_agent.py`).
2.  Inherit from `BaseAgent`.
3.  Define `create_..._task()` methods.
4.  Register it in `Orchestrator` (`app/agents/orchestrator.py`).
5.  Expose it via a new endpoint in `app/routers/agents.py`.

## Troubleshooting
*   **"OPENROUTER_API_KEY is not set"**: Check your `.env` file.
*   **Connection Refused**: Ensure MongoDB is running.
*   **Timeout**: The LLM might be taking too long. Increase client timeouts or implement async processing (planned refactor).
