from openlambda import DatiNonValidi


def handler(event, context):
    dati = event.json()
    try:
        return dati["a"] + dati["b"]
    except (KeyError, TypeError) as e:
        raise DatiNonValidi('servono due numeri, per esempio {"a": 2, "b": 3}') from e
