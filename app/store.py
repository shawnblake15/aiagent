"""Tiny JSON-file store for settings, agents, leads and call logs."""
import json
import threading
import time
import uuid

from .config import DATA_DIR

DEFAULT_GLOBAL = (
    "You're calling people who showed interest in what we offer. Be warm, confident and genuinely helpful, "
    "never pushy. Respect their time: if it's a bad moment, offer to call back and ask when works better. "
    "If they ask not to be called again, apologize, confirm they'll be taken off the list, and end the call. "
    "Never invent prices, promises or facts you weren't given; say you'll have someone follow up instead. "
    "If someone sincerely asks whether you're an AI or a real person, be honest that you're an AI assistant, "
    "then carry on helping."
)

DEFAULT_AGENTS = [
    {
        "name": "Jessica",
        "voice": "af_heart",
        "first_message": "Hey, is this {lead_first_name}? Hi, it's {agent_name} from Brightside Solar. You asked for a quote on our site the other day, right?",
        "instructions": (
            "You work for Brightside Solar, a residential solar installer. The person requested a free quote online. "
            "Goal: confirm they own their home, roughly how much their monthly power bill is, and book a free "
            "fifteen-minute consultation with a solar specialist this week. Offer two concrete time slots, like "
            "Thursday at four or Saturday morning. Typical customers save sixty to ninety dollars a month."
        ),
    },
    {
        "name": "Marcus",
        "voice": "am_michael",
        "first_message": "Hi, {lead_first_name}? Hey, this is {agent_name} with Northline Insurance, how's it going?",
        "instructions": (
            "You work for Northline Insurance. The person filled in a form about car insurance. Goal: find out "
            "when their current policy renews and whether they'd like a no-obligation quote that could save them "
            "money. If interested, book a ten-minute call with a licensed agent."
        ),
    },
]


class Store:
    def __init__(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.settings = self._load("settings", {"global_instructions": DEFAULT_GLOBAL})
        self.agents = self._load("agents", None)
        if self.agents is None:
            self.agents = {}
            for a in DEFAULT_AGENTS:
                self.add("agents", dict(a))
        self.leads = self._load("leads", {})
        self.calls = self._load("calls", {})

    # -- persistence -------------------------------------------------------
    def _load(self, name, default):
        p = DATA_DIR / f"{name}.json"
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        return default

    def save(self, name):
        with self._lock:
            p = DATA_DIR / f"{name}.json"
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(getattr(self, name), indent=2), encoding="utf-8")
            tmp.replace(p)

    # -- generic collection helpers ---------------------------------------
    def add(self, coll, item):
        item["id"] = item.get("id") or uuid.uuid4().hex[:10]
        item.setdefault("created", time.time())
        getattr(self, coll)[item["id"]] = item
        self.save(coll)
        return item

    def update(self, coll, item_id, fields):
        item = getattr(self, coll)[item_id]
        item.update({k: v for k, v in fields.items() if k != "id"})
        self.save(coll)
        return item

    def delete(self, coll, item_id):
        getattr(self, coll).pop(item_id, None)
        self.save(coll)


store = Store()
