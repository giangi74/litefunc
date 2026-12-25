# The smallest useful function: it reads a parameter and returns JSON.
# Try it: curl "localhost:8080/hello?name=Ada"


def handler(event, context):
    # The parameters of the address, always text. The second value is used when "name" is missing.
    name = event.params.get("name", "world")

    # Variables and secrets are set in the Settings tab, so they stay out of the code.
    greeting = context.env.get("GREETING", "Hello")

    # What you write here appears in the Log tab, next to this call.
    context.log.info("greeting %s", name)

    # A dictionary becomes a JSON response with status 200.
    return {"message": f"{greeting}, {name}!"}
