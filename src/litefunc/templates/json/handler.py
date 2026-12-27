def handler(event, context):
    data = event.json(name=str)
    context.log.info("@@template.json.log@@", data["name"])
    return {"message": f"@@template.json.greeting@@ {data['name']}!"}
