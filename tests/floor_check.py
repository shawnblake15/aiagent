"""Runs a practice campaign through the live app and reports how the floor coped.
usage: floor_check.py LINES SECONDS [desk]     (desk = also play a retention specialist who picks up handovers)"""
import asyncio, json, sys, time
from collections import Counter
import httpx, numpy as np, websockets

B = "http://localhost:8000"
LINES, SECS, DESK = int(sys.argv[1]), int(sys.argv[2]), "desk" in sys.argv


async def main():
    async with httpx.AsyncClient(base_url=B, timeout=30) as c:
        await c.post("/api/leads/practice", json={"count": LINES * 3})
        agents = [a["id"] for a in (await c.get("/api/state")).json()["agents"]]
        ev, metrics, peak, live, desk_log = Counter(), [], 0, set(), []
        async with websockets.connect("ws://localhost:8000/ws/events", max_size=None) as ws:
            client = json.loads(await ws.recv())["client"]
            if DESK:
                await ws.send(json.dumps({"type": "desk", "name": "Nino Beridze", "available": True}))
            r = await c.post("/api/campaigns", json={"list": "Practice", "agent_ids": agents, "concurrency": LINES, "name": "Floor check"})
            assert r.status_code == 200, r.text
            camp = r.json()["id"]
            desks = []

            async def pick_up(call_id):
                async with websockets.connect(f"ws://localhost:8000/ws/desk/{call_id}?client={client}", max_size=None) as d:
                    n, loud = 0, 0.0
                    t = time.monotonic()
                    async def mic():
                        while True:
                            await d.send((np.random.randn(512) * 40).astype(np.int16).tobytes()); await asyncio.sleep(0.032)
                    m = asyncio.create_task(mic())
                    try:
                        while time.monotonic() - t < 12:
                            x = await asyncio.wait_for(d.recv(), 12)
                            if isinstance(x, bytes): n += 1
                            else: desk_log.append(("desk msg", x))
                    except Exception as e:
                        desk_log.append(("desk closed", type(e).__name__))
                    m.cancel(); desk_log.append(("customer audio frames at the desk", n))

            end = time.time() + SECS
            while time.time() < end:
                try: e = json.loads(await asyncio.wait_for(ws.recv(), 1))
                except asyncio.TimeoutError: continue
                ev[e["type"]] += 1
                if e["type"] == "call_started": live.add(e["call"]["id"])
                if e["type"] == "call_ended": live.discard(e["call_id"])
                peak = max(peak, len(live))
                if e["type"] == "metrics": metrics.append(e)
                if e["type"].startswith("transfer"): desk_log.append((e["type"], e.get("why") or e.get("by") or ""))
                if e["type"] == "transfer_ringing" and DESK: desks.append(asyncio.create_task(pick_up(e["call_id"])))
            await c.post(f"/api/campaigns/{camp}/stop")
            g = (await c.get("/api/today")).json()["gpu"]
        def p(k, q): return round(float(np.percentile([m[k] for m in metrics if k in m], q))) if metrics else None
        print(f"lines asked {LINES}, peak live {peak}, replies {len(metrics)}")
        for k in ("total_ms", "turn_ms", "llm_ttft_ms", "tts_ms"): print(f"  {k:12} p50 {p(k,50)}  p95 {p(k,95)}")
        print("  gpu", g); print("  events", dict(ev)); print("  handover", desk_log[:14])

asyncio.run(main())
