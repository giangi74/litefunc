from openlambda import InvalidData


def handler(event, context):
    data = event.json()
    if not isinstance(data, dict) or "name" not in data:
        raise InvalidData('@@template.json.required@@')
    context.log.info("@@template.json.log@@", data["name"])
    return {"message": f"@@template.json.greeting@@ {data['name']}!"}
