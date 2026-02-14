#!/usr/bin/env python3
"""Quick test of Modal SAM Audio endpoint."""
import base64
import httpx
import io
import math
import struct
import sys

MODAL_URL = "https://adrianhensler"

endpoints = {
    "health": f"{MODAL_URL}--health.modal.run",
    "separate-text": f"{MODAL_URL}--separate-text.modal.run",
}


def generate_test_wav(duration: int, sample_rate: int = 16000, freq: int = 440) -> str:
    """Generate a sine wave WAV and return as base64 data URI."""
    num_samples = sample_rate * duration
    samples = [int(32767 * math.sin(2 * math.pi * freq * t / sample_rate))
               for t in range(num_samples)]

    buf = io.BytesIO()
    data_size = num_samples * 2  # 16-bit samples
    buf.write(b'RIFF')
    buf.write(struct.pack('<I', 36 + data_size))
    buf.write(b'WAVE')
    buf.write(b'fmt ')
    buf.write(struct.pack('<IHHIIHH', 16, 1, 1, sample_rate, sample_rate * 2, 2, 16))
    buf.write(b'data')
    buf.write(struct.pack('<I', data_size))
    for s in samples:
        buf.write(struct.pack('<h', s))

    wav_bytes = buf.getvalue()
    b64 = base64.b64encode(wav_bytes).decode()
    print(f"  Generated {len(wav_bytes)} byte test WAV ({duration}s @ {sample_rate}Hz)")
    return f"data:audio/wav;base64,{b64}"


print("Testing Modal SAM Audio endpoint...")
print("(First call may take 2-5 minutes for cold start + model loading)\n")

try:
    with httpx.Client(timeout=600.0, follow_redirects=True) as client:
        # 1. Health check
        print("1. Health check")
        resp = client.get(endpoints["health"])
        print(f"   {resp.status_code} - {resp.text}")
        if resp.status_code != 200:
            print("   FAILED!")
            sys.exit(1)

        # 2. Short audio — direct path (no chunking)
        print("\n2. Short audio (2s) — direct processing path")
        data_uri = generate_test_wav(duration=2)
        resp = client.post(
            endpoints["separate-text"],
            json={"audio_url": data_uri, "prompt": "sine tone"},
        )
        print(f"   Separate: {resp.status_code} ({resp.elapsed.total_seconds():.1f}s)")
        if resp.status_code == 200:
            data = resp.json()
            print(f"   Target: {len(data.get('target', ''))} chars, Residual: {len(data.get('residual', ''))} chars")
        else:
            print(f"   Error: {resp.text[:500]}")
            sys.exit(1)

        # 3. Long audio — chunked path (>45s triggers chunking)
        print("\n3. Long audio (90s) — chunked processing path")
        data_uri = generate_test_wav(duration=90, freq=261)  # C4 note
        resp = client.post(
            endpoints["separate-text"],
            json={"audio_url": data_uri, "prompt": "sine tone"},
        )
        print(f"   Separate: {resp.status_code} ({resp.elapsed.total_seconds():.1f}s)")
        if resp.status_code == 200:
            data = resp.json()
            print(f"   Target: {len(data.get('target', ''))} chars, Residual: {len(data.get('residual', ''))} chars")
        else:
            print(f"   Error: {resp.text[:500]}")
            sys.exit(1)

        print("\nAll tests PASSED!")

except httpx.TimeoutException as e:
    print(f"\nTimeout: {e}")
    sys.exit(1)
except Exception as e:
    print(f"\nError: {e}")
    sys.exit(1)
