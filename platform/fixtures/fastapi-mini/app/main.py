from fastapi import FastAPI

from app import notes

app = FastAPI(title="Notes")
app.include_router(notes.router)


@app.get("/health")
def health():
    return {"status": "ok"}
