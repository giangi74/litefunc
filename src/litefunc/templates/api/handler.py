from litefunc import Failure, InvalidData

# an example: a function keeps nothing between calls, so real data belongs in a database
PRODUCTS = {
    "1": {"name": "Espresso", "price": 1.2},
    "2": {"name": "Cappuccino", "price": 1.6},
}


def handler(event, context):
    # what follows the name of the function in the address: /1/order becomes ["1", "order"]
    parts = [part for part in event.path.split("/") if part]
    match event.method, parts:
        case "GET", []:
            return PRODUCTS
        case "GET", [id] if id in PRODUCTS:
            return PRODUCTS[id]
        case "POST", [id, "order"] if id in PRODUCTS:
            quantity = event.json(quantity=int)["quantity"]
            if quantity < 1:
                raise InvalidData("@@template.api.quantity@@")
            # from here on, save the order where you need it
            product = PRODUCTS[id]
            return {"product": product["name"], "quantity": quantity, "total": round(product["price"] * quantity, 2)}
    raise Failure(f"@@template.api.missing@@: {event.method} {event.path or '/'}", 404)
