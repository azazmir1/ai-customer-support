import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.ai.decide import decide_async

# Run in the Interactive Window: it already has an event loop, so await directly.
# Do not use nest_asyncio: it breaks pydantic-ai's anyio task groups.
question = "Panel 4 of my HP-S3 is cracked. Order 112-4839201-5528341"
decision = await decide_async(question)
print(decision.model_dump_json(indent=2))
