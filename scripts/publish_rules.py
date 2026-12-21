"""Publish the checked-in Firestore rules using the rollout job's service account."""

import os
from pathlib import Path

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials


def main() -> None:
    project = os.environ["FIREBASE_PROJECT_ID"]
    credentials = Credentials.from_service_account_file(
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"], scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    if credentials.project_id != project:
        raise SystemExit("Unexpected service account project")
    session = AuthorizedSession(credentials)
    root = f"https://firebaserules.googleapis.com/v1/projects/{project}"
    url = root + "/releases/cloud.firestore"
    current = session.get(url, timeout=30)
    current.raise_for_status()
    release = current.json()
    print("Previous ruleset", release["rulesetName"])
    source = {"files": [{"name": "firestore.rules", "content": Path("firestore.rules").read_text()}]}
    created = session.post(root + "/rulesets", json={"source": source}, timeout=30)
    created.raise_for_status()
    target = created.json()["name"]
    change = {"release": {"name": release["name"], "rulesetName": target}, "updateMask": "rulesetName"}
    updated = session.patch(url, json=change, timeout=30)
    updated.raise_for_status()
    if updated.json()["rulesetName"] != target:
        raise SystemExit("Unexpected active ruleset")
    print("Published ruleset", target)


if __name__ == "__main__":
    main()
