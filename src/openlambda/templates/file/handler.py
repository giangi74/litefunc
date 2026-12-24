from pathlib import Path

from openlambda import InvalidData


def handler(event, context):
    file = event.files.get("file")
    if file is None or isinstance(file, list):
        raise InvalidData("@@template.file.required@@")
    content = Path(file.path).read_bytes()
    return {"name": file.name, "type": file.type, "bytes": len(content)}
