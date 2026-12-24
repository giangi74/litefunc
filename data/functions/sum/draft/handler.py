from openlambda import InvalidData


def handler(event, context):
    data = event.json()
    numbers = [data.get("a"), data.get("b")] if isinstance(data, dict) else []
    if not numbers or not all(isinstance(n, int | float) for n in numbers):
        raise InvalidData('two numbers are required, for example {"a": 2, "b": 3}')
    return sum(numbers)
