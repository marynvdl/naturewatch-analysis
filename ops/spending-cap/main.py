"""Remove billing from the project when its kill-switch budget is spent.

The kill-switch budget publishes to a Pub/Sub topic several times a day. Each
message carries the month's cost so far and the budget amount. When the cost
reaches the amount, this function unlinks the project's billing account, which
stops every paid service in the project until billing is linked again by hand.
"""

import base64
import json
import os

import functions_framework
from google.cloud import billing_v1

PROJECT_ID = os.environ.get("PROJECT_ID", "")


def over_budget(notification: dict) -> bool:
    """Say whether the month's cost has reached the budget amount."""
    return float(notification["costAmount"]) >= float(notification["budgetAmount"])


def stop_billing(client, project_id: str) -> bool:
    """Unlink billing from the project. Return False if it was already off."""
    name = f"projects/{project_id}"
    info = client.get_project_billing_info(name=name)
    if not info.billing_enabled:
        return False
    client.update_project_billing_info(
        name=name, project_billing_info=billing_v1.ProjectBillingInfo(billing_account_name="")
    )
    return True


@functions_framework.cloud_event
def on_budget(cloud_event) -> None:
    """Handle one budget notification from Pub/Sub."""
    notification = json.loads(base64.b64decode(cloud_event.data["message"]["data"]))
    cost, amount = notification["costAmount"], notification["budgetAmount"]
    if not over_budget(notification):
        print(f"{cost} of {amount} {notification.get('currencyCode', '')}: billing stays on")
        return
    if not PROJECT_ID:
        raise RuntimeError("PROJECT_ID is not set")
    if stop_billing(billing_v1.CloudBillingClient(), PROJECT_ID):
        print(f"{cost} of {amount}: billing removed from {PROJECT_ID}")
    else:
        print(f"{cost} of {amount}: billing was already off for {PROJECT_ID}")
