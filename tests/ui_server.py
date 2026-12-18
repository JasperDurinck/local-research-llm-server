"""A throwaway server for the browser test and for trying the page: temporary storage, every model answered by the fake.
   .venv/bin/python tests/ui_server.py [port]      master key: master-key   registration token: printed"""
import sys
from harness import *
import uvicorn
G._url = lambda name: "http://fake"
G._rss = lambda pid: 5.8 * 2**30 if pid == 1 else 4e7
async def refresh(name): G.backends[name] = {"up": True, "processing": 0, "deferred": 0, "slots_total": 2}
G._refresh_one = refresh
if __name__ == "__main__":
    print("token", A.registration_token(), flush=True)
    uvicorn.run(G.app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 18080, log_level="warning")
