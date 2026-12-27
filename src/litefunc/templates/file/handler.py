from pathlib import Path


def handler(event, context):
    file = event.file("file")
    content = Path(file.path).read_bytes()
    return {"name": file.name, "type": file.type, "bytes": len(content)}
