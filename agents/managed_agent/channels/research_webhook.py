"""HTTP channel: any service that can send a signed JSON webhook can start a run.

Endpoint: POST <agent-server-url>/channels/research_webhook/events

Expected body:
    {"user_id": "...", "conversation_id": "...", "text": "..."}
Header:
    x-signature: sha256=<hex HMAC-SHA256 of the raw body with RESEARCH_WEBHOOK_SECRET>
"""

import hashlib
import hmac
import json
import logging
import os
import uuid

from managed_deepagents import (
    HttpChannelParseResult,
    HttpChannelPostInput,
    HttpChannelRequest,
    HttpPostedMessage,
    channels,
)

logger = logging.getLogger("research_webhook")

THREAD_NAMESPACE = uuid.UUID("3b1f7c2e-9a4d-4e8b-b6f1-2c5d8e9a0f17")


def verify(context: HttpChannelRequest) -> bool:
    secret = os.environ["RESEARCH_WEBHOOK_SECRET"]
    digest = hmac.new(secret.encode(), context.raw_body, hashlib.sha256).hexdigest()
    received = context.request.headers.get("x-signature", "")
    return hmac.compare_digest(f"sha256={digest}", received)


def parse(context: HttpChannelRequest) -> HttpChannelParseResult:
    event = json.loads(context.raw_body)
    if not event.get("text"):
        return {"type": "ignore"}
    return {
        "type": "message",
        "message": {
            "user_id": str(event["user_id"]),
            "thread_id": str(uuid.uuid5(THREAD_NAMESPACE, str(event["conversation_id"]))),
            "content": event["text"],
            "target": str(event["conversation_id"]),
        },
        "raw_event": event,
    }


async def post(input: HttpChannelPostInput) -> HttpPostedMessage:
    # In production, POST the reply to your ticketing system, chat tool, etc.
    # For the workshop we log it so the notebook can read it from the server logs.
    if input["type"] != "content":
        raise ValueError("This adapter supports content messages only")
    content = input["content"]
    body = content if isinstance(content, str) else "".join(
        block.get("text", "") for block in content if isinstance(block, dict)
    )
    logger.warning("[research_webhook reply -> %s] %s", input["target"], body)
    return {"id": str(uuid.uuid4())}


channel = channels.http(
    provider="research_webhook",
    verify=verify,
    parse=parse,
    post=post,
)
