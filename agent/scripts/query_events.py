#!/usr/bin/env python3
"""
MVS Seed Script: query_events.py

This initial script allows Gen 0 to query the EventStore.
It is intentionally naive (hardcoded limit=50). The evolutionary design assumes
the Agent will eventually rewrite this script to add more sophisticated filtering,
pagination, or context extraction once it runs into token limits or context loss.
"""
import sys
import json
import os
import urllib.request
from urllib.error import URLError

def main():
    # Attempt to read EVENTSTORE_URL from environment, fallback to localhost.
    eventstore_url = os.environ.get("EVENTSTORE_URL", "http://127.0.0.1:8000").rstrip("/")
    
    # --- EVOLVABLE PARAMETERS ---
    # Gen 0 starts with a rigid 'limit=50' pattern. 
    # Evolution pressure: It will need to add argparse and filter by 'type', 'since', etc.
    limit = 50
    
    url = f"{eventstore_url}/events?limit={limit}&order=desc"
    
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req) as response:
            data = json.loads(response.read().decode('utf-8'))
            
            events = data.get("items", [])
            print(f"=== Retrieved {len(events)} recent events ===")
            
            # Print chronologically (oldest first within the fetched window)
            for e in reversed(events):
                print(f"[{e['timestamp']}] {e['type']} (ID: {e['id']})")
                
                if 'source' in e:
                    print(f"Source: {e['source'].get('kind', 'unknown')} | {e['source'].get('id', 'unknown')}")
                
                if 'data' in e:
                    content = json.dumps(e['data'], indent=2, ensure_ascii=False)
                    # Naive truncation to prevent context window blowouts in Gen 0
                    if len(content) > 1000:
                        content = content[:1000] + "\n... [Content Truncated by query_events.py]"
                    print(content)
                print("-" * 60)
                
    except URLError as e:
        print(f"Error fetching from EventStore: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
