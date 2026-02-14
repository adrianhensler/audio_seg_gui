#!/usr/bin/env python3
"""Quick test of Modal SAM Audio endpoint."""
import httpx
import sys

MODAL_URL = "https://adrianhensler"

endpoints = {
    "health": f"{MODAL_URL}--health.modal.run",
    "separate-text": f"{MODAL_URL}--separate-text.modal.run",
}

print("Testing Modal health endpoint...")
print("(First call may take 2-5 minutes for cold start + model loading)\n")

try:
    with httpx.Client(timeout=600.0, follow_redirects=True) as client:
        # Test health endpoint
        resp = client.get(endpoints["health"])
        print(f"Health: {resp.status_code} - {resp.text}")

        if resp.status_code != 200:
            print("Health check failed!")
            sys.exit(1)

        # Test text separation with a small public audio file
        print("\nTesting text separation...")
        # Short 92KB test WAV uploaded to catbox.moe
        FILE_URL = "https://files.catbox.moe/kmltkf.wav"
        resp = client.post(
            endpoints["separate-text"],
            json={"audio_url": FILE_URL, "prompt": "violin"},
        )
        print(f"Separate: {resp.status_code}")
        if resp.status_code == 200:
            data = resp.json()
            print(f"Target size: {len(data.get('target', ''))} chars (base64)")
            print(f"Residual size: {len(data.get('residual', ''))} chars (base64)")
            print("\nSUCCESS!")
        else:
            print(f"Error: {resp.text[:500]}")
            sys.exit(1)

except httpx.TimeoutException as e:
    print(f"\nTimeout: {e}")
    sys.exit(1)
except Exception as e:
    print(f"\nError: {e}")
    sys.exit(1)
