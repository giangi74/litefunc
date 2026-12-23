from openlambda import DatiNonValidi


def handler(event, context):
    dati = event.json()
    numeri = [dati.get("a"), dati.get("b")] if isinstance(dati, dict) else []
    if not numeri or not all(isinstance(n, int | float) for n in numeri):
        raise DatiNonValidi('servono due numeri, per esempio {"a": 2, "b": 3}')
    return sum(numeri)
