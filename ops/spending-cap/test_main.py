import base64
import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))

# The tests do not need the Google libraries installed.
fake_billing = types.ModuleType("google.cloud.billing_v1")
fake_billing.ProjectBillingInfo = lambda **kwargs: kwargs
fake_billing.CloudBillingClient = lambda: None
google = sys.modules.setdefault("google", types.ModuleType("google"))
cloud = sys.modules.setdefault("google.cloud", types.ModuleType("google.cloud"))
cloud.billing_v1 = fake_billing
sys.modules["google.cloud.billing_v1"] = fake_billing
framework = types.ModuleType("functions_framework")
framework.cloud_event = lambda f: f
sys.modules.setdefault("functions_framework", framework)

import main  # noqa: E402


class FakeClient:
    def __init__(self, enabled: bool):
        self.enabled = enabled
        self.updates = []

    def get_project_billing_info(self, name):
        return SimpleNamespace(billing_enabled=self.enabled)

    def update_project_billing_info(self, name, project_billing_info):
        self.updates.append((name, project_billing_info))


def event(cost, amount):
    data = base64.b64encode(json.dumps({"costAmount": cost, "budgetAmount": amount}).encode())
    return SimpleNamespace(data={"message": {"data": data}})


def test_over_budget_at_the_amount():
    assert main.over_budget({"costAmount": 200, "budgetAmount": 200})
    assert not main.over_budget({"costAmount": 199.99, "budgetAmount": 200})


def test_stop_billing_unlinks_once():
    client = FakeClient(enabled=True)
    assert main.stop_billing(client, "p")
    assert client.updates == [("projects/p", {"billing_account_name": ""})]
    assert not main.stop_billing(FakeClient(enabled=False), "p")


def test_under_budget_leaves_billing(monkeypatch):
    client = FakeClient(enabled=True)
    monkeypatch.setattr(main.billing_v1, "CloudBillingClient", lambda: client)
    monkeypatch.setattr(main, "PROJECT_ID", "p")
    main.on_budget(event(120.5, 200))
    assert client.updates == []
    main.on_budget(event(200.01, 200))
    assert len(client.updates) == 1
