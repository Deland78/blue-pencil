# Configuration & Deployment Guide

## Environment Variables
The application uses a `.env` file for configuration.

| Variable                      | Required | Description                  | Default                        |
| :---------------------------- | :------- | :--------------------------- | :----------------------------- |
| `PROJECT_NAME`                | No       | App name                     | "Blue Pencil"                  |
| `MONGO_URI`                   | **Yes**  | MongoDB connection string    | None                           |
| `DB_NAME`                     | No       | Database name                | "ghost_writer_db"              |
| `OPENROUTER_API_KEY`          | **Yes**  | API Key for OpenRouter       | None                           |
| `DEFAULT_MODEL`               | No       | Default LLM model identifier | "openai/gpt-4o-mini"           |
| `SECRET_KEY`                  | **Yes**  | JWT signing key              | Unsafe default                 |
| `ALGORITHM`                   | No       | JWT algorithm                | HS256                          |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No       | Token lifetime               | 30                             |

> [!IMPORTANT]
> **OpenRouter Configuration**: The `OPENROUTER_API_KEY` and LLM setup require specific configuration to work with CrewAI. See [openrouter_crewai_setup.md](./openrouter_crewai_setup.md) for detailed setup instructions and troubleshooting.

## Local Development

1.  **Prerequisites**: Python 3.10+, MongoDB running locally or accessible.
2.  **Install Dependencies**:
    ```bash
    cd backend
    pip install -r requirements.txt
    ```
3.  **Setup Environment**:
    Create `.env` in `backend/`:
    ```ini
    MONGO_URI=mongodb://localhost:27017
    OPENROUTER_API_KEY=sk-or-v1-...
    SECRET_KEY=your_super_secret_key
    ```
4.  **Run Server**:
    ```bash
    uvicorn app.main:app --reload
    ```
    Access API docs at `http://localhost:8000/docs`.

## Deployment
*   **Docker**: No Dockerfile present yet.
*   **Production**: Ensure `SECRET_KEY` is changed. Use a production-grade WSGI/ASGI server (gunicorn + uvicorn workers).
