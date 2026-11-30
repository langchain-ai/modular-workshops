"""Durable memory: one tree at /memories/agent/, shared by every caller.

Backed by LangSmith Context Hub, so it survives threads, restarts, and
redeploys. Deploys never overwrite what earlier runs learned.
"""

from managed_deepagents import MemoryLayer, define_memory

memory = define_memory(agent=MemoryLayer())
