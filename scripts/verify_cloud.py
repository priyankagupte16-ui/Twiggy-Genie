"""Exercise the cloud runtime against its disposable database."""
import json
import urllib.request
import os

from cloud_runtime import ensure_services, _stop


def main():
    try:
        ensure_services()
        api = os.environ["TWIGGY_API_BASE"]
        payload = json.dumps({"diet": "veg", "allergens": ["dairy"], "city": "Bengaluru"}).encode()
        request = urllib.request.Request(api + "/api/eval/token", data=payload,
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=10) as response:
            profile = json.load(response)
        assert profile.get("access_token")
        assert profile["profile"]["diet"] == "veg"
        print("Cloud runtime passed: API, MCP and disposable profile.")
    finally:
        _stop()


if __name__ == "__main__":
    main()
