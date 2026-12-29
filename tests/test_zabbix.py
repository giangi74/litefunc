"""The template for Zabbix, without Zabbix: its shape, its alerts, and that all it reads is in the answer of GET /api/metrics."""

import re
from uuid import UUID

import yaml
from test_metrics import client, metrics_of, service  # noqa: F401  (client is a fixture)

from litefunc.console import STATIC

EXPORT = yaml.safe_load((STATIC / "guide/zabbix.yaml").read_text(encoding="utf-8"))["zabbix_export"]
[TEMPLATE] = EXPORT["templates"]
RULES = TEMPLATE["discovery_rules"]
ITEMS = TEMPLATE["items"] + [item for rule in RULES for item in rule["item_prototypes"]]
TRIGGERS = [trigger for item in ITEMS for trigger in item.get("triggers", []) + item.get("trigger_prototypes", [])]
FUNCTION = "@.deployment =~ '^{#DEPLOYMENT}$' && @.name =~ '^{#NAME}$'"
ROW = {  # how each part finds its own row. Not with ==, for which 1 and 01, or 100 and 1e2, are the same number
    "deployments": "@.name =~ '^{#DEPLOYMENT}$'",
    "disks": "@.name=='{#DISK}'",
    "functions": FUNCTION,
    "schedules": f"{FUNCTION} && @.number=={{#NUMBER}}",
}
CAN_BE_NULL = {"token_expires", "cpu", "memory", "memory_limit", "version", "slow_ms", "last", "status"}


def found_in(node, key) -> list:
    """Every value that has this key, at any depth."""
    if isinstance(node, list):
        return [value for child in node for value in found_in(child, key)]
    if not isinstance(node, dict):
        return []
    return [value for name, value in node.items() if name == key] + [value for child in node.values() for value in found_in(child, key)]


def test_the_template_is_well_formed():
    assert EXPORT["version"] == "8.0"
    assert (TEMPLATE["template"], TEMPLATE["groups"]) == ("LiteFunc by HTTP", [{"name": "Templates/Applications"}])
    uuids, keys = found_in(EXPORT, "uuid"), [item["key"] for item in ITEMS + RULES]
    assert len(set(uuids)) == len(uuids) and all(re.fullmatch("[0-9a-f]{32}", u) and UUID(u).version == 4 for u in uuids)
    assert len(set(keys)) == len(keys)
    [master, health] = [item for item in ITEMS + RULES if item["type"] == "HTTP_AGENT"]
    others = [item for item in ITEMS + RULES if item not in (master, health)]
    assert all(item["type"] == "DEPENDENT" and item["master_item"] == {"key": master["key"]} for item in others)
    assert health["url"] == "{$LITEFUNC.ENGINE.URL}/health" and "headers" not in health and "history" not in health  # the alert looks at it
    assert master["url"] == "{$LITEFUNC.URL}/api/metrics" and master["timeout"] == "15s"
    assert master["headers"] == [{"name": "X-LiteFunc-Token", "value": "{$LITEFUNC.TOKEN}"}]
    assert all((item["follow_redirects"], item["verify_peer"], item["verify_host"]) == ("NO", "YES", "YES") for item in (master, health))
    assert all("delay" not in item and "status_codes" not in item for item in (master, health))  # as Zabbix does by itself: every minute, and only 200
    assert all(rule["enabled_lifetime_type"] == "DISABLE_NEVER" and "lifetime" not in rule for rule in RULES)  # deleted after 7 days


def test_the_macros():
    macros = {macro["macro"]: macro for macro in TEMPLATE["macros"]}
    token = macros.pop("{$LITEFUNC.TOKEN}")
    assert token["type"] == "SECRET_TEXT" and "value" not in token
    assert {name: macro["value"] for name, macro in macros.items()} == {
        "{$LITEFUNC.URL}": "http://console:8081", "{$LITEFUNC.ENGINE.URL}": "http://litefunc:8080", "{$LITEFUNC.NODATA}": "5m", "{$LITEFUNC.FAILED}": "1", "{$LITEFUNC.REFUSED}": "1",
        "{$LITEFUNC.DISK.FREE}": "10", "{$LITEFUNC.TOKEN.DAYS}": "14",
    }  # fmt: skip


def test_the_alerts():
    checked, failed = "/litefunc.schedules.checked", "/litefunc.schedule.failed[{#DEPLOYMENT},{#NAME},{#NUMBER}]"
    found = {
        trigger["name"].removeprefix("LiteFunc: "): (trigger["priority"], trigger["expression"].replace("/LiteFunc by HTTP/", "/"))
        for trigger in TRIGGERS
    }
    assert found == {
        "not answering": ("HIGH", f"nodata({checked},{{$LITEFUNC.NODATA}})=1"),
        "the engine is not answering": ("HIGH", "nodata(/litefunc.engine.answers,{$LITEFUNC.NODATA})=1"),
        "{#DEPLOYMENT}/{#NAME} schedule {#NUMBER} failed or did not start": (
            "HIGH", f"last({failed})>0 and (count({failed},#3)<3 or change({failed})<>0)",
        ),
        "{#DEPLOYMENT}/{#NAME} is failing": ("WARNING", "last(/litefunc.function.failed[{#DEPLOYMENT},{#NAME}])>={$LITEFUNC.FAILED}"),
        "calls are being refused": ("AVERAGE", "last(/litefunc.queue.refused)>={$LITEFUNC.REFUSED}"),
        "disk {#DISK} is almost full": ("AVERAGE", "last(/litefunc.disk.pfree[{#DISK}])<{$LITEFUNC.DISK.FREE}"),
        "{#DEPLOYMENT}/{#NAME} cannot answer": ("HIGH", "last(/litefunc.function.ready[{#DEPLOYMENT},{#NAME}])=0"),
        "deployment {#DEPLOYMENT} cannot answer": ("HIGH", "last(/litefunc.deployment.ready[{#DEPLOYMENT}])=0"),
        "schedules are not being checked": (
            "HIGH", f"count({checked},#1:now-5m)=1 and last({checked})=last({checked},#1:now-5m) and count({checked},5m)>1",
        ),
        "the monitoring token is about to expire": ("WARNING", "(last(/litefunc.token.expires)-now())/86400<{$LITEFUNC.TOKEN.DAYS}"),
    }  # fmt: skip
    recoveries = [t["recovery_expression"].replace("/LiteFunc by HTTP/", "/") for t in TRIGGERS if "recovery_expression" in t]
    assert recoveries == [f"last({failed})=0"]
    assert len(TRIGGERS) == 10 and all(trigger["name"].startswith("LiteFunc: ") for trigger in TRIGGERS)
    assert ["schedule {#NUMBER}" in trigger["name"] for trigger in TRIGGERS] == [trigger.get("manual_close") == "YES" for trigger in TRIGGERS]
    for text in (trigger["name"] + trigger["description"] for trigger in TRIGGERS):  # they end up in the messages
        assert "{$LITEFUNC.TOKEN}" not in text and ".URL}" not in text and "{ITEM." not in text


def test_what_is_gone_is_healthy():
    """Otherwise the alert of a function removed from its deployment would stay open."""
    healthy = {
        item["key"].partition("[")[0].removeprefix("litefunc."): step["error_handler_params"]
        for item in ITEMS
        for step in item["preprocessing"]
        if step.get("error_handler") == "CUSTOM_VALUE"
    }
    assert healthy == {
        "function.failed": "0", "function.ready": "true", "deployment.ready": "true", "schedule.status": "200",
        "schedule.failed": '{"status": 200}', "disk.pfree": '{"free": 1, "total": 1}',
    }  # fmt: skip


def test_every_path_is_in_the_answer(client, data, project, make, write_chain, deploy):  # noqa: F811
    service(project, make, write_chain, deploy)
    answer = metrics_of(client.app, data)
    for item in ITEMS + RULES:
        if item["key"] == "litefunc.engine.answers":
            assert item["preprocessing"][0]["parameters"] == ["$.ok"] and client.get("/health").json() == {"ok": True}
            continue
        if item["type"] == "HTTP_AGENT":
            assert "schedules_checked" in item["preprocessing"][0]["parameters"][0] and "schedules_checked" in answer
            continue
        path = item["preprocessing"][0]["parameters"][0]
        part, condition, field = re.fullmatch(r"\$\.(\w+)(?:\[\?\((.+)\)\])?(?:\.(\w+))?(?:\.first\(\))?", path).groups()
        [row, *_] = answer[part] if isinstance(answer[part], list) else [answer[part]]
        assert condition == (ROW[part] if "[" in item["key"] else None), path
        code = " ".join(text for step in item["preprocessing"][1:] for text in step.get("parameters", []))
        used = {*re.findall(r"@\.(\w+)", condition or ""), *re.findall(r"\b(?:row|disk)\.(\w+)", code)} | ({field} if field else set())
        used |= {macro["path"].removeprefix("$.") for macro in item.get("lld_macro_paths", [])}
        assert not used or used <= set(row), path
        if CAN_BE_NULL & ({part} | used):
            assert "null" in code, path
