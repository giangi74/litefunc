from openlambda import InvalidData


def handler(event, context):
    data = event.json()
    if not isinstance(data, dict) or "name" not in data:
        raise InvalidData('serve un JSON come {"name": "Anna"}')
    context.log.info("saluto %s", data["name"])
    return {"message": f"Ciao {data['name']}!"}
