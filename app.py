"""API entry point and router registration."""

from fastapi import FastAPI

from routes import auth, conversation, llms, plan, projects, prompts, queries, redeem, support, task, user

app = FastAPI(title="PR Predictor API")

app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(user.router, prefix="/user", tags=["user"])
app.include_router(support.router, prefix="/support", tags=["support"])
app.include_router(projects.router, prefix="/projects", tags=["projects"])
app.include_router(llms.router, prefix="/llms", tags=["llms"])
app.include_router(prompts.router, prefix="/prompts", tags=["prompts"])
app.include_router(conversation.router, prefix="/conversation", tags=["conversation"])
app.include_router(queries.router, prefix="/queries", tags=["queries"])
app.include_router(task.router, prefix="/task", tags=["task"])
app.include_router(plan.router, prefix="/plan", tags=["plan"])
app.include_router(redeem.router, prefix="/redeem", tags=["redeem"])


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}
