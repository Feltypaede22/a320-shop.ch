"""Multi-PC: Master (Sim-PC) + Panel-Agent (Hardware-PC)."""

from app.services.distributed.master_hub import DistributedMasterHub
from app.services.distributed.protocol import DistributedMessage

__all__ = ["DistributedMasterHub", "DistributedMessage"]
