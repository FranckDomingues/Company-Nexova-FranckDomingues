"""Run with the API interpreter against a fresh loopback-only demo. See README.md."""
import json
import os
from pathlib import Path

import httpx

from app.auth import create_access_token

out = Path(os.environ["D"])
client = httpx.Client(base_url="http://127.0.0.1:18010", timeout=120,
                      headers={"Authorization": "Bearer " + create_access_token(1)})


def get(path):
    response = client.get("/agent/" + path)
    response.raise_for_status()
    return response.json()


def turn(label, question, conversation=None):
    response = client.post("/agent/query", json={"question": question, "conversation_id": conversation})
    response.raise_for_status()
    answer = response.json()
    trace = get("traces/" + answer["trace_id"])
    events = trace["events"]
    # Retain node outputs and timing, not duplicated inputs, actor ids or checkpoint contents.
    for event in events:
        event.pop("input", None)
    (out / (label + ".json")).write_text(json.dumps(events, ensure_ascii=False, indent=2) + "\n")
    end = events[-1]
    assert end["event"] == "run_finished" and end["answer"] == answer["answer"]
    print(label, response.status_code, end["sources"], end["answer"], flush=True)
    return end


def ticket(result, name, expected):
    assert result["sources"][0] == "incident_lookup"
    events = get("traces/" + result["trace_id"])["events"]
    data = next(e["output"]["incident_result"] for e in events if e.get("node") == "incident_lookup")
    assert (data["via"], data["mcp_tool"], data["status"]) == ("mcp:company-tools", name, expected)
    return data


assert not get("memory")["memories"]
one = turn("ticket", "¿En qué estado está la incidencia 1?")
assert ticket(one, "get_incident", "ok")["incidents"][0]["status"] == "resolved"
assert one["sources"] == ["incident_lookup"]
many = turn("list", "¿Cuántas incidencias resueltas hay en Valencia?")
assert ticket(many, "list_incidents", "ok")["total_matches"] == 1
ticket(turn("absent", "¿En qué estado está el ticket 482?"), "get_incident", "not_found")
knowledge = turn("rag", "¿Cuánto tarda una búsqueda de un perfil ejecutivo? ¿Se lo garantizamos?")
assert knowledge["sources"] == ["rag"] and "8 semanas" in knowledge["answer"]
mixed = turn("mixed", "¿En qué estado está la incidencia 1? ¿Cuántas semanas de media indica el SLA para un perfil ejecutivo C-level?")
assert mixed["sources"] == ["incident_lookup", "rag"] and "8 semanas" in mixed["answer"]
assert "6 a 8" not in mixed["answer"] and "hiring-process-sla" in (out / "mixed.json").read_text()
assert ticket(mixed, "get_incident", "ok")["incidents"][0]["status"] == "resolved"
proposal = turn("proposal", "Propón al equipo recordar este patrón recurrente del helpdesk de outsourcing: todos los lunes, tras la actualización, el portal de nóminas de retail da el error R24 y se soluciona reiniciando la sesión.")
assert proposal["memory"]["proposal"] and proposal["memory"]["proposal"]["status"] == "pending" and not get("memory")["memories"]
accepted = turn("approve", "Sí, guárdalo.", proposal["conversation_id"])
assert accepted["memory"]["decision"]["status"] == "approved"
before = [m["id"] for m in get("memory")["memories"]]
assert len(before) == 1
recall = turn("recall", "¿En qué estado está la incidencia 1? ¿Cómo se soluciona el error R24 del portal de nóminas de retail de los lunes?")
assert recall["conversation_id"] != proposal["conversation_id"]
assert recall["sources"] == ["incident_lookup", "rag", "memory"]
assert recall["memory"]["recalled"] == before and "sesi" in recall["answer"].lower()
ticket(recall, "get_incident", "ok")
second = turn("second", "Propón al equipo recordar este patrón recurrente del helpdesk de outsourcing: todos los viernes, tras el cierre semanal, el portal de formación da el error F35 y se soluciona vaciando la caché.")
assert second["memory"]["proposal"] and second["memory"]["proposal"]["status"] == "pending"
rejected = turn("reject", "No, prefiero que no lo guardes.", second["conversation_id"])
assert rejected["memory"]["decision"]["status"] == "rejected"
assert [m["id"] for m in get("memory")["memories"]] == before
print("Verified two memory decisions, recall in another conversation, and unchanged active IDs after rejection.")
