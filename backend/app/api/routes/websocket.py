"""WebSocket endpoint for real-time job updates."""

import asyncio
import json
import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query
from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import async_session
from app.models.user import User
from app.models.job import Job
from app.utils.security import decode_access_token

logger = logging.getLogger(__name__)
router = APIRouter()

# Connected clients: {user_id: set of websockets}
connections: dict[int, set[WebSocket]] = {}


async def broadcast_job_update(user_id: int, job_data: dict):
    """Send job update to all connected WebSockets for a user."""
    if user_id not in connections:
        return
    dead = set()
    for ws in connections[user_id]:
        try:
            await ws.send_json(job_data)
        except Exception:
            dead.add(ws)
    connections[user_id] -= dead


@router.websocket("/ws/jobs")
async def websocket_jobs(websocket: WebSocket, token: str = Query(...)):
    # Authenticate
    payload = decode_access_token(token)
    if not payload:
        await websocket.close(code=4001, reason="Invalid token")
        return

    user_id = int(payload.get("sub", 0))
    if not user_id:
        await websocket.close(code=4001, reason="Invalid token")
        return

    await websocket.accept()

    # Register connection
    if user_id not in connections:
        connections[user_id] = set()
    connections[user_id].add(websocket)

    sent_terminal: set[int] = set()  # job IDs already sent as completed/failed

    try:
        # Poll jobs for updates and push to client
        while True:
            async with async_session() as db:
                # Include active jobs + recently completed/failed (last 10s)
                # so the frontend receives the final status transition
                recent_cutoff = datetime.utcnow() - timedelta(seconds=10)
                result = await db.execute(
                    select(Job).where(
                        Job.user_id == user_id,
                        or_(
                            Job.status.in_(["pending", "processing"]),
                            Job.completed_at >= recent_cutoff,
                        ),
                    )
                )
                active_jobs = result.scalars().all()

                for job in active_jobs:
                    # Only send terminal states once to avoid toast spam
                    if job.status in ("completed", "failed"):
                        if job.id in sent_terminal:
                            continue
                        sent_terminal.add(job.id)

                    await websocket.send_json({
                        "type": "job_update",
                        "job_id": job.id,
                        "job_type": job.job_type,
                        "status": job.status,
                        "progress_percent": job.progress_percent,
                        "error_message": job.error_message,
                        "output_data": job.output_data,
                    })

            # Also wait for client messages (ping/pong)
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=3.0)
            except asyncio.TimeoutError:
                pass

    except WebSocketDisconnect:
        pass
    finally:
        connections.get(user_id, set()).discard(websocket)
        if user_id in connections and not connections[user_id]:
            del connections[user_id]
