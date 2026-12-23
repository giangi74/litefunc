from pathlib import Path

from openlambda import InvalidData


def handler(event, context):
    file = event.files.get("file")
    if file is None or isinstance(file, list):
        raise InvalidData("serve un solo file nel campo «file»")
    content = Path(file.path).read_bytes()
    return {"name": file.name, "type": file.type, "bytes": len(content)}
