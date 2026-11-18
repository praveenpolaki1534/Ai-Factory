from fastapi import APIRouter, HTTPException

router = APIRouter()

NOTES = {}
NEXT_ID = [1]


@router.get("/api/notes")
def list_notes(q: str = None):
    result = []
    for id in NOTES:
        n = NOTES[id]
        if q == None or q.lower() in n["title"].lower() or q.lower() in n["body"].lower():
            result.append({"id": id, "title": n["title"], "body": n["body"], "done": n["done"]})
    return result


@router.post("/api/notes", status_code=201)
def create_note(data: dict):
    if "title" not in data or data["title"] == "":
        raise HTTPException(status_code=422, detail="title is required")
    id = NEXT_ID[0]
    NEXT_ID[0] = NEXT_ID[0] + 1
    NOTES[id] = {"title": data["title"], "body": data.get("body", ""), "done": False}
    return {"id": id, "title": NOTES[id]["title"], "body": NOTES[id]["body"], "done": NOTES[id]["done"]}


@router.get("/api/notes/{id}")
def get_note(id: int):
    if id not in NOTES:
        raise HTTPException(status_code=404, detail="Note not found")
    return {"id": id, "title": NOTES[id]["title"], "body": NOTES[id]["body"], "done": NOTES[id]["done"]}


@router.put("/api/notes/{id}")
def update_note(id: int, data: dict):
    if id not in NOTES:
        raise HTTPException(status_code=404, detail="Note not found")
    if "title" in data:
        if data["title"] == "":
            raise HTTPException(status_code=422, detail="title is required")
        NOTES[id]["title"] = data["title"]
    if "body" in data:
        NOTES[id]["body"] = data["body"]
    if "done" in data:
        NOTES[id]["done"] = bool(data["done"])
    return {"id": id, "title": NOTES[id]["title"], "body": NOTES[id]["body"], "done": NOTES[id]["done"]}


@router.delete("/api/notes/{id}", status_code=204)
def delete_note(id: int):
    if id not in NOTES:
        raise HTTPException(status_code=404, detail="Note not found")
    del NOTES[id]
